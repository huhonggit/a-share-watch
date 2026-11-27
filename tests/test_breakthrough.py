"""突破原公式回归：名称精确提取、独立数值计算、条件边界及因果性。"""
import copy
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_paths import default_daily_formula_paths
from daily import DailyAlertGate, DailyFormula
from engine import Calculator
from test_daily import NOW, sample


NEW_SIGNALS = ("daily_ignition", "daily_unusual_entry", "daily_main_entry", "daily_large_funds")


def breakout_sample(price=10.8, volume=600):
    snapshot = sample([10] * 130 + [price])
    for bar in snapshot.bars:
        bar.high, bar.low = bar.close + 0.2, bar.close - 0.2
    snapshot.bars[-1].volume = volume
    return snapshot


def strong_breakout_sample():
    snapshot = sample([10] * 130 + [9.8, 10, 11.5])
    for bar in snapshot.bars:
        bar.high, bar.low = bar.close + 0.2, bar.close - 0.2
    snapshot.bars[-1].volume = 600
    return snapshot


class BreakthroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formula = DailyFormula(*default_daily_formula_paths())

    def test_exact_text_extraction(self):
        self.assertEqual(self.formula.formulas["daily_ignition"][1], "(GRFT_U6)")
        self.assertEqual(self.formula.formulas["daily_unusual_entry"][1], "(GRFT_U6=1 AND (GRFT_X9>=5 OR GRFT_W8>=6))")
        self.assertEqual(self.formula.formulas["daily_large_funds"][1], "(GRFT_B4 AND COUNT(GRFT_B4,30)=1)")
        self.assertNotIn("daily_main_entry", self.formula.unavailable)
        self.assertEqual(self.formula.formulas["daily_main_entry"][1], "(GRFT_J0)")

    def test_ignition_and_unusual_match_independent_original_conditions(self):
        snapshot = breakout_sample()
        # 包括再跌回均线、随后重新突破的场景，校验 BARSLAST 的 7 日限制。
        snapshot = sample([10 + math.sin(i * 0.21) * 0.3 for i in range(150)] + [10.8, 9.8, 10.9])
        for i, bar in enumerate(snapshot.bars):
            bar.high, bar.low = bar.close + 0.2, bar.close - 0.2
            bar.volume = 600 if i % 13 == 0 else 100
        closes = [bar.close for bar in snapshot.bars]
        averages = [sum(closes[max(0, i - 119):i + 1]) / len(closes[max(0, i - 119):i + 1])
                    for i in range(len(closes))]
        ignition, unusual, last_gain = [], [], None
        for i, bar in enumerate(snapshot.bars):
            gain = (bar.close - closes[max(0, i - 1)]) / closes[max(0, i - 1)] * 100
            if gain >= 5:
                last_gain = i
            above_all = all(bar.close > sum(closes[max(0, i - n + 1):i + 1]) / len(closes[max(0, i - n + 1):i + 1])
                            for n in (5, 10, 20, 30, 60))
            hit = (i > 0 and closes[i - 1] <= averages[i - 1] and bar.close > averages[i]
                   and above_all and last_gain is not None and i - last_gain <= 7
                   and bar.high > snapshot.bars[i - 1].high)
            previous_volumes = [b.volume for b in snapshot.bars[max(0, i - 5):i]] or [bar.volume]
            ratio = bar.volume / (sum(previous_volumes) / len(previous_volumes))
            ignition.append(float(hit))
            unusual.append(float(hit and (ratio >= 5 or gain >= 6)))
        values = self.formula.calculate(snapshot)
        self.assertTrue(any(ignition) and any(unusual))
        self.assertEqual(values["daily_ignition"], ignition)
        self.assertEqual(values["daily_unusual_entry"], unusual)

    def test_unusual_requires_ignition_and_either_volume_or_gain(self):
        for price, volume, expected in ((10.55, 400, 0), (10.55, 500, 1), (10.8, 100, 1)):
            with self.subTest(price=price, volume=volume):
                values = self.formula.calculate(breakout_sample(price, volume))
                self.assertEqual(values["daily_ignition"][-1], 1)
                self.assertEqual(values["daily_unusual_entry"][-1], expected)
        snapshot = breakout_sample()
        snapshot.bars[-2].high = 12
        values = self.formula.calculate(snapshot)
        self.assertEqual(values["daily_ignition"][-1], 0)
        self.assertEqual(values["daily_unusual_entry"][-1], 0)

    def test_large_funds_matches_independent_sma_and_first_in_30_days(self):
        snapshot = sample([10 + math.sin(i * 0.4) * 0.3 for i in range(100)] + [10.8, 10.9])
        for i, bar in enumerate(snapshot.bars):
            bar.opening = bar.close - 0.05
            bar.high, bar.low, bar.volume = bar.close + 0.2, bar.close - 0.2, 100 + i * 3
        def sma(values, n):
            result = [values[0]]
            for value in values[1:]:
                result.append((value + (n - 1) * result[-1]) / n)
            return result
        def line(field):
            oscillator = []
            for i, bar in enumerate(snapshot.bars):
                window = snapshot.bars[max(0, i - 74):i + 1]
                lower, upper = min(b.low for b in window), max(b.high for b in window)
                oscillator.append((getattr(bar, field) - lower) / (upper - lower) * 100)
            first = sma(oscillator, 20)
            return [100 - 3 * a + 2 * b for a, b in zip(first, sma(first, 15))]
        close_line, open_line = line("close"), line("opening")
        flags, expected = [], []
        for i, bar in enumerate(snapshot.bars):
            previous = snapshot.bars[max(0, i - 1)]
            hit = close_line[i] < open_line[max(0, i - 1)] and bar.volume > previous.volume and bar.close > previous.close
            flags.append(bool(hit))
            expected.append(float(hit and sum(flags[max(0, i - 29):i + 1]) == 1))
        self.assertTrue(any(expected))
        self.assertEqual(self.formula.calculate(snapshot)["daily_large_funds"], expected)
        simple = breakout_sample()
        self.assertEqual(self.formula.calculate(simple)["daily_large_funds"][-1], 1)
        simple.bars[-1].volume = simple.bars[-2].volume
        self.assertEqual(self.formula.calculate(simple)["daily_large_funds"][-1], 0)

    def test_new_conditions_are_causal_and_deduplicate_each_signal_independently(self):
        snapshot = breakout_sample()
        values = self.formula.calculate(snapshot)
        keys = [key for key in NEW_SIGNALS if key not in values.errors]
        self.assertEqual(len(keys), 4)
        state = {}
        events = DailyAlertGate(state).process(snapshot, values, keys, NOW)
        self.assertEqual({event["signal"] for event in events}, set(keys) - {"daily_main_entry"})
        self.assertEqual(DailyAlertGate(copy.deepcopy(state)).process(snapshot, values, keys, NOW), [])
        prefix = copy.deepcopy(snapshot)
        prefix.bars = prefix.bars[:100]
        old = self.formula.calculate(prefix)
        for key in keys:
            self.assertEqual(old[key], values[key][:100], key)

    def test_missing_optional_label_does_not_disable_other_signals(self):
        golden, entry = default_daily_formula_paths()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "突破.txt"
            path.write_text(entry.read_text(encoding="utf-8").replace("★起爆点", "其它绘图文字"), encoding="utf-8")
            formula = DailyFormula(golden, path)
            values = formula.calculate(breakout_sample())
            self.assertIn("daily_ignition", values.errors)
            self.assertEqual(values["daily_unusual_entry"][-1], 1)
            self.assertEqual(values["daily_large_funds"][-1], 1)
            self.assertEqual(values["daily_entry"][-1], 1)

    def test_strong_breakout_uses_exact_label_and_does_not_match_old_name(self):
        golden, entry = default_daily_formula_paths()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "突破.txt"
            path.write_text(entry.read_text(encoding="utf-8") +
                            "DRAWTEXT(C>REF(C,1),40,'主力进场');", encoding="utf-8")
            formula = DailyFormula(golden, path)
            values = formula.calculate(breakout_sample())
            self.assertNotIn("daily_main_entry", formula.unavailable)
            self.assertNotIn("daily_main_entry", values.errors)
            self.assertEqual(formula.formulas["daily_main_entry"][1], "(GRFT_J0)")
            self.assertEqual(values["daily_main_entry"][-1], 0)
            path.write_text(entry.read_text(encoding="utf-8").replace("强势突破", "其它文字"), encoding="utf-8")
            formula = DailyFormula(golden, path)
            self.assertIn("daily_main_entry", formula.unavailable)
            values = formula.calculate(strong_breakout_sample())
            self.assertIn("daily_main_entry", values.errors)
            self.assertEqual(DailyAlertGate({}).process(strong_breakout_sample(), values, ["daily_main_entry"], NOW), [])

    def test_strong_breakout_matches_independent_original_calculation_and_filter(self):
        snapshot = sample([10] * 130 + [9.8, 10, 11.5, 9.8, 10, 11.5] + [10] * 16 + [11.7])
        for bar in snapshot.bars:
            bar.high, bar.low = bar.close + 0.2, bar.close - 0.2
            bar.volume = 600 if bar.close > 11 else 100
        prices = [bar.close for bar in snapshot.bars]
        def smooth(values, period, weight):
            result = [values[0]]
            for value in values[1:]:
                result.append((weight * value + (period - weight) * result[-1]) / period)
            return result
        def ema(values, n):
            return smooth(values, n + 1, 2)
        changes = [0] + [prices[i] - prices[i - 1] for i in range(1, len(prices))]
        positive, absolute = [max(x, 0) for x in changes], [abs(x) for x in changes]
        rsi = {}
        for period in (12, 56):
            rsi[period] = [up / total * 100 if total else math.nan for up, total in
                           zip(smooth(positive, period, 1), smooth(absolute, period, 1))]
        base = ema(prices, 23)
        dynamic = []
        for i, bar in enumerate(snapshot.bars):
            weight = abs(((3.48 * bar.close + bar.high + bar.low) / 4 - base[i]) / base[i])
            value = (2.15 * bar.close + bar.low + bar.high) / 4
            dynamic.append(value if i == 0 else weight * value + (1 - weight) * dynamic[-1])
        threshold = [x * 1.1 for x in ema(dynamic, 200)]
        fast, slow = ema(prices, 5), ema(prices, 29)
        expected, raw_hits, until = [], [], -1
        for i, bar in enumerate(snapshot.bars):
            volumes = [b.volume for b in snapshot.bars[max(0, i - 88):i + 1]]
            prior = max(0, i - 1)
            window = snapshot.bars[max(0, prior - 29):prior + 1]
            narrow = (max(b.high for b in window) / min(b.low for b in window) - 1) * 100 <= 30
            hit = (i > 0 and prices[prior] <= threshold[prior] and prices[i] > threshold[i]
                   and prices[prior] * 1.097 < prices[i] and rsi[12][i] > rsi[56][i]
                   and fast[i] > slow[i] and bar.volume > sum(volumes) / len(volumes) and narrow)
            if hit:
                raw_hits.append(i)
            accepted = hit and i > until
            if accepted:
                until = i + 15
            expected.append(float(accepted))
        self.assertIn(135, raw_hits)
        self.assertEqual([i for i, value in enumerate(expected) if value], [132, 152])
        actual = self.formula.calculate(snapshot)
        self.assertNotIn("daily_main_entry", actual.errors)
        self.assertEqual(actual["daily_main_entry"], expected)
        snapshot.bars = snapshot.bars[:140]
        self.assertEqual(self.formula.calculate(snapshot)["daily_main_entry"], expected[:140])

    def test_strong_breakout_guards_and_daily_deduplication(self):
        snapshot = strong_breakout_sample()
        values = self.formula.calculate(snapshot)
        self.assertEqual(values["daily_main_entry"][-1], 1)
        state = {}
        self.assertEqual(len(DailyAlertGate(state).process(snapshot, values, ["daily_main_entry"], NOW)), 1)
        self.assertEqual(DailyAlertGate(copy.deepcopy(state)).process(snapshot, values, ["daily_main_entry"], NOW), [])
        for change in (lambda s: setattr(s.bars[-1], "volume", 100),
                       lambda s: setattr(s.bars[-2], "low", 7)):
            changed = copy.deepcopy(snapshot)
            change(changed)
            self.assertEqual(self.formula.calculate(changed)["daily_main_entry"][-1], 0)
        # 只满足价格突破，RSI 和资金量条件未满足时不能发出强势突破。
        self.assertEqual(self.formula.calculate(breakout_sample(11.5))["daily_main_entry"][-1], 0)


