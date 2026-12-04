import copy
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_paths import default_daily_formula_paths
from daily import (DailyAlertGate, DailyBar, DailyFormula, DailyProvider, DailySnapshot,
                   ZXNH_PERIOD, approximate_zxnh, daily_is_fresh, parse_daily_snapshot,
                   supplement_daily_amount, supplement_daily_average, validate_bars)
from engine import CHINA
from tdx import DAY_RECORD, read_daily_snapshot

NOW = datetime(2026, 11, 18, 10, 0, 30, tzinfo=CHINA)


def sample(prices=None):
    prices = prices or [10] * 60 + [10.6]
    start = NOW.date() - timedelta(days=len(prices) - 1)
    bars = [DailyBar((start + timedelta(days=i)).strftime("%Y%m%d"), c, c, c, c, 100)
            for i, c in enumerate(prices)]
    return DailySnapshot("sz000628", "高新发展", bars, "20261118100000", "public", "测试日线",
                         current_average=prices[-1], average_time="20261118100000")


class DailyFormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formula = DailyFormula(*default_daily_formula_paths())

    def test_all_golden_bull_alerts_are_available(self):
        keys = {"golden_sell", "golden_batch_sell", "golden_batch_buy",
                "golden_retail", "golden_main_entry", "golden_high_sell", "golden_short_attack"}
        self.assertTrue(keys <= self.formula.formulas.keys())
        self.assertFalse(keys & self.formula.unavailable.keys())

    def test_breakthrough_drawings_map_to_daily_alerts(self):
        from engine import drawing_arguments, read_text

        _, path = default_daily_formula_paths()
        text = read_text(path)
        expected = {
            "有大资金进场迹象，关注！": "daily_large_funds",
            "逃": "daily_escape",
            "进场": "daily_entry",
            "★起爆点": "daily_ignition",
            "★异动资金": "daily_unusual_entry",
            "强势突破": "daily_main_entry",
        }
        drawings = {label.strip("'\"").strip(): condition
                    for condition, _, label in drawing_arguments(text, "DRAWTEXT")}
        self.assertEqual(drawings.keys(), expected.keys())
        for label, condition in drawings.items():
            key = expected[label]
            self.assertNotIn(key, self.formula.unavailable)
            self.assertEqual(self.formula.formulas[key][1], f"({condition})")
        self.assertTrue(all(condition in drawings.values()
                            for condition, _, _ in drawing_arguments(text, "DRAWICON")))

    def test_actual_files_and_exact_target(self):
        snapshot = sample()
        values = self.formula.calculate(snapshot)
        self.assertEqual(values["golden_bull"][-1], 1)
        self.assertEqual(values["daily_entry"][-1], 1)
        # “进场”的绘图位置及含“进场”两字的其他文案依赖不参与计算。
        self.assertEqual(self.formula.formulas["daily_entry"][1], "(进场)")

    def test_bull_requires_true_daily_high_near_close(self):
        snapshot = sample()
        snapshot.bars[-1].high = 10.8
        self.assertEqual(self.formula.calculate(snapshot)["golden_bull"][-1], 0)
        snapshot.bars[-1].high = 10.65
        self.assertEqual(self.formula.calculate(snapshot)["golden_bull"][-1], 1)

    def test_five_percent_is_strict(self):
        self.assertEqual(self.formula.calculate(sample([10] * 60 + [10.5]))["golden_bull"][-1], 0)

    def test_filter_suppresses_next_45_daily_bars(self):
        snapshot = sample([10] + [10 * 1.06 ** i for i in range(1, 49)])
        actual = self.formula.calculate(snapshot)["golden_bull"]
        self.assertEqual([i for i, value in enumerate(actual) if value], [1, 47])

    def test_entry_matches_independent_ema_crossover(self):
        snapshot = sample([10, 9, 8, 8, 9, 10, 9, 8, 7, 10])
        fast = slow = snapshot.bars[0].close
        expected = [0]
        for bar in snapshot.bars[1:]:
            previous_fast, previous_slow = fast, slow
            typical = (bar.close + bar.high + bar.low) / 3
            fast += 2 / 7 * (typical - fast)
            slow += 2 / 6 * (fast - slow)
            expected.append(float(previous_fast <= previous_slow and fast > slow))
        self.assertEqual(self.formula.calculate(snapshot)["daily_entry"], expected)

    def test_files_have_separate_namespaces_and_only_load_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            golden, entry = Path(directory) / "金牛.txt", Path(directory) / "突破.txt"
            golden.write_text("X:=C>10; 无关:=不支持的函数(C); DRAWTEXT(X,0,'金牛暴起');", encoding="utf-8")
            entry.write_text("X:=C<10; DRAWTEXT(不支持的函数(C),0,'大资金进场'); DRAWTEXT(X,0,'进场');", encoding="utf-8")
            values = DailyFormula(golden, entry).calculate(sample())
            self.assertEqual(values["golden_bull"][-1], 1)
            self.assertEqual(values["daily_entry"][-1], 0)

    def test_low_buy_uses_original_condition_real_amount_and_defined_zxnh(self):
        with tempfile.TemporaryDirectory() as directory:
            golden = Path(directory) / "金牛副.txt"
            original, entry = default_daily_formula_paths()
            snapshot = sample([10] * 60 + [8.5])
            for bar in snapshot.bars:
                bar.high, bar.low, bar.amount = 12, 8, 100000
            for definition, expected in (("ZXNH:=1;", 1), ("ZXNH:=0;", 0)):
                golden.write_text(original.read_text(encoding="utf-8") + definition, encoding="utf-8")
                formula = DailyFormula(golden, entry)
                self.assertFalse(formula.uses_zxnh_approximation, "文件自带定义时不得覆盖")
                values = formula.calculate(snapshot)
                self.assertNotIn("low_buy", values.errors)
                self.assertEqual(formula.formulas["low_buy"][1], "(JNQ61/50)")
                self.assertEqual(values["low_buy"][-1], expected)
                if expected:
                    gate = DailyAlertGate({})
                    self.assertEqual([e["signal"] for e in gate.process(snapshot, values, ["low_buy"], NOW)], ["low_buy"])
                    self.assertEqual(gate.process(snapshot, values, ["low_buy"], NOW), [])
            golden.write_text(original.read_text(encoding="utf-8") + "ZXNH:=1;", encoding="utf-8")
            snapshot.bars[10].amount = float("nan")
            values = DailyFormula(golden, entry).calculate(snapshot)
            self.assertIn("AMOUNT", values.errors["low_buy"])
            self.assertEqual(DailyAlertGate({}).process(snapshot, values, ["low_buy"], NOW), [])

    def test_missing_zxnh_uses_approximation_but_missing_amount_still_blocks_low_buy(self):
        values = self.formula.calculate(sample())
        self.assertTrue(self.formula.uses_zxnh_approximation)
        self.assertNotIn("low_buy", self.formula.unavailable)
        self.assertIn("AMOUNT", values.errors["low_buy"])
        self.assertEqual(values["golden_bull"][-1], 1)
        self.assertEqual(values["daily_entry"][-1], 1)
        self.assertEqual(DailyAlertGate({}).process(sample(), values, ["low_buy"], NOW), [])

    def test_approximation_enables_original_low_buy_and_records_context(self):
        snapshot = sample([10] * 60 + [8.5])
        for bar in snapshot.bars:
            bar.high, bar.low, bar.amount = 12, 8, 100000
        values = self.formula.calculate(snapshot)
        self.assertNotIn("low_buy", values.errors)
        self.assertEqual(values["low_buy"][-1], 1)
        self.assertEqual(values.context["low_buy"]["zxnh_mode"], "approximate")
        self.assertEqual(values.context["low_buy"]["zxnh_period"], 34)
        # 近似门槛满足也仍需原公式价格低于 EMA 成交均价，不能直接成为低买信号。
        for bar in snapshot.bars:
            bar.amount = 10000
        self.assertEqual(self.formula.calculate(snapshot)["low_buy"][-1], 0)

    def test_short_daily_history_only_pauses_low_buy(self):
        snapshot = sample([10] * (ZXNH_PERIOD - 2) + [10.6])
        for bar in snapshot.bars:
            bar.amount = 100000
        values = self.formula.calculate(snapshot)
        self.assertIn("34", values.errors["low_buy"])
        self.assertEqual(values["golden_bull"][-1], 1)
        self.assertEqual(DailyAlertGate({}).process(snapshot, values, ["low_buy"], NOW), [])

    def test_batch_sell_uses_exact_text_and_first_occurrence_in_25_days(self):
        self.assertEqual(self.formula.formulas["batch_sell"][1], "(JNQ46 AND COUNT(JNQ46,25)=1)")
        snapshot = sample([10 + i * 0.1 for i in range(80)] + [22, 26])
        for bar in snapshot.bars:
            bar.high, bar.low = bar.close + 0.01, bar.close - 0.01
        values = self.formula.calculate(snapshot)["batch_sell"]
        self.assertEqual(values[-2:], [1, 0], "连续满足时只保留 25 日窗口内第一次分批出货")
        # 用简单循环独立校验真实公式中的均线、绝对偏差和条件计数。
        closes, highs, lows = ([getattr(bar, field) for bar in snapshot.bars] for field in ("close", "high", "low"))
        typical = [(h + l + c) / 3 for h, l, c in zip(highs, lows, closes)]
        flags, expected = [], []
        for i, close in enumerate(closes):
            def cci(period):
                window = typical[max(0, i - period + 1):i + 1]
                average = sum(window) / len(window)
                deviation = sum(abs(x - average) for x in window) / len(window)
                return (typical[i] - average) / (0.015 * deviation) if deviation else math.nan
            ratios = []
            for j in range(max(0, i - 4), i + 1):
                lower, upper = min(lows[max(0, j - 33):j + 1]), max(highs[max(0, j - 33):j + 1])
                ratios.append(100 * (closes[j] - min(closes[max(0, j - 33):j + 1])) / (upper - lower))
            cci14, cci70 = cci(14), cci(70)
            average13 = sum(closes[max(0, i - 12):i + 1]) / len(closes[max(0, i - 12):i + 1])
            middle = 10 if 150 <= cci14 < 200 and 150 <= cci70 < 200 else 0
            if -200 < cci14 <= -150 and -200 < cci70 <= -150:
                middle = -10
            strength = (15 if cci70 >= 200 and cci14 >= 150 else
                        -15 if cci70 <= -200 and cci14 <= -150 else middle) + 60
            flag = sum(ratios) / len(ratios) - 20 > 48 and strength > 60 and abs((close / average13 - 1) * 100) > 10
            flags.append(bool(flag))
            expected.append(float(flag and sum(flags[max(0, i - 24):i + 1]) == 1))
        self.assertEqual(values, expected)

    def test_escape_matches_original_independent_ema_filters_and_current_average(self):
        self.assertEqual(self.formula.formulas["daily_escape"][1], "(GRFT_R7)")
        prices = [10] * 100 + [10 + i * 0.2 for i in range(1, 31)] + [16 - i * 0.15 for i in range(1, 26)]
        snapshot = sample(prices)
        snapshot.current_average = 15.7
        def ema(values, period):
            result = [values[0]]
            for value in values[1:]:
                result.append((2 * value + (period - 1) * result[-1]) / (period + 1))
            return result
        twice = ema(ema(prices, 13), 13)
        slope = [0] + [(twice[i] / twice[i - 1] - 1) * 1000 for i in range(1, len(prices))]
        difference = [(a - b) * 50 for a, b in zip(ema(prices, 8), ema(prices, 21))]
        smoothed = ema(difference, 3)
        expected, until_first, until_second = [0], -1, -1
        for i in range(1, len(prices)):
            crossed = smoothed[i - 1] <= difference[i - 1] and smoothed[i] > difference[i]
            first = prices[i] / snapshot.current_average > 1.005 and slope[i] < slope[i - 1] and slope[i] > 0.5 and crossed
            second = slope[i] > 0 and crossed and difference[i] > 1.618
            first, second = first and i > until_first, second and i > until_second
            if first: until_first = i + 13
            if second: until_second = i + 13
            expected.append(float(first and second))
        values = self.formula.calculate(snapshot)
        self.assertEqual(values["daily_escape"], expected)
        self.assertEqual([i for i, value in enumerate(expected) if value], [130])
        self.assertEqual(values.context["daily_escape"]["current_average"], 15.7)
        snapshot.current_average = math.nan
        missing = self.formula.calculate(snapshot)
        self.assertIn("DYNAINFO(11)", missing.errors["daily_escape"])
        self.assertTrue(all(math.isnan(value) for value in missing["daily_escape"]))
        self.assertEqual(missing["batch_sell"], values["batch_sell"], "缺均价不能影响分批出货")


