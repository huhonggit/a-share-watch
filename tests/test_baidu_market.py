import math
import sys
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from baidu_market import BaiduMarket, parse_baidu_snapshot
from engine import AlertGate, CHINA, Formula
from market_http import TencentGateway
from public_market import PublicMarket
from test_public_market import NOW, payload as tencent_payload


def payload(code="sz000628"):
    def stamp(minute):
        return str(int(datetime.strptime("20261118" + minute, "%Y%m%d%H%M").replace(tzinfo=CHINA).timestamp()))
    rows = []
    for minute, price, average, shares in (("0930", 10, 10, 10000), ("1001", 10.1, 10.03, 5000),
                                            ("1002", 10.2, 10.05, 2000), ("1003", 10.2, 10.075, 3000),
                                            ("1004", 10.3, 10.1, 20000)):
        rows.append(f"{stamp(minute)},11-18 {minute[:2]}:{minute[2:]},{price},{average},0,0,{shares},100000")
    result = {"basicinfos": {"exchange": "SH" if code.startswith("sh") else "SZ", "code": code[2:], "name": "测试股票"},
              "update": {"time": str(int(NOW.timestamp())), "realUpdateTime": stamp("1004")},
              "cur": {"price": "10.2", "time": stamp("1004")},
              "pankouinfos": {"origin_pankou": {"preClose": "10", "high": "11", "low": "9"}},
              "newMarketData": {"keys": ["timestamp", "time", "price", "avgPrice", "range", "ratio", "volume", "amount"],
                                "marketData": [{"date": "2026-11-18", "p": ";".join(rows)}]}}
    return {"ResultCode": "0", "Result": [{"DisplayData": {"resultData": {"tplData": {
        "cardName": "quotation_minute_ab", "result": result}}}}]}


def data(p):
    return p["Result"][0]["DisplayData"]["resultData"]["tplData"]["result"]


class BaiduParserTests(unittest.TestCase):
    def test_opening_is_from_original_quote_not_first_minute(self):
        p = payload()
        data(p)["pankouinfos"]["origin_pankou"]["open"] = "9.8"
        snapshot = parse_baidu_snapshot("sz000628", p, NOW)
        self.assertEqual(snapshot.opening, 9.8)
        self.assertAlmostEqual(snapshot.change_percent, 2)
        data(p)["pankouinfos"]["origin_pankou"].pop("open")
        snapshot = parse_baidu_snapshot("sz000628", p, NOW)
        self.assertTrue(math.isnan(snapshot.opening))
        self.assertEqual(snapshot.closes[-1], 10.2)

    def test_completed_minutes_actual_quote_time_and_real_average(self):
        s = parse_baidu_snapshot("sz000628", payload(), NOW)
        self.assertEqual(s.minutes, ["0930", "1001", "1002", "1003"])
        self.assertEqual(s.volumes, [100, 50, 20, 30])
        self.assertEqual(s.closes, [10, 10.1, 10.2, 10.2])
        self.assertEqual(s.averages[-1], 10.075)
        self.assertEqual(s.quote_time, "20261118100330", "不能使用被对齐到未来分钟的图表时间")
        self.assertEqual(s.source, "public")
        self.assertIn("百度财经", s.source_detail)

    def test_star_board_is_also_shares_and_missing_average_is_not_estimated(self):
        p = payload("sh688172")
        self.assertEqual(parse_baidu_snapshot("sh688172", p, NOW).volumes[-1], 30)
        d = data(p)
        d["newMarketData"]["keys"][3] = "unused"
        s = parse_baidu_snapshot("sh688172", p, NOW)
        self.assertTrue(all(math.isnan(value) for value in s.averages))
        self.assertIn("分时低吸信号暂停", s.source_detail)
        formula = Formula(Path(__file__).with_name("fixture_formula.txt"))
        self.assertFalse(any(formula.calculate(s, 0.3)[0]["dealer"]))

    def test_only_latest_missing_average_pauses_dealer(self):
        for missing_index, paused in ((0, False), (3, True)):
            with self.subTest(missing_index=missing_index):
                p = payload()
                group = data(p)["newMarketData"]["marketData"][0]
                rows = group["p"].split(";")
                fields = rows[missing_index].split(",")
                fields[3] = ""
                rows[missing_index] = ",".join(fields)
                group["p"] = ";".join(rows)
                snapshot = parse_baidu_snapshot("sz000628", p, NOW)
                self.assertEqual("分时低吸信号暂停" in snapshot.source_detail, paused)
                self.assertEqual(math.isnan(snapshot.averages[-1]), paused)
                self.assertEqual(len(snapshot.closes), 4)

    def test_wrong_code_exchange_future_stale_and_malformed_records_rejected(self):
        for case in ("code", "exchange", "future", "stale", "duplicate", "order", "price", "volume", "nan", "shape", "date", "zero"):
            with self.subTest(case=case):
                p = payload()
                d = data(p)
                rows = d["newMarketData"]["marketData"][0]["p"].split(";")
                if case == "code": d["basicinfos"]["code"] = "600000"
                elif case == "exchange": d["basicinfos"]["exchange"] = "SH"
                elif case == "future": d["update"]["time"] = NOW.timestamp() + 100
                elif case == "stale": d["update"]["time"] = NOW.timestamp() - 300
                elif case == "duplicate": rows[2] = rows[1]
                elif case == "order": rows[1], rows[2] = rows[2], rows[1]
                elif case == "date": d["newMarketData"]["marketData"][0]["date"] = "2026-11-17"
                else:
                    parts = rows[1].split(",")
                    if case == "price": parts[2] = "-1"
                    elif case == "volume": parts[6] = "-1"
                    elif case == "nan": parts[2] = "NaN"
                    elif case == "shape": parts.pop()
                    elif case == "zero": rows = [",".join(x.split(",")[:6] + ["0", "0"]) for x in rows]
                    if case != "zero": rows[1] = ",".join(parts)
                d["newMarketData"]["marketData"][0]["p"] = ";".join(rows)
                with self.assertRaises(ValueError): parse_baidu_snapshot("sz000628", p, NOW)

    def test_error_captcha_and_empty_response_rejected(self):
        for p in ({"ResultCode": "403"}, {"ResultCode": 0, "Result": {"isCaptchaEnabled": True}},
                  {"ResultCode": 0, "Result": []}, []):
            with self.subTest(payload=p), self.assertRaises(ValueError):
                parse_baidu_snapshot("sz000628", p, NOW)


