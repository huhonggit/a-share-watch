import unittest
from app import popup_y


class PopupPlacementTests(unittest.TestCase):
    def test_stacks_above_existing_window_and_reuses_base(self):
        first = (500, 512, 500, 350)
        second = (500, 210, 500, 260)
        self.assertEqual(popup_y(500, 500, 260, 0, 880, [first]), 210)
        self.assertEqual(popup_y(500, 500, 260, 0, 880, [second]), 602)

    def test_reports_full_column_without_overlapping(self):
        self.assertIsNone(popup_y(500, 500, 350, 0, 880, [(500, 220, 500, 650)]))

    def test_popup_on_adjacent_lower_monitor_does_not_shift_upper_popup(self):
        self.assertEqual(popup_y(500, 500, 200, -900, 0, [(500, 0, 500, 300)]), -218)