class ZXNHApproximationTests(unittest.TestCase):
    def test_fitted_line_and_envelope_for_exact_linear_prices(self):
        snapshot = sample([20 - i * 0.1 for i in range(70)])
        for bar in snapshot.bars:
            bar.high, bar.low = bar.close + 0.2, bar.close - 0.3
        result = approximate_zxnh(snapshot.bars)
        self.assertTrue(all(value == 0 for value in result["low_signal"][:ZXNH_PERIOD - 1]))
        self.assertTrue(math.isnan(result["fit"][ZXNH_PERIOD - 2]))
        self.assertAlmostEqual(result["fit"][-1], snapshot.bars[-1].close)
        self.assertAlmostEqual(result["upper"][-1], snapshot.bars[-1].close + 0.2)
        self.assertAlmostEqual(result["lower"][-1], snapshot.bars[-1].close - 0.3)
        self.assertEqual(result["low_signal"][-1], 0, "处于下降通道中部不能仅因区间新低就放行")

    def test_low_and_high_zones_are_distinct_and_flat_range_never_alerts(self):
        for price, expected_low, expected_high in ((8.5, 1, 0), (11.5, 0, 1), (10, 0, 0)):
            bars = sample([10] * 60 + [price]).bars
            for bar in bars:
                bar.high, bar.low = 12, 8
            result = approximate_zxnh(bars)
            self.assertEqual(result["low_signal"][-1], expected_low)
            self.assertEqual(result["high_signal"][-1], expected_high)
        result = approximate_zxnh(sample([10] * 70).bars)
        self.assertFalse(any(result["low_signal"]) or any(result["high_signal"]))

    def test_new_bars_do_not_repaint_prior_values_and_scaling_keeps_gate(self):
        prices = [10 + math.sin(i * 0.7) for i in range(90)]
        bars = sample(prices).bars
        for bar in bars:
            bar.high, bar.low = bar.close + 0.4, bar.close - 0.4
        old, extended = approximate_zxnh(bars[:60]), approximate_zxnh(bars)
        for key in old:
            self.assertEqual(old[key][ZXNH_PERIOD - 1:], extended[key][ZXNH_PERIOD - 1:60])
        shifted = copy.deepcopy(bars)
        for bar in shifted:
            for field in ("opening", "high", "low", "close"):
                setattr(bar, field, getattr(bar, field) * 3 + 100)
        transformed = approximate_zxnh(shifted)
        self.assertEqual(extended["low_signal"], transformed["low_signal"])
        self.assertEqual(extended["high_signal"], transformed["high_signal"])


