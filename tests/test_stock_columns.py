import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import normalize_stock_widths
from engine import optional_price
from test_engine import sample
from ui_theme import colors
from stock_table import quote_color


class StockColumnsTests(unittest.TestCase):
    def test_quote_colors_compare_actual_prices_including_unchanged(self):
        self.assertEqual(quote_color(10.0001, 10), colors.DANGER)
        self.assertEqual(quote_color(9, 10), colors.SUCCESS)
        self.assertEqual(quote_color(10, 10), colors.SUCCESS)
        for invalid in (0, -1, math.nan, math.inf, None, True):
            self.assertIsNone(quote_color(10, invalid))
            self.assertIsNone(quote_color(invalid, 10))

    def test_change_is_relative_to_previous_close_not_opening(self):
        snapshot = sample()
        snapshot.opening, snapshot.previous, snapshot.current = 12, 10, 11
        self.assertAlmostEqual(snapshot.change_percent, 10)
        snapshot.current = 9.5
        self.assertAlmostEqual(snapshot.change_percent, -5)
        snapshot.current = 10
        self.assertEqual(snapshot.change_percent, 0)

    def test_missing_price_or_previous_close_has_no_percentage(self):
        for field in ("previous", "current"):
            for value in (0, -1, math.nan, math.inf):
                with self.subTest(field=field, value=value):
                    snapshot = sample()
                    setattr(snapshot, field, value)
                    self.assertTrue(math.isnan(snapshot.change_percent))

    def test_optional_opening_never_uses_estimated_prices(self):
        self.assertEqual(optional_price("37.03"), 37.03)
        for value in (None, "", "--", 0, -1, "NaN", "inf", True):
            with self.subTest(value=value):
                self.assertTrue(math.isnan(optional_price(value)))

    def test_width_settings_ignore_only_invalid_and_obsolete_columns(self):
        self.assertEqual(normalize_stock_widths({"code": 125, "opening": 180, "change": 150,
            "price": True, "name": "200", "support": 0, "time": 10001, "old_column": 100}),
            {"code": 125, "opening": 180, "change": 150})
        for value in (None, [], "broken"):
            self.assertEqual(normalize_stock_widths(value), {})


if __name__ == "__main__":
    unittest.main()
