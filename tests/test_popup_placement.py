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

    def test_top_corner_stacks_down_and_reuses_base(self):
        first = (500, 18, 500, 260)
        second = (500, 320, 500, 340)
        self.assertEqual(popup_y(500, 500, 340, 0, 880, [first], from_top=True), 320)
        self.assertEqual(popup_y(500, 500, 260, 0, 880, [second], from_top=True), 18)
        self.assertIsNone(popup_y(500, 500, 260, 0, 880, [second, first], from_top=True))

    def test_top_corner_stays_on_selected_monitor(self):
        occupied = [(500, -278, 500, 260), (-500, -882, 500, 260), (500, 0, 500, 300)]
        self.assertEqual(popup_y(500, 500, 200, -900, 0, occupied, from_top=True), -882)