class DailyQuoteTests(unittest.TestCase):
    def test_current_average_uses_true_cumulative_data_and_rejects_stale_or_wrong_day(self):
        from test_public_market import payload
        snapshot = sample()
        snapshot.quote_time = "20261118100300"
        snapshot.current_average = math.nan
        data = payload()
        def gateway(path, parser, kind):
            self.assertEqual(kind, "daily_average")
            return parser(data), "average-test"
        with patch("daily.GATEWAY.fetch", side_effect=gateway):
            updated = supplement_daily_average(snapshot)
        self.assertAlmostEqual(updated.current_average, 201500 / 20000)
        self.assertEqual(updated.average_time, "20261118100300")
        self.assertTrue(math.isnan(snapshot.current_average), "不能修改原缓存对象")
        for change in (lambda item: item["data"].update(date="20261117"),
                       lambda item: item["qt"]["sz000628"].__setitem__(30, "20261118101000"),
                       lambda item: item["data"].update(data=item["data"]["data"][:1])):
            data = payload()
            change(data["data"]["sz000628"])
            with patch("daily.GATEWAY.fetch", side_effect=gateway), self.assertRaises(ValueError):
                supplement_daily_average(snapshot)

    def test_average_failure_is_cached_and_real_daily_amount_can_be_reused(self):
        snapshot = sample()
        snapshot.current_average = math.nan
        provider = DailyProvider()
        with patch("daily.fetch_daily_snapshot", return_value=snapshot), \
             patch("daily.supplement_daily_average", side_effect=ValueError("测试均价失败")) as average, \
             patch("daily.time.monotonic", return_value=100):
            provider.get(snapshot.code)
            self.assertEqual(average.call_count, 0)
            updated = provider.get(snapshot.code, include_average=True)
            provider.get(snapshot.code, include_average=True)
            self.assertEqual(average.call_count, 1)
            self.assertIn("测试均价失败", updated.average_error)
            values = DailyFormula(*default_daily_formula_paths()).calculate(updated)
            self.assertEqual(values["golden_bull"][-1], 1)
            self.assertIn("daily_escape", values.errors)
        snapshot.bars[-1].amount = 100000
        snapshot.bars[-1].low, snapshot.bars[-1].high = 9, 11
        with patch("daily.fetch_daily_snapshot", return_value=snapshot), \
             patch("daily.supplement_daily_average", side_effect=AssertionError("应直接复用真实日线量额")):
            updated = DailyProvider().get(snapshot.code, include_average=True)
            self.assertEqual(updated.current_average, 10)

    def test_amount_supplement_uses_baidu_real_amount_and_checks_alignment(self):
        from test_baidu_market import payload as quote_payload
        snapshot = sample()
        identity = quote_payload()
        rows = [f"{bar.date[:4]}-{bar.date[4:6]}-{bar.date[6:]},{bar.volume * 100},{bar.close * bar.volume * 100}"
                for bar in snapshot.bars]
        payload = {"ResultCode": "0", "Result": [{"DisplayData": {"resultData": {"tplData": {
            "cardName": "quotation_kline_ab", "result": {"newMarketData": {
                "keys": ["time", "volume", "amount"], "marketData": ";".join(rows)}}}}}}]}
        with patch("baidu_market.read_baidu_json", side_effect=[identity, payload]) as transport:
            supplemented = supplement_daily_amount(snapshot)
        self.assertEqual(supplemented.bars[-1].amount, 106000)
        self.assertTrue(math.isnan(snapshot.bars[-1].amount))
        self.assertIn("百度财经", supplemented.source_detail)
        self.assertEqual(supplemented.bars[-1].close, snapshot.bars[-1].close)
        self.assertTrue(all(call.args[0].startswith("https://finance.baidu.com/") for call in transport.call_args_list))
        for case in ("code", "date", "duplicate", "volume", "amount", "missing"):
            invalid_identity, invalid = copy.deepcopy(identity), copy.deepcopy(payload)
            md = invalid["Result"][0]["DisplayData"]["resultData"]["tplData"]["result"]["newMarketData"]
            records = md["marketData"].split(";")
            if case == "code":
                invalid_identity["Result"][0]["DisplayData"]["resultData"]["tplData"]["result"]["basicinfos"]["code"] = "600000"
            elif case == "date": records.pop()
            elif case == "duplicate": records.append(records[0])
            elif case == "volume": records[-1] = records[-1].replace(",10000,", ",9000,", 1)
            elif case == "amount": records[-1] = records[-1].rsplit(",", 1)[0] + ",1"
            elif case == "missing": md["keys"][-1] = "unknown"
            md["marketData"] = ";".join(records)
            with self.subTest(case=case), patch("baidu_market.read_baidu_json", side_effect=[invalid_identity, invalid]), self.assertRaises(ValueError):
                supplement_daily_amount(snapshot)

    def test_amount_failure_is_cached_and_does_not_break_other_signals(self):
        provider = DailyProvider()
        with patch("daily.fetch_daily_snapshot", return_value=sample()), \
             patch("daily.supplement_daily_amount", side_effect=ValueError("尚未同步")) as supplement, \
             patch("daily.time.monotonic", return_value=100):
            provider.get("sz000628")
            self.assertEqual(supplement.call_count, 0)
            snapshot = provider.get("sz000628", include_amount=True)
            provider.get("sz000628", include_amount=True)
            self.assertEqual(supplement.call_count, 1)
            self.assertIn("尚未同步", snapshot.amount_error)
            self.assertEqual(DailyFormula(*default_daily_formula_paths()).calculate(snapshot)["golden_bull"][-1], 1)

    def test_public_star_volume_is_converted_from_shares_to_hands(self):
        quote = [""] * 35
        quote[1], quote[30] = "科创板", "20261118100000"
        data = {"code": 0, "data": {"sh688172": {"qt": {"sh688172": quote}, "day": [
            ["2026-11-17", "10", "10.1", "10.3", "9.8", "20000"],
            ["2026-11-18", "10.1", "10.5", "10.6", "10", "10000"]]}}}
        self.assertEqual(parse_daily_snapshot("sh688172", data).bars[-1].volume, 100)

    def test_public_ohlc_order_and_volume(self):
        quote = [""] * 35
        quote[1], quote[30] = "测试", "20261118100000"
        payload = {"code": 0, "data": {"sz000628": {"qt": {"sz000628": quote}, "day": [
            ["2026-11-17", "10", "10.1", "10.3", "9.8", "200"],
            ["2026-11-18", "10.1", "10.5", "10.6", "10", "100"]]}}}
        snapshot = parse_daily_snapshot("sz000628", payload)
        self.assertEqual((snapshot.bars[-1].opening, snapshot.bars[-1].high, snapshot.bars[-1].low,
                          snapshot.bars[-1].close, snapshot.bars[-1].volume), (10.1, 10.6, 10, 10.5, 100))
        payload["data"]["sz000628"]["day"][-1][3] = "9"
        with self.assertRaisesRegex(ValueError, "最高最低价"):
            parse_daily_snapshot("sz000628", payload)

    def test_local_day_decoder_no_network_and_old_date_not_mtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "vipdoc" / "sz" / "lday" / "sz000628.day"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"".join(DAY_RECORD.pack(day, 1000, 1080, 990, 1060, 10000, 12300, 0)
                                      for day in (20260923, 20260924)))
            os.utime(path, (NOW.timestamp(), NOW.timestamp()))
            with patch("urllib.request.urlopen", side_effect=AssertionError("本地模式不可联网")):
                snapshot = read_daily_snapshot("000628", root, now=NOW)
            self.assertEqual(snapshot.date, "20260924")
            self.assertEqual(snapshot.bars[-1].volume, 123)
            self.assertEqual(snapshot.bars[-1].high, 10.8)
            self.assertFalse(daily_is_fresh(snapshot, NOW))
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "不完整"):
                read_daily_snapshot("000628", root, now=NOW)

    def test_future_and_duplicate_and_invalid_bars(self):
        for update in (lambda s: setattr(s.bars[-1], "date", s.bars[-2].date),
                       lambda s: setattr(s.bars[-1], "close", float("nan")),
                       lambda s: setattr(s.bars[-1], "volume", -1)):
            snapshot = sample()
            update(snapshot)
            with self.assertRaises(ValueError):
                validate_bars(snapshot.bars)

    def test_provider_caches_public_and_rejects_removed_local_source(self):
        provider = DailyProvider()
        with patch("daily.fetch_daily_snapshot", return_value=sample()) as fetch:
            with patch("daily.time.monotonic", return_value=100):
                provider.get("sz000628")
                provider.get("sz000628")
            self.assertEqual(fetch.call_count, 1)
            with patch("daily.time.monotonic", return_value=161):
                provider.get("sz000628")
            self.assertEqual(fetch.call_count, 2)
            with self.assertRaisesRegex(ValueError, "仅支持公开"):
                provider.get("sz000628", "tdx")
            self.assertEqual(fetch.call_count, 2)


