import io
import json
import math
import sys
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import CHINA, Formula
from market_http import TENCENT_HOSTS, TencentGateway, read_json
from public_market import PublicMarket, parse_averages, parse_kline_snapshot


NOW = datetime(2026, 11, 18, 10, 3, 30, tzinfo=CHINA)


def payload(code="sz000628"):
    quote = [""] * 35
    for i, value in {1: "测试股票", 2: code[2:], 3: "10.2", 4: "10", 6: "400",
                     9: "11", 11: "10.99", 13: "10.98", 15: "10.97", 17: "10.96",
                     19: "9", 21: "9.01", 23: "9.02", 25: "9.03", 27: "9.04",
                     10: "100", 12: "200", 14: "300", 16: "400", 18: "500",
                     20: "50", 22: "60", 24: "70", 26: "80", 28: "90",
                     30: "20261118100330", 33: "11", 34: "9"}.items():
        quote[i] = value
    return {"code": 0, "data": {code: {"qt": {code: quote}, "m1": [
        ["202611171500", "10", "10", "10", "10", "9999", {}, "10000"],
        ["202611180930", "10", "10", "10", "10", "100", {}, "999"],
        ["202611181001", "10", "10.1", "10.2", "9.9", "50", {}, "999"],
        ["202611181002", "10.1", "10.2", "10.3", "10", "20", {}, "999"],
        ["202611181003", "10.2", "10.2", "10.2", "10.1", "30", {}, "999"],
        ["202611181004", "10.2", "10.3", "10.3", "10.1", "99999", {}, "999"],
    ], "data": {"date": "20261118", "data": [
        "0930 10 100 100000", "1001 10.1 150 150500", "1002 10.2 170 170900",
        "1003 10.2 200 201500", "1004 10.3 400 400000"]}}}}


