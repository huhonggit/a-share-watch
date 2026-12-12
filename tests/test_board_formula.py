"""抓板起爆分时：原条件、独立数值基准、字段缺失及提醒去重。"""
import copy
import math
import statistics
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_paths import board_formula_path, default_formula_paths
from board_formula import BoardFormula
from engine import AlertGate, BOARD_SIGNALS, CHINA, Calculator, Formula, Snapshot


def sample(prices=None, volumes=None, code="sz000628"):
    prices = prices or [10 + math.sin(i * .23) * .1 + i * .001 for i in range(80)]
    volumes = volumes or [100 + (i % 7) * 60 for i in range(len(prices))]
    begin = datetime(2026, 11, 25, 9, 30, tzinfo=CHINA)
    minutes = [(begin + timedelta(minutes=i)).strftime("%H%M") for i in range(len(prices))]
    return Snapshot(code, "测试", "20261125", minutes[-1], prices, volumes,
                    [10.0] * len(prices), 10, max(prices), min(prices),
                    "20261125" + minutes[-1] + "30", minutes, prices[-1], opening=10,
                    opens=list(prices), highs=list(prices), lows=list(prices))


def ema(values, n):
    result = [values[0]]
    for value in values[1:]:
        result.append((2 * value + (n - 1) * result[-1]) / (n + 1))
    return result


def cross(a, b):
    return [0.] + [float(a[i - 1] <= b[i - 1] and a[i] > b[i]) for i in range(1, len(a))]


def filtered(values, n):
    result, blocked = [], -1
    for i, value in enumerate(values):
        hit = bool(value) and i > blocked
        result.append(float(hit))
        if hit:
            blocked = i + n
    return result


class BoardFormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formula = BoardFormula(board_formula_path())

    def test_active_conditions_only_and_scope_isolated(self):
        self.assertEqual(self.formula.conditions.keys(), BOARD_SIGNALS.keys())
        self.assertNotIn("派发", self.formula.conditions)
        snapshot = sample()
        main, galaxy = default_formula_paths()
        board = board_formula_path()
        original = Formula(main, galaxy).calculate(snapshot, .3)
        combined = Formula(main, galaxy, board).calculate(snapshot, .3)
        self.assertFalse(combined[0].errors)
        self.assertEqual(original[1:], combined[1:])
        for key in original[0]:
            self.assertEqual(original[0][key], combined[0][key])

    def test_ignition_matches_original_steps_volume_records_and_gain_limit(self):
        s = sample()
        expected = []
        averages = [statistics.mean(s.volumes[max(0, i - 4):i + 1]) for i in range(len(s.closes))]
        for i, (c, v) in enumerate(zip(s.closes, s.volumes)):
            c1, c2 = s.closes[max(0, i - 1)], s.closes[max(0, i - 2)]
            expected.append(float(averages[i] > averages[max(0, i - 1)] > averages[max(0, i - 2)]
                                  and c >= c1 > c2 and c > statistics.mean(s.closes[:i + 1])
                                  and v > averages[i] and v >= s.volumes[max(0, i - 1)]
                                  and c >= max(s.closes[:i + 1]) and v >= max(s.volumes[:i + 1])
                                  and (c / s.previous - 1) * 100 <= 4.5))
        self.assertTrue(any(expected))
        self.assertEqual(self.formula.calculate(s)["board_ignition"], expected)
        s.previous = 9
        self.assertFalse(any(self.formula.calculate(s)["board_ignition"]))

    def test_capture_and_ema_cross_match_independent_reference(self):
        s = sample()
        buy, sell, highs, lows = [], [], [], []
        last_high = last_low = 0
        for i, price in enumerate(s.closes):
            window = s.closes[max(0, i - 59):i + 1]
            if price == max(window):
                last_high = i
            if price == min(window):
                last_low = i
            highs.append(i - last_high)
            lows.append(i - last_low)
        expected = filtered(cross(lows, highs), 240)
        self.assertTrue(any(expected))
        actual = self.formula.calculate(s)
        self.assertEqual(actual["board_capture"], expected)
        self.assertEqual(actual["board_ema_cross"], cross(ema(s.closes, 30), ema(s.closes, 900)))
        self.assertEqual(actual["board_caution"], cross(ema([p / 10 for p in s.closes], 120),
                                                       ema([p / 10 for p in s.closes], 20)))

    def test_accumulation_matches_sample_std_and_original_strength_cross(self):
        s = sample()
        s.volumes[12], s.volumes[27], s.volumes[51] = 6000, 8000, 9000
        large_buy, large_sell, amount_buy, amount_sell = [], [], [], []
        big_strength, expected = [], []
        bases = [v / c / 3 for v, c in zip(s.volumes, s.closes)]
        for i, (c, v, base) in enumerate(zip(s.closes, s.volumes, bases)):
            window = bases[max(0, i - 19):i + 1]
            threshold = statistics.mean(window) + 1.5 * statistics.stdev(window) if i else math.nan
            big = base > threshold
            gain = (c - s.closes[max(0, i - 1)]) / s.closes[max(0, i - 1)] * 100
            large_buy.append(base if big and gain > .3 else 0)
            large_sell.append(base if big and gain < -.3 else 0)
            amounts = [vv * cc / 100 for cc, vv in zip(s.closes[max(0, i - 19):i + 1],
                                                       s.volumes[max(0, i - 19):i + 1])]
            amount = v * c / 100
            is_large = amount > statistics.mean(amounts) / 8
            amount_buy.append(amount if is_large and gain > .3 else 0)
            amount_sell.append(amount if is_large and gain < -.3 else 0)
            b, a = sum(large_buy[-250:]), sum(large_sell[-250:])
            mb, ma = sum(amount_buy[-250:]), sum(amount_sell[-250:])
            strength = (b - a) / (b + a + .0001) * 100
            amount_strength = (mb - ma) / (mb + ma + .0001) * 100
            big_strength.append(strength)
            expected.append(float(b > a and mb > ma and strength > 20 and amount_strength > 15
                                  and i > 0 and big_strength[i - 1] <= 20))
        self.assertEqual(self.formula.calculate(s)["board_accumulate"], expected)

    def test_support_resistance_buy_sell_preserve_filter_and_levels(self):
        s = sample([9, 9.2, 10, 10.9, 9, 10.9])
        s.high, s.low = 11, 9
        actual = self.formula.calculate(s)
        for key, level in (("board_buy", 9 + 2 * .5 / 9), ("board_sell", 9 + 2 * 8 / 9)):
            expected = filtered(cross(s.closes, [level] * len(s.closes)), 240)
            self.assertTrue(any(expected))
            self.assertEqual(actual[key], expected)
            self.assertEqual(actual.context[key]["level"], [level] * len(s.closes))

    def test_sweep_preserves_code_exclusions_limit_threshold_and_minute_high(self):
        for code, rate, allowed in (("sz000628", .1, True), ("sz300895", .2, True),
                                    ("sh688172", .2, False), ("sz301001", .1, False)):
            with self.subTest(code=code):
                s = sample([10, 10 * (1 + rate - .002), 10 * (1 + rate)], code=code)
                self.assertEqual(self.formula.calculate(s)["board_sweep"][-1], float(allowed))
                s.highs[-1] += .01
                self.assertFalse(self.formula.calculate(s)["board_sweep"][-1])

    def test_full_position_requires_volume_record_and_twenty_bars_after_sweep(self):
        prices = [10] * 10 + [10.01, 10, 10.02, 10, 10.03] + [10.02] * 21 + [10.04]
        s = sample(prices, [100] * (len(prices) - 1) + [1000])
        self.assertEqual(self.formula.calculate(s)["board_full"][-1], 1)
        s.volumes[0] = 2000
        self.assertEqual(self.formula.calculate(s)["board_full"][-1], 0)

    def test_missing_fields_pause_only_dependent_signals(self):
        s = sample()
        s.averages[0] = math.nan
        s.opens = s.highs = s.lows = None
        values = self.formula.calculate(s)
        self.assertEqual(set(values.errors), {"board_add", "board_caution", "board_breakout",
                                            "board_main_entry", "board_sweep", "board_full"})
        self.assertTrue(any(values["board_ignition"]))
        self.assertTrue(all(not any(values[key]) for key in values.errors))
        s.minutes = s.minutes[1:]
        self.assertEqual(set(self.formula.calculate(s).errors), set(BOARD_SIGNALS))

    def test_original_text_changes_drive_conditions_and_digest(self):
        main, galaxy = default_formula_paths()
        board = board_formula_path()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / board.name
            text = self.formula.text.replace("对昨日涨幅:=(C/DYNAINFO(3)-1)*100<=4.50;",
                                             "对昨日涨幅:=(C/DYNAINFO(3)-1)*100<=-50;")
            self.assertNotEqual(text, self.formula.text)
            path.write_text(text, encoding="utf-8")
            self.assertFalse(any(BoardFormula(path).calculate(sample())["board_ignition"]))
            self.assertNotEqual(Formula(main, galaxy, board).digest, Formula(main, galaxy, path).digest)

    def test_new_signal_selection_and_minute_deduplication(self):
        s = sample([10, 10.001, 10.002], [100, 200, 300])
        prefix = copy.deepcopy(s)
        for field in ("closes", "volumes", "averages", "minutes", "opens", "highs", "lows"):
            setattr(prefix, field, getattr(prefix, field)[:2])
        prefix.minute = prefix.minutes[-1]
        gate = AlertGate()
        now = datetime(2026, 11, 25, 9, 33, 30, tzinfo=CHINA)
        enabled = ["board_ignition"]
        self.assertEqual(gate.process(prefix, self.formula.calculate(prefix), enabled, 0, now), [])
        events = gate.process(s, self.formula.calculate(s), enabled, 0, now)
        self.assertEqual([event["signal"] for event in events], enabled)
        self.assertEqual(gate.process(s, self.formula.calculate(s), enabled, 0, now), [])
        muted = AlertGate()
        muted.process(prefix, {}, [], 0, now)
        self.assertEqual(muted.process(s, self.formula.calculate(s), [], 0, now), [])


class FormulaFunctionTests(unittest.TestCase):
    def test_dynamic_windows_ma_zero_hhvbars_ties_and_sample_std(self):
        calc = Calculator({}, {"C": [1., 2., 2., 4.], "N": [1., 2., 3., 4.]}, {})
        self.assertEqual(calc.expression("SUM(C,N)"), [1, 3, 5, 9])
        self.assertEqual(calc.expression("MA(C,0)"), [1, 1.5, 5 / 3, 9 / 4])
        self.assertEqual(calc.expression("HHVBARS(C,N)"), [0, 0, 0, 0])
        values = calc.expression("STD(C,3)")
        self.assertTrue(math.isnan(values[0]))
        self.assertAlmostEqual(values[-1], statistics.stdev([2, 2, 4]))
        self.assertEqual(calc.expression("BARSCOUNT(C)"), [1, 2, 3, 4])
        self.assertEqual(calc.expression("BETWEEN(C,4,2)"), [0, 1, 1, 1])
        self.assertEqual(calc.expression("NOT(C>2)"), [1, 1, 1, 0])


if __name__ == "__main__":
    unittest.main()