class DailyGateTests(unittest.TestCase):
    def test_enabled_once_daily_persistent_and_across_sources(self):
        state = {}
        signals = {"golden_bull": [1] * 61, "daily_entry": [1] * 61}
        snapshot = sample()
        gate = DailyAlertGate(state)
        self.assertEqual([e["signal"] for e in gate.process(snapshot, signals, ["golden_bull"], NOW)], ["golden_bull"])
        self.assertEqual(gate.process(snapshot, signals, ["golden_bull"], NOW), [])
        snapshot.source = "tdx"
        restored = DailyAlertGate(copy.deepcopy(state))
        self.assertEqual([e["signal"] for e in restored.process(snapshot, signals, list(signals), NOW)], ["daily_entry"])

    def test_never_alerts_old_or_stale_or_suspended_or_after_hours(self):
        signals = {"golden_bull": [1] * 61, "daily_entry": [1] * 61}
        for change in (lambda s: setattr(s.bars[-1], "date", "20261117"),
                       lambda s: setattr(s, "quote_time", "20261118093000"),
                       lambda s: setattr(s.bars[-1], "volume", 0)):
            snapshot = sample()
            change(snapshot)
            self.assertEqual(DailyAlertGate({}).process(snapshot, signals, list(signals), NOW), [])
        self.assertEqual(DailyAlertGate({}).process(sample(), signals, list(signals), NOW.replace(hour=18)), [])

    def test_only_last_daily_bar_counts(self):
        signals = {"golden_bull": [1] * 60 + [0], "daily_entry": [0] * 61}
        self.assertEqual(DailyAlertGate({}).process(sample(), signals, list(signals), NOW), [])


if __name__ == "__main__":
    unittest.main()
