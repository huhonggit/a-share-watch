import copy
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import (AlertGate, Calculator, CHINA, Formula, Snapshot, atomic_json,
                    is_fresh, normalize_code, parse_snapshot, read_text)

FIXTURE = Path(__file__).with_name("fixture_formula.txt")
GALAXY = Path(__file__).with_name("fixture_galaxy.txt")


def sample(closes=None, minutes=None):
    closes = closes if closes is not None else [10, 10.1, 10.2]
    minutes = minutes or [f"100{i}" for i in range(len(closes))]
    return Snapshot("sh600000", "测试股票", "20261118", minutes[-1], closes,
                    [3000.0] * len(closes), [11.0] * len(closes), 10, 11, 9,
                    "20261118100330", minutes, closes[-1])


def now(hour=10, minute=3, second=30):
    return datetime(2026, 11, 18, hour, minute, second, tzinfo=CHINA)


def payload():
    quote = [""] * 35
    for i, value in {1: "测试股票", 3: "10.2", 4: "10", 30: "20261118100330", 33: "11", 34: "9"}.items():
        quote[i] = value
    return {"code": 0, "data": {"sh600000": {"qt": {"sh600000": quote}, "data": {
        "date": "20261118", "data": ["1000 10 100 100000", "1001 10.1 150 150500",
                                     "1002 10.2 200 201500", "1003 10.3 220 222100"]}}}}