class KlineTests(unittest.TestCase):
    def test_order_book_totals_are_kept_for_limit_seal_changes(self):
        snapshot = parse_kline_snapshot("sz000628", payload(), NOW)
        self.assertEqual(snapshot.bid_volume, 1500)
        self.assertEqual(snapshot.ask_volume, 350)
        self.assertEqual(snapshot.limit_bid_volume, 100)
        self.assertEqual(snapshot.limit_ask_volume, 50)

    def test_opening_is_from_daily_quote_and_change_uses_latest_quote(self):
        data = payload()
        quote = data["data"]["sz000628"]["qt"]["sz000628"]
        quote[5] = "9.8"
        snapshot = parse_kline_snapshot("sz000628", data, NOW)
        self.assertEqual(snapshot.opening, 9.8)
        self.assertAlmostEqual(snapshot.change_percent, 2)
        for value in ("", "--", "0", "NaN", None):
            quote[5] = value
            snapshot = parse_kline_snapshot("sz000628", data, NOW)
            self.assertTrue(math.isnan(snapshot.opening))
            self.assertEqual(snapshot.closes[-1], 10.2)

    def test_current_day_completed_bars_and_minute_volume(self):
        snapshot = parse_kline_snapshot("sz000628", payload(), NOW)
        self.assertEqual(snapshot.minutes, ["0930", "1001", "1002", "1003"])
        self.assertEqual(snapshot.volumes, [100, 50, 20, 30])
        self.assertEqual(snapshot.closes, [10, 10.1, 10.2, 10.2])
        self.assertEqual(snapshot.opens, [10, 10, 10.1, 10.2])
        self.assertEqual(snapshot.highs, [10, 10.2, 10.3, 10.2])
        self.assertEqual(snapshot.lows, [10, 9.9, 10, 10.1])
        self.assertEqual(snapshot.current, 10.2)
        self.assertTrue(all(math.isnan(x) for x in snapshot.averages))

    def test_star_volume_is_shares_and_turnover_is_not_amount(self):
        s = parse_kline_snapshot("sh688172", payload("sh688172"), NOW)
        self.assertEqual(s.volumes, [1, 0.5, 0.2, 0.3])
        self.assertTrue(all(math.isnan(x) for x in s.averages))

    def test_rejects_bad_code_dates_order_price_and_volume(self):
        for case in ("code", "time", "duplicate", "order", "price", "volume", "nan", "bool", "empty", "shape", "day"):
            with self.subTest(case=case):
                data = payload()
                item = data["data"]["sz000628"]
                if case == "code":
                    item["qt"]["sz000628"][2] = "600000"
                elif case == "time":
                    item["qt"]["sz000628"][30] = "20261118130330"
                elif case == "duplicate":
                    item["m1"][3][0] = item["m1"][2][0]
                elif case == "order":
                    item["m1"][3][0] = "202611180929"
                elif case == "price":
                    item["m1"][2][3] = "9"
                elif case == "volume":
                    item["m1"][2][5] = "-1"
                elif case == "nan":
                    item["m1"][2][2] = "nan"
                elif case == "bool":
                    item["m1"][2][5] = True
                elif case == "empty":
                    item["m1"] = []
                elif case == "shape":
                    data["data"] = []
                elif case == "day":
                    item["m1"] = item["m1"][:1]
                with self.assertRaises(ValueError):
                    parse_kline_snapshot("sz000628", data, NOW)

    def test_close_bar_waits_for_1501_and_after_hours_not_used(self):
        data = payload()
        item = data["data"]["sz000628"]
        item["m1"] = [["202611181459", "10", "10", "10", "10", "10"],
                      ["202611181500", "10", "10", "10", "10", "20"],
                      ["202611181530", "10", "10", "10", "10", "50"]]
        item["qt"]["sz000628"][30] = "20261118150030"
        self.assertEqual(parse_kline_snapshot("sz000628", data, NOW.replace(hour=15, minute=0)).minute, "1459")
        item["qt"]["sz000628"][30] = "20261118150130"
        s = parse_kline_snapshot("sz000628", data, NOW.replace(hour=15, minute=1))
        self.assertEqual(s.minutes, ["1459", "1500"])

    def test_true_average_not_turnover_or_typical_price(self):
        averages = parse_averages("sz000628", payload(), "20261118")
        self.assertAlmostEqual(averages["1003"], 201500 / 20000)
        self.assertNotIn("1004", averages)

    def test_star_average_cumulative_volume_is_shares(self):
        data = payload("sh688172")
        rows = data["data"]["sh688172"]["data"]["data"]
        for i, row in enumerate(rows):
            minute, price, volume, amount = row.split()
            rows[i] = f"{minute} {price} {float(volume) * 100} {amount}"
        self.assertAlmostEqual(parse_averages("sh688172", data, "20261118")["1003"], 10.075)

    def test_wrong_average_units_cannot_silently_generate_signals(self):
        with self.assertRaisesRegex(ValueError, "单位"):
            parse_averages("sh688172", payload("sh688172"), "20261118")

    def test_wrong_day_and_decreasing_cumulative_amount_rejected(self):
        with self.assertRaises(ValueError):
            parse_averages("sz000628", payload(), "20261117")
        data = payload()
        data["data"]["sz000628"]["data"]["data"][2] = "1002 10.2 170 100"
        with self.assertRaises(ValueError):
            parse_averages("sz000628", data, "20261118")


