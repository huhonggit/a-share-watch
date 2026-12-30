import json
from io import BytesIO
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_search import Stock, StockSearch, parse_public_search, rank_stocks, read_tnf


def tnf_record(code, name, initials, size=360):
    row = bytearray(size)
    row[:6] = code.encode("ascii")
    name_start, initials_start = (31, 329) if size == 360 else (23, 285)
    encoded = name.encode("gb18030")
    row[name_start:name_start + len(encoded)] = encoded
    row[initials_start:initials_start + len(initials)] = initials.encode("ascii")
    return row


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.bundle = self.root / "absent-bundle.json"
        self.hq = self.root / "T0002" / "hq_cache"
        self.hq.mkdir(parents=True)
        self.path = self.hq / "shs.tnf"
        self.path.write_bytes(bytes(50) + tnf_record("600519", "贵州茅台", "GZMT") +
                              tnf_record("000001", "上证指数", "SZZS"))
        self.stocks = [Stock("sh600519", "贵州茅台", "GZMT"), Stock("sz000628", "高新发展", "GXFZ"),
                       Stock("sz000001", "平安银行", "PAYH"), Stock("bj920001", "纬达光电", "WDGD")]

    def test_modern_tnf_and_a_share_filter(self):
        stocks = read_tnf(self.path, "sh")
        self.assertEqual(stocks, [self.stocks[0]])
        self.assertEqual(stocks[0].market, "沪市")

    def test_legacy_tnf(self):
        self.path.write_bytes(bytes(50) + tnf_record("600519", "贵州茅台", "GZMT", 314))
        self.assertEqual(read_tnf(self.path, "sh"), [self.stocks[0]])

    def test_partial_tnf_fails_without_misreading(self):
        self.path.write_bytes(self.path.read_bytes() + b"x")
        with self.assertRaises(ValueError):
            read_tnf(self.path, "sh")

    def test_code_prefix_initials_and_name(self):
        for query, code in (("600519", "sh600519"), ("6005", "sh600519"), ("gZmT", "sh600519"),
                            ("gxf", "sz000628"), ("000001", "sz000001"), ("纬达", "bj920001"),
                            ("600519.SH", "sh600519"), ("sz000628", "sz000628")):
            with self.subTest(query=query):
                self.assertEqual(rank_stocks(self.stocks, query)[0].code, code)

    def test_limit_ambiguity_and_empty_query(self):
        stocks = [Stock(f"sh600{i:03}", "测试", "CS") for i in range(30)]
        self.assertEqual(len(rank_stocks(stocks, "CS")), 12)
        self.assertEqual(rank_stocks(stocks, ""), [])
        self.assertEqual(rank_stocks(self.stocks, "sh000001"), [])

    def test_history_matching_codes_is_offline_and_not_limited_to_twelve(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        search.cached.update({f"sh600{i:03}": Stock(f"sh600{i:03}", "测试", "CS") for i in range(30)})
        with patch("stock_search.public_search", side_effect=AssertionError("记录筛选不应联网")):
            self.assertEqual(len(search.matching_codes("CS")), 30)
            self.assertEqual(search.matching_codes("688172.SH"), {"sh688172"})
            self.assertEqual(search.matching_codes("unknown"), set())
            self.assertEqual(search.matching_codes(""), set())

    def test_public_payload_unicode_deduplication_and_filter(self):
        text = ("sh~600519~贵州茅台~gzmt~GP-A^sh~600519~贵州茅台~gzmt~GP-A^hk~00700~腾讯~tx~GP"
                "^sh~588170~科创半导体ETF华夏~kcbdtetfhx~ETF^sz~588170~错市场~csc~ETF"
                "^sh~501000~非ETF基金~fetf~LOF")
        payload = "v_hint=" + json.dumps(text) + ";"
        self.assertEqual(parse_public_search(payload),
                         [self.stocks[0], Stock("sh588170", "科创半导体ETF华夏", "KCBDTETFHX")])
        self.assertEqual(parse_public_search('v_hint="N"'), [])

    def test_exact_etf_code_search_caches_name_and_initials(self):
        cache = self.root / "cache.json"
        search = StockSearch(cache, catalog_path=self.bundle)
        payload = 'v_hint="sh~588170~科创半导体ETF华夏~kcbdtetfhx~ETF"'
        with patch("stock_search.urllib.request.urlopen", return_value=BytesIO(payload.encode("gb18030"))) as fetch:
            rows, _ = search.search("588170.SH", "public")
        self.assertEqual(rows, [Stock("sh588170", "科创半导体ETF华夏", "KCBDTETFHX")])
        self.assertTrue(fetch.call_args.args[0].full_url.endswith("?q=588170&t=jj"))
        restored = StockSearch(cache, catalog_path=self.bundle)
        self.assertEqual(restored.lookup("KCBDTETF", "public")[0], rows)

    def test_public_payload_is_not_executed(self):
        with self.assertRaises(ValueError):
            parse_public_search('v_hint="N"; system("anything")')

    def test_local_lookup_never_uses_public_search(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        with patch("stock_search.public_search", side_effect=AssertionError("本地模式不能联网")):
            rows, _ = search.search("GZMT", "tdx", str(self.root))
            self.assertEqual(rows, [self.stocks[0]])
            self.assertEqual(search.search("NOTFOUND", "tdx", str(self.root))[0], [])

    def test_public_mode_prefers_available_local_directory(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        with patch("stock_search.public_search", side_effect=AssertionError("已有本地匹配不应联网")):
            self.assertEqual(search.search("GZMT", "public", str(self.root))[0], [self.stocks[0]])

    def test_public_fallback_is_persisted_and_reused_offline(self):
        cache = self.root / "cache.json"
        search = StockSearch(cache, catalog_path=self.bundle)
        with patch("stock_search.public_search", return_value=[self.stocks[1]]) as public:
            self.assertEqual(search.search("gxfz", "public")[0], [self.stocks[1]])
            public.assert_called_once_with("gxfz")
        restored = StockSearch(cache, catalog_path=self.bundle)
        with patch("stock_search.public_search", side_effect=AssertionError("缓存应离线可用")):
            self.assertEqual(restored.search("GXFZ", "tdx")[0], [self.stocks[1]])

    def test_tnf_update_reloads_names_and_vipdoc_path(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        search.search("GZMT", "tdx", str(self.root))
        self.path.write_bytes(bytes(50) + tnf_record("600519", "测试新名", "CSXM"))
        rows, _ = search.search("CSXM", "tdx", str(self.root / "vipdoc"))
        self.assertEqual(rows[0].name, "测试新名")

    def test_bad_cache_and_unwritable_cache_do_not_block_search(self):
        cache = self.root / "cache.json"
        cache.write_text("bad JSON", encoding="utf-8")
        search = StockSearch(cache, catalog_path=self.bundle)
        with patch("stock_search.public_search", return_value=[self.stocks[1]]), patch(
                "stock_search.atomic_json", side_effect=OSError("read only")):
            self.assertEqual(search.search("GXFZ", "public")[0], [self.stocks[1]])

    def test_empty_and_overlong_queries_do_not_call_network(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        with patch("stock_search.public_search", side_effect=AssertionError("不应请求")):
            self.assertEqual(search.search(" ", "public")[0], [])
            self.assertEqual(search.search("x" * 65, "public")[0], [])

    def test_bundled_catalog_supports_first_launch_without_network(self):
        search = StockSearch(self.root / "new-user.json")
        with patch("stock_search.public_search", side_effect=AssertionError("内置目录不应联网")):
            for query, code in (("300895", "sz300895"), ("GZMT", "sh600519"), ("gxfz", "sz000628")):
                self.assertEqual(search.lookup(query, "public")[0][0].code, code)
            self.assertGreater(len(search.lookup("HSKJ", "public")[0]), 1)
        self.assertFalse((self.root / "new-user.json").exists())

    def test_miss_and_failure_are_cached_briefly_then_retried(self):
        clock = [0]
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle, clock=lambda: clock[0])
        with patch("stock_search.public_search", return_value=[]) as public:
            self.assertEqual(search.search("new", "public")[0], [])
            self.assertEqual(search.search(" NEW ", "public")[0], [])
            public.assert_called_once()
            clock[0] = 61
            search.search("new", "public")
            self.assertEqual(public.call_count, 2)
        with patch("stock_search.public_search", side_effect=TimeoutError("超时")) as public:
            self.assertIn("检索失败", search.search("other", "public")[1])
            search.search("OTHER", "public")
            public.assert_called_once()
            clock[0] += 16
            search.search("other", "public")
            self.assertEqual(public.call_count, 2)

    def test_concurrent_same_query_shares_one_network_request(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        entered, release = threading.Event(), threading.Event()
        def transport(query):
            entered.set()
            self.assertTrue(release.wait(2))
            return [self.stocks[1]]
        with patch("stock_search.public_search", side_effect=transport) as public, ThreadPoolExecutor(2) as pool:
            first = pool.submit(search.search, "gxfz", "public")
            self.assertTrue(entered.wait(2))
            second = pool.submit(search.search, "GXFZ", "public")
            with self.assertRaises(TimeoutError):
                second.result(0.05)
            release.set()
            self.assertEqual(first.result(2)[0], [self.stocks[1]])
            self.assertEqual(second.result(2)[0], [self.stocks[1]])
            public.assert_called_once()

    def test_slow_cache_write_does_not_block_memory_lookup(self):
        search = StockSearch(self.root / "cache.json", catalog_path=self.bundle)
        entered, release = threading.Event(), threading.Event()
        def persist(*args):
            entered.set()
            self.assertTrue(release.wait(2))
        with patch("stock_search.public_search", return_value=[self.stocks[1]]), \
             patch("stock_search.atomic_json", side_effect=persist), ThreadPoolExecutor(2) as pool:
            pending = pool.submit(search.search, "gxfz", "public")
            self.assertTrue(entered.wait(2))
            try:
                ready = pool.submit(search.lookup, "GXFZ", "public").result(0.5)
                self.assertEqual(ready[0], [self.stocks[1]])
            finally:
                release.set()
            pending.result(2)


if __name__ == "__main__":
    unittest.main()