class CodeTests(unittest.TestCase):
    def test_markets_and_leading_zero(self):
        for value, expected in (("600519", "sh600519"), ("000001", "sz000001"),
                                ("301001.SZ", "sz301001"), ("920001.BJ", "bj920001"), ("bj830001", "bj830001")):
            self.assertEqual(normalize_code(value), expected)

    def test_invalid_or_mismatched_codes(self):
        for code in ("sz600519", "123", "000001.sh", "123456", "sh600000.sz", "600000;exit",
                     "sz588170", "159915.SH", "520499", "519300", "508000", "58817０"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                normalize_code(code)

    def test_shanghai_and_shenzhen_etf_codes(self):
        for code, expected in (("588170", "sh588170"), ("SH588170", "sh588170"),
                               ("588170.SH", "sh588170"), ("520520", "sh520520"),
                               ("159915", "sz159915"), ("158001.SZ", "sz158001")):
            with self.subTest(code=code):
                self.assertEqual(normalize_code(code), expected)


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.formula = Formula(FIXTURE)

    def calc(self, expression, closes=None):
        calc = Calculator({}, {"C": closes or [1, 2, 3, 4, 5]}, {})
        return calc.expression(expression)

    def test_extract_real_conditions(self):
        self.assertEqual(self.formula.conditions["accumulate"], "CTB10")
        self.assertEqual(self.formula.conditions["dealer"], "CTC4")
        self.assertEqual(self.formula.conditions["institution"], "主力差>0 AND REF(主力差,1)<=0")

    def test_ema(self):
        self.assertEqual(self.calc("EMA(C,3)", [1, 3, 5]), [1, 2, 3.5])

    def test_ref_smooths_front(self):
        self.assertEqual(self.calc("REF(C,2)", [1, 2, 3, 4]), [1, 1, 1, 2])

    def test_cross_and_equality(self):
        self.assertEqual(self.calc("CROSS(C,2)", [1, 2, 3, 1, 3]), [0, 0, 1, 0, 1])
        self.assertEqual(self.calc("LONGCROSS(C,2,2)", [1, 1, 3, 1, 2, 3]), [0, 0, 1, 0, 0, 0])

    def test_filter_period_is_not_extended_by_suppressed_events(self):
        self.assertEqual(self.calc("FILTER(C>0,2)", [1] * 7), [1, 0, 0, 1, 0, 0, 1])

    def test_rolling_and_cumulative(self):
        self.assertEqual(self.calc("SUM(C,0)", [2, 1, 4]), [2, 3, 7])
        self.assertEqual(self.calc("HHV(C,2)", [3, 1, 2, 4]), [3, 3, 2, 4])
        self.assertEqual(self.calc("LLV(C,2)", [3, 1, 2, 4]), [3, 1, 1, 2])

    def test_absolute_mean_deviation_and_count(self):
        self.assertEqual(self.calc("ABS(C)", [-2, 0, 3]), [2, 0, 3])
        self.assertEqual(self.calc("MA(C,2)", [1, 3, 5]), [1, 2, 4])
        self.assertEqual(self.calc("AVEDEV(C,2)", [1, 3, 5]), [0, 1, 1])
        self.assertEqual(self.calc("COUNT(C>1,2)", [2, 0, 3, 4]), [1, 1, 1, 2])
        for period in (0, -1):
            self.assertEqual(self.calc(f"COUNT(C>1,{period})", [2, 0, 3, 4]), [1, 1, 2, 3])
        self.assertEqual(self.calc("MA(C,0)", [1, 3, 5]), [1, 2, 3])
        with self.assertRaises(ValueError):
            self.calc("MA(C,-1)")
        with self.assertRaises(ValueError):
            self.calc("AVEDEV(C,0)")

    def test_boolean_precedence_and_negative_literal(self):
        self.assertEqual(self.calc("C>2 AND C<4 OR C=1", [1, 2, 3, 4]), [1, 0, 1, 0])
        self.assertEqual(self.calc("IF(C<-0.3,2,3)", [-1, 0]), [2, 3])

    def test_zero_division_does_not_create_signal(self):
        self.assertTrue(math.isnan(self.calc("C/0")[0]))
        self.assertEqual(self.calc("IF(C/0,1,0)"), [0] * 5)
        result = self.formula.calculate(sample([10] * 120, ["1000"] * 120), 0.3)[0]
        self.assertFalse(any(result["accumulate"]))
        self.assertFalse(any(result["dealer"]))

    def test_levels_and_threshold(self):
        s = sample([9.1, 10, 10.8])
        signals, support, resistance = self.formula.calculate(s, 0.3)
        self.assertAlmostEqual(support[-1], 9 + 2 * 0.5 / 9)
        self.assertAlmostEqual(resistance[-1], 9 + 2 * 8 / 9)
        self.assertEqual(signals["support"], [1, 0, 0])
        self.assertEqual(signals["pressure"], [0, 0, 1])

    def test_institution_condition(self):
        s = sample([10, 9.9, 10.1], ["1000", "1001", "1002"])
        s.volumes = [3000, 2200, 5000]
        signals, _, _ = self.formula.calculate(s, 0.3)
        self.assertEqual(signals["institution"], [0, 0, 1])

    def test_changed_formula_is_used(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "formula.txt"
            path.write_text(FIXTURE.read_text(encoding="utf-8").replace("CTB10,C,'●吸筹'", "C>10,C,'●吸筹'"), encoding="utf-8")
            signals = Formula(path).calculate(sample([9, 10, 11]), 0.3)[0]
            self.assertEqual(signals["accumulate"], [0, 0, 1])

    def test_unsupported_function_fails_loading(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "formula.txt"
            path.write_text(FIXTURE.read_text(encoding="utf-8").replace("EMA(C,8)", "UNSUPPORTED(C,8)"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "UNSUPPORTED"):
                Formula(path)

    def test_no_code_execution(self):
        for expression in ("__import__('os')", "C.__class__", "OPEN(C)"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                self.calc(expression)

    def test_gbk_and_utf16(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "formula.txt"
            for encoding in ("gb18030", "utf-16", "utf-8-sig"):
                path.write_bytes(FIXTURE.read_text(encoding="utf-8").encode(encoding))
                self.assertIn("支撑", read_text(path))
                self.assertIn("dealer", Formula(path).conditions)


class SourceTests(unittest.TestCase):
    def test_completed_minutes_and_incremental_volume(self):
        snapshot = parse_snapshot("sh600000", payload())
        self.assertEqual(snapshot.minutes, ["1000", "1001", "1002"])
        self.assertEqual(snapshot.volumes, [100, 50, 50])
        self.assertAlmostEqual(snapshot.averages[-1], 201500 / 20000)

    def test_filters_after_hours(self):
        data = payload()
        data["data"]["sh600000"]["qt"]["sh600000"][30] = "20261118160100"
        data["data"]["sh600000"]["data"]["data"] += ["1500 10.4 300 300000", "1530 10.4 300 300000"]
        snapshot = parse_snapshot("sh600000", data)
        self.assertEqual(snapshot.minute, "1500")
        self.assertNotIn("1530", snapshot.minutes)

    def test_broken_dates_or_volume_fail(self):
        for change in ("date", "volume", "nan", "response"):
            data = payload()
            if change == "date":
                data["data"]["sh600000"]["data"]["date"] = "20261117"
            elif change == "volume":
                data["data"]["sh600000"]["data"]["data"][1] = "1001 10.1 1 150500"
            elif change == "nan":
                data["data"]["sh600000"]["data"]["data"][1] = "1001 nan 150 150500"
            else:
                data["code"] = -1
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_snapshot("sh600000", data)

    def test_freshness(self):
        self.assertTrue(is_fresh(sample(), now()))
        self.assertFalse(is_fresh(sample(), now(10, 8)))
        self.assertFalse(is_fresh(sample(), now().replace(day=19)))
        self.assertFalse(is_fresh(sample(), now(12, 1)))


class GalaxyTests(unittest.TestCase):
    def setUp(self):
        self.formula = Formula(FIXTURE, GALAXY)
        self.prices = [10 - i * 0.03 for i in range(50)] + [8.5 + i * 0.05 for i in range(80)]

    def test_moneybag_matches_slow_cross_strength(self):
        slow, strength, expected = self.prices[0], self.prices[0], [0]
        for price in self.prices[1:]:
            old_slow, old_strength = slow, strength
            slow = slow + 2 / 26 * (price - slow)
            strength = strength + 2 / 61 * (slow - strength)
            expected.append(float(old_slow <= old_strength and slow > strength))
        values = self.formula.calculate(sample(self.prices), 0.3)[0]["moneybag"]
        self.assertEqual(values, expected)
        self.assertEqual(sum(values), 1)

    def test_moneybag_constant_prices_do_not_fire(self):
        values = self.formula.calculate(sample([10] * 120), 0.3)[0]["moneybag"]
        self.assertFalse(any(values))

    def test_formula_scopes_do_not_override_primary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "galaxy.txt"
            path.write_text("H1:=999;" + GALAXY.read_text(encoding="utf-8"), encoding="utf-8")
            original = Formula(FIXTURE).calculate(sample(), 0.3)
            combined = Formula(FIXTURE, path).calculate(sample(), 0.3)
            self.assertEqual(original[1:], combined[1:])

    def test_changed_icon_condition_is_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "galaxy.txt"
            path.write_text(GALAXY.read_text(encoding="utf-8").replace("CROSS(慢线,强弱)", "CLOSE>10"), encoding="utf-8")
            values = Formula(FIXTURE, path).calculate(sample([9, 10, 11]), 0.3)[0]["moneybag"]
            self.assertEqual(values, [0, 0, 1])
            self.assertNotEqual(self.formula.digest, Formula(FIXTURE, path).digest)

    def test_missing_moneybag_fails_loading(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "galaxy.txt"
            path.write_text(GALAXY.read_text(encoding="utf-8").replace(",强弱,9)", ",强弱,1)"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "分时买入"):
                Formula(FIXTURE, path)

    def test_moneybag_obeys_selection_and_deduplication(self):
        gate = AlertGate()
        gate.process(sample([10, 10], ["1000", "1001"]), {"moneybag": [0, 0]}, ["moneybag"], 0, now())
        events = gate.process(sample(), {"moneybag": [0, 0, 1]}, ["moneybag"], 0, now())
        self.assertEqual([event["signal"] for event in events], ["moneybag"])
        self.assertEqual(gate.process(sample(), {"moneybag": [0, 0, 1]}, ["moneybag"], 0, now()), [])
        muted = AlertGate()
        muted.process(sample([10, 10], ["1000", "1001"]), {"moneybag": [0, 0]}, [], 0, now())
        self.assertEqual(muted.process(sample(), {"moneybag": [0, 0, 1]}, [], 0, now()), [])


class GateTests(unittest.TestCase):
    def setUp(self):
        self.gate = AlertGate()
        self.enabled = ["accumulate", "pressure"]
        self.base = sample([10, 10], ["1000", "1001"])
        self.gate.process(self.base, {"accumulate": [1, 1]}, self.enabled, 0, now())

    def test_startup_suppresses_existing(self):
        gate = AlertGate()
        self.assertEqual(gate.process(sample(), {"accumulate": [1, 1, 1]}, self.enabled, 0, now()), [])

    def test_new_minute_once_and_only_enabled(self):
        signals = {"accumulate": [0, 0, 1], "dealer": [0, 0, 1]}
        events = self.gate.process(sample(), signals, self.enabled, 0, now())
        self.assertEqual([e["signal"] for e in events], ["accumulate"])
        self.assertEqual(self.gate.process(sample(), signals, self.enabled, 0, now()), [])

    def test_cooldown(self):
        self.gate.process(sample(), {"accumulate": [0, 0, 1]}, self.enabled, 180, now())
        s = sample([10] * 4, ["1000", "1001", "1002", "1003"])
        s.quote_time = "20261118100430"
        self.assertEqual(self.gate.process(s, {"accumulate": [1] * 4}, self.enabled, 180, now(10, 4)), [])

    def test_restart_creates_new_baseline(self):
        state = copy.deepcopy(self.gate.state)
        restarted = AlertGate(json.loads(json.dumps(state)))
        self.assertEqual(restarted.process(sample(), {"accumulate": [1] * 3}, self.enabled, 0, now()), [])

    def test_old_or_delayed_data_no_alerts(self):
        self.assertEqual(self.gate.process(sample(), {"accumulate": [1] * 3}, self.enabled, 0, now(10, 8)), [])

    def test_near_level_only_on_entry(self):
        events = self.gate.process(sample(), {"pressure": [0, 0, 1]}, self.enabled, 0, now())
        self.assertEqual(len(events), 1)
        s = sample([10] * 4, ["1000", "1001", "1002", "1003"])
        s.quote_time = "20261118100430"
        self.assertEqual(self.gate.process(s, {"pressure": [0, 0, 1, 1]}, self.enabled, 0, now(10, 4)), [])

    def test_date_rollover_does_not_replay(self):
        s = sample()
        s.date, s.quote_time = "20261119", "20261119100330"
        self.assertEqual(self.gate.process(s, {"accumulate": [1] * 3}, self.enabled, 0, now().replace(day=19)), [])

    def test_every_unseen_recent_minute_is_processed(self):
        s = sample([10] * 4, ["1000", "1001", "1002", "1003"])
        s.quote_time = "20261118100430"
        events = self.gate.process(s, {"accumulate": [0, 0, 1, 1]}, self.enabled, 0, now(10, 4))
        self.assertEqual([e["minute"] for e in events], ["1002", "1003"])

    def test_limit_up_seal_reduction_uses_live_bid_volume(self):
        gate = AlertGate()
        first = sample([10, 11], ["1002", "1003"])
        first.limit_bid_volume, first.limit_ask_volume = 1000, 1000
        gate.process(first, {"limit_up_seal_reduce": [0, 0]}, ["limit_up_seal_reduce"], 0, now())
        latest = sample([10, 11, 11], ["1002", "1003", "1004"])
        latest.quote_time = "20261118100430"
        latest.limit_bid_volume, latest.limit_ask_volume = 400, 1000
        events = gate.process(latest, {"limit_up_seal_reduce": [0, 0, 0]},
                              ["limit_up_seal_reduce"], 0, now(10, 4))
        self.assertEqual([event["signal"] for event in events], ["limit_up_seal_reduce"])


class PersistenceTests(unittest.TestCase):
    def test_atomic_unicode_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            atomic_json(path, {"name": "股票", "code": "000001"})
            atomic_json(path, {"name": "新名称", "code": "000002"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["name"], "新名称")
            self.assertFalse(path.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