class GatewayTests(unittest.TestCase):
    def test_errors_empty_data_fallback_cooldown_and_recovery(self):
        now, calls = [0], []
        def transport(url):
            calls.append(url)
            if now[0] < 120 and url.startswith(TENCENT_HOSTS[0]):
                raise urllib.error.HTTPError(url, 501, "failed", {}, None)
            if url.startswith(TENCENT_HOSTS[1]):
                return {}
            return payload()
        gateway = TencentGateway(transport, lambda: now[0])
        parser = lambda p: parse_kline_snapshot("sz000628", p, NOW)
        first, domain = gateway.fetch("/m1", parser)
        self.assertEqual(first.code, "sz000628")
        self.assertEqual(domain, "ifzq.gtimg.cn")
        self.assertEqual(len(calls), 3)
        gateway.fetch("/m1", parser)
        self.assertEqual(len(calls), 4)
        now[0] = 121
        _, domain = gateway.fetch("/m1", parser)
        self.assertEqual(domain, "web.ifzq.gtimg.cn")
        self.assertEqual(len(calls), 5)

    def test_all_failed_not_empty_success_and_no_repeated_requests(self):
        calls = []
        def transport(url):
            calls.append(url)
            raise TimeoutError("timeout")
        gateway = TencentGateway(transport, lambda: 0)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "三个入口均不可用"):
                gateway.fetch("/m1", lambda p: p)
        self.assertEqual(len(calls), 3)

    def test_rate_limit_honors_retry_after(self):
        def transport(url):
            raise urllib.error.HTTPError(url, 429, "limit", {"Retry-After": "300"}, None)
        gateway = TencentGateway(transport, lambda: 10)
        with self.assertRaisesRegex(ValueError, "HTTP 429"):
            gateway.fetch("/m1", lambda p: p)
        self.assertTrue(all(until == 310 for until, _ in gateway.failures.values()))

    def test_json_html_and_size_validation(self):
        for raw in (b"<html>failed</html>", b"[]", b"x" * 2_000_001):
            with self.subTest(size=len(raw)), patch("market_http.urllib.request.urlopen", return_value=io.BytesIO(raw)):
                with self.assertRaises(ValueError):
                    read_json("https://example.test/m1")
        with patch("market_http.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(payload()).encode())):
            self.assertEqual(read_json("https://example.test/m1")["code"], 0)


class PublicMarketTests(unittest.TestCase):
    def test_never_caches_unconfirmed_close_average(self):
        clock = [0]
        data = payload()
        item = data["data"]["sz000628"]
        item["m1"] = [["202611181459", "10", "10", "10", "10", "100"],
                      ["202611181500", "10", "10", "10", "10", "100"]]
        item["qt"]["sz000628"][30] = "20261118150030"
        item["data"]["data"] = ["1459 10 100 100000", "1500 10 200 200000"]
        market = PublicMarket(TencentGateway(lambda url: data), lambda: clock[0])
        with patch("public_market.china_now", return_value=NOW.replace(hour=15, minute=0)):
            snapshot = market.fetch("000628")
        self.assertEqual(snapshot.minute, "1459")
        self.assertNotIn("1500", market.averages[("sz000628", "20261118")][0])
        clock[0] = 5
        item["qt"]["sz000628"][30] = "20261118150130"
        item["data"]["data"][-1] = "1500 10 200 201000"
        with patch("public_market.china_now", return_value=NOW.replace(hour=15, minute=1)):
            snapshot = market.fetch("000628")
        self.assertEqual(snapshot.minute, "1500")
        self.assertEqual(snapshot.averages[-1], 10.05)

    def test_m1_primary_real_averages_and_cache(self):
        calls = []
        def transport(url):
            calls.append(url)
            return payload()
        market = PublicMarket(TencentGateway(transport))
        with patch("public_market.china_now", return_value=NOW):
            first = market.fetch("000628")
            second = market.fetch("000628")
        self.assertEqual(len(calls), 3, "每轮读 K 线；同一完成分钟的均价应复用")
        self.assertIn("kline/mkline?param=sz000628,m1,,320", calls[0])
        self.assertEqual(first.averages, second.averages)
        self.assertAlmostEqual(first.averages[-1], 10.075)

    def test_average_failure_keeps_real_prices_and_pauses_dealer(self):
        calls = []
        def transport(url):
            calls.append(url)
            if "minute/query" in url:
                raise TimeoutError()
            return payload()
        market = PublicMarket(TencentGateway(transport))
        with patch("public_market.china_now", return_value=NOW):
            snapshot = market.fetch("000628")
            market.fetch("000628")
        self.assertEqual(len(calls), 5)
        self.assertIn("分时低吸信号暂停", snapshot.source_detail)
        formula = Formula(Path(__file__).with_name("fixture_formula.txt"))
        signals, support, resistance = formula.calculate(snapshot, 0.3)
        self.assertFalse(any(signals["dealer"]))
        self.assertTrue(math.isfinite(support[-1]) and math.isfinite(resistance[-1]))

    def test_dealer_pause_depends_on_latest_average_not_historical_gaps(self):
        for missing, paused in (("0930", False), ("1003", True)):
            with self.subTest(missing=missing):
                data = payload()
                rows = data["data"]["sz000628"]["data"]["data"]
                rows[:] = [row for row in rows if not row.startswith(missing)]
                with patch("public_market.china_now", return_value=NOW):
                    snapshot = PublicMarket(TencentGateway(lambda url: data)).fetch("000628")
                self.assertEqual("分时低吸信号暂停" in snapshot.source_detail, paused)
                self.assertEqual(math.isnan(snapshot.averages[-1]), paused)
                self.assertEqual(len(snapshot.closes), 4)

    def test_beijing_never_networks_or_uses_daily_as_minute(self):
        market = PublicMarket(TencentGateway(lambda url: self.fail("不应访问网络")))
        with self.assertRaisesRegex(ValueError, "北交所"):
            market.fetch("920001")


if __name__ == "__main__":
    unittest.main()