class NewFunctionTests(unittest.TestCase):
    def calculate(self, expression, prices):
        return Calculator({}, {"C": prices}, {}).expression(expression)

    def test_sma_weights_and_missing_values(self):
        self.assertEqual(self.calculate("SMA(C,3,1)", [3, 6, 9]), [3, 4, 17 / 3])
        self.assertEqual(self.calculate("SMA(C,5,5)", [3, 6, 9]), [3, 6, 9])
        values = self.calculate("SMA(C,3,1)", [math.nan, 3, math.nan, 6])
        self.assertTrue(math.isnan(values[0]))
        self.assertEqual(values[1:], [3, 3, 4])
        for expression in ("SMA(C,0,1)", "SMA(C,3,0)", "SMA(C,3,4)", "SMA(C,3,C)", "SMA(C,3)"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                self.calculate(expression, [3, 6, 9])

    def test_barslast_resets_and_never_invents_previous_hit(self):
        values = self.calculate("BARSLAST(C)", [0, 0, 1, 0, 0, 1, 0])
        self.assertTrue(all(math.isnan(value) for value in values[:2]))
        self.assertEqual(values[2:], [0, 1, 2, 0, 1])
        self.assertNotEqual(self.calculate("BARSLAST(C)<=7", [0] * 20)[-1], 1)

    def test_expma_is_ema_and_dma_supports_variable_weights(self):
        self.assertEqual(self.calculate("EXPMA(C,3)", [1, 3, 5]), [1, 2, 3.5])
        self.assertEqual(self.calculate("DMA(C,0.5)", [1, 3, 5]), [1, 2, 3.5])
        for actual, expected in zip(self.calculate("DMA(C,C/10)", [1, 3, 5]), [1, 1.6, 3.3]):
            self.assertAlmostEqual(actual, expected)
        for weight in ("0", "1", "-0.1", "1.1", "0/0"):
            with self.subTest(weight=weight), self.assertRaises(ValueError):
                self.calculate(f"DMA(C,{weight})", [1, 3, 5])


if __name__ == "__main__":
    unittest.main()
