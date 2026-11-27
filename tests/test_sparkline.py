import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sparkline import geometry, make_series, minute_position


class SparklineTests(unittest.TestCase):
    def test_trading_axis_omits_lunch_and_keeps_future_blank(self):
        for minute, fraction in (("0930", 0), ("1000", .125), ("1130", .5), ("1300", .5), ("1500", 1)):
            self.assertEqual(minute_position(minute), fraction)
        for minute in (None, "0929", "1200", "1501", "0960", "９３００", "930"):
            self.assertIsNone(minute_position(minute))
        series = make_series([10, 11], ["0930", "1000"])
        self.assertEqual(series[-1][-1][0], .125)

    def test_invalid_data_produces_gaps_and_never_zero_prices(self):
        series = make_series([10, math.nan, 11], ["0930", "0931", "0932"])
        self.assertEqual(len(series), 2)
        self.assertEqual(make_series([0, -1, math.inf, None], None), ())
        self.assertEqual(make_series([10, 11], ["0930"]), ())
        self.assertEqual(make_series([10, 11], None), (((0, 10), (1, 11)),))

    def test_baseline_crossing_is_split_into_green_and_red(self):
        baseline, strokes = geometry(make_series([9, 11], ["0930", "1500"]), 10, 220, 56)
        self.assertEqual(baseline, 28)
        self.assertEqual([color for _, color in strokes], ["#008542", "#d93025"])
        self.assertEqual(strokes[0][0][-2:], strokes[1][0][:2])
        for coordinates, _ in strokes:
            self.assertTrue(all(6 <= x <= 214 for x in coordinates[::2]))
            self.assertTrue(all(6 <= y <= 50 for y in coordinates[1::2]))

    def test_vertical_scale_uses_highest_and_lowest_points_not_previous_close(self):
        series = make_series([10, 11, 12], ["0930", "1000", "1500"])
        baseline, strokes = geometry(series, 10.5, 220, 56)
        self.assertEqual(baseline, 39)
        self.assertEqual(strokes[0][0][1], 50)
        self.assertEqual(strokes[-1][0][-1], 6)
        _, shifted = geometry(series, 11.5, 220, 56)
        self.assertEqual(shifted[0][0][1], 50)
        self.assertEqual(shifted[-1][0][-1], 6)

    def test_previous_close_outside_range_does_not_compress_chart_or_draw_a_false_baseline(self):
        series = make_series([11, 11.1, 11.2], ["0930", "1000", "1500"])
        for previous, color in ((10, "#d93025"), (12, "#008542"), (None, "#1765b5")):
            with self.subTest(previous=previous):
                baseline, strokes = geometry(series, previous, 220, 56)
                self.assertIsNone(baseline)
                self.assertEqual(strokes[0][0][1], 50)
                self.assertEqual(strokes[-1][0][-1], 6)
                self.assertTrue(all(stroke_color == color for _, stroke_color in strokes))

    def test_single_point_and_flat_prices_stay_centered_with_distant_previous_close(self):
        for prices in ([10], [10, 10]):
            baseline, strokes = geometry(make_series(prices, None), 20, 220, 56)
            self.assertIsNone(baseline)
            for coordinates, color in strokes:
                self.assertTrue(all(abs(y - 28) < 1e-9 for y in coordinates[1::2]))
                self.assertEqual(color, "#008542")

    def test_flat_single_missing_baseline_and_empty_series(self):
        series = make_series([10, 10], ["0930", "1000"])
        baseline, strokes = geometry(series, 10, 220, 56)
        self.assertEqual(strokes[0][1], "#008542")
        self.assertTrue(all(y == baseline for y in strokes[0][0][1::2]))
        self.assertIsNone(geometry(series, None, 220, 56)[0])
        self.assertEqual(geometry(series, None, 220, 56)[1][0][1], "#1765b5")
        self.assertEqual(len(geometry(make_series([10], ["0930"]), 10, 220, 56)[1][0][0]), 2)
        self.assertEqual(geometry((), 10, 220, 56), (None, ()))


if __name__ == "__main__":
    unittest.main()