class BaiduFallbackTests(unittest.TestCase):
    def test_tencent_failure_falls_back_and_recovers_without_mixing_sources(self):
        clock, calls = [0], []
        def primary(url):
            calls.append(url)
            if clock[0] < 120: raise TimeoutError("腾讯断开")
            return tencent_payload()
        transport = Mock(return_value=payload())
        market = PublicMarket(TencentGateway(primary, lambda: clock[0]), baidu=BaiduMarket(transport))
        with patch("public_market.china_now", return_value=NOW), patch("baidu_market.china_now", return_value=NOW):
            first = market.fetch("000628")
            self.assertIn("百度财经", first.source_detail)
            self.assertEqual(len(calls), 3)
            second = market.fetch("000628")
            self.assertIn("百度财经", second.source_detail)
            self.assertEqual(len(calls), 3, "腾讯冷却时仍可独立请求百度")
            clock[0] = 121
            third = market.fetch("000628")
            self.assertIn("腾讯", third.source_detail)
            self.assertEqual(transport.call_count, 2)
        self.assertTrue(transport.call_args.args[0].startswith("https://finance.baidu.com/opendata?"))

    def test_baidu_is_not_called_when_tencent_works(self):
        baidu = Mock()
        with patch("public_market.china_now", return_value=NOW):
            PublicMarket(TencentGateway(lambda u: tencent_payload()), baidu=baidu).fetch("000628")
        baidu.fetch.assert_not_called()

    def test_stale_tencent_quotes_also_fall_back_during_trading_hours(self):
        primary = tencent_payload()
        primary["data"]["sz000628"]["qt"]["sz000628"][30] = "20261118100000"
        with patch("public_market.china_now", return_value=NOW), patch("baidu_market.china_now", return_value=NOW):
            market = PublicMarket(TencentGateway(lambda u: primary), baidu=BaiduMarket(lambda u: payload()))
            self.assertIn("百度财经", market.fetch("000628").source_detail)

    def test_both_failures_reported_and_baidu_failure_is_per_stock(self):
        clock, transport = [0], Mock(side_effect=TimeoutError("百度超时"))
        baidu = BaiduMarket(transport, lambda: clock[0])
        primary = Mock()
        primary.fetch.side_effect = ValueError("腾讯不可用")
        market = PublicMarket(primary, baidu=baidu)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "腾讯不可用.*百度"):
                market.fetch("000628")
        self.assertEqual(transport.call_count, 1)
        with self.assertRaises(ValueError): baidu.fetch("600000")
        self.assertEqual(transport.call_count, 2)
        transport.side_effect = None
        transport.return_value = payload()
        clock[0] = 31
        with patch("baidu_market.china_now", return_value=NOW):
            self.assertEqual(baidu.fetch("000628").code, "sz000628")

    def test_http_429_retry_after_is_respected(self):
        transport = Mock(side_effect=urllib.error.HTTPError("https://finance.baidu.com/opendata", 429, "limit",
                                                            {"Retry-After": "300"}, None))
        baidu = BaiduMarket(transport, lambda: 10)
        with self.assertRaises(ValueError): baidu.fetch("000628")
        self.assertEqual(baidu.failures["sz000628"][0], 310)

    def test_switch_keeps_existing_alert_deduplication_namespace(self):
        s = parse_baidu_snapshot("sz000628", payload(), NOW)
        gate = AlertGate()
        signals = {"dealer": [0, 0, 0, 1]}
        gate.process(s, signals, ["dealer"], 0, NOW)
        s.source_detail = "腾讯"
        self.assertEqual(gate.process(s, signals, ["dealer"], 0, NOW), [])
        self.assertEqual(list(gate.state), ["public:sz000628:20261118"])


if __name__ == "__main__":
    unittest.main()
