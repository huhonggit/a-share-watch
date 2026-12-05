import math
import unittest

from engine import Calculator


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
