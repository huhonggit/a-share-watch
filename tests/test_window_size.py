import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows_shell import normalize_window_size


class WindowSizeTests(unittest.TestCase):
    def test_accepts_normal_size_and_optional_maximized_state(self):
        self.assertEqual(normalize_window_size({"width": 1120, "height": 720}),
                         {"width": 1120, "height": 720, "maximized": False})
        self.assertEqual(normalize_window_size({"width": 1120, "height": 720, "maximized": True}),
                         {"width": 1120, "height": 720, "maximized": True})

    def test_invalid_size_cannot_reset_other_settings_or_reach_tk_geometry(self):
        for value in (None, [], "1120x720", {}, {"width": 1120}, {"width": True, "height": 720},
                      {"width": "1120", "height": 720}, {"width": 1120, "height": 0},
                      {"width": -1, "height": 720}, {"width": 100001, "height": 720}):
            with self.subTest(value=value):
                self.assertIsNone(normalize_window_size(value))

    def test_hidden_and_invalid_state_flags_do_not_restore_hidden_windows(self):
        for flag in ("iconic", "withdrawn", "zoomed", 1, None):
            self.assertFalse(normalize_window_size({"width": 1120, "height": 720, "maximized": flag})["maximized"])


if __name__ == "__main__":
    unittest.main()
