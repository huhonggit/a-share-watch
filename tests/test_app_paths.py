import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_paths import (FORMULA_NAMES, DAILY_FORMULA_NAMES, board_formula_path, bundled_formula_paths,
                       default_formula_paths, default_daily_formula_paths, persistent_icon_path, resource_path)
from engine import Formula
from daily import DailyFormula


class ResourceTests(unittest.TestCase):
    def test_icon_cache_survives_program_location_change_and_repairs_corruption(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            content = resource_path("app.ico").read_bytes()
            original, moved = root / "old" / "app.ico", root / "new disk" / "app.ico"
            for path in (original, moved):
                path.parent.mkdir()
                path.write_bytes(content)
            with patch("app_paths.resource_path", return_value=original):
                first = persistent_icon_path(root / "settings")
            with patch("app_paths.resource_path", return_value=moved):
                second = persistent_icon_path(root / "settings")
                self.assertEqual(first, second)
                self.assertEqual(second.read_bytes(), content)
                second.write_bytes(b"damaged cache")
                self.assertEqual(persistent_icon_path(root / "settings").read_bytes(), content)
            self.assertTrue(first.is_relative_to(root / "settings" / "icons"))

    def test_builtin_formulas_load_without_user_files(self):
        with patch("pathlib.Path.home", side_effect=AssertionError("不应访问用户或桌面目录")):
            paths = default_formula_paths()
            self.assertEqual(paths, bundled_formula_paths()[:len(FORMULA_NAMES)])
            self.assertIn("moneybag", Formula(*paths).conditions)
            daily_paths = default_daily_formula_paths()
            self.assertEqual(daily_paths + (board_formula_path(),), bundled_formula_paths()[len(FORMULA_NAMES):])
            self.assertIn("golden_bull", DailyFormula(*daily_paths).formulas)

    def test_desktop_and_exe_neighbor_cannot_override_bundled_formulas(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            desktop = root / "home" / "Desktop"
            desktop.mkdir(parents=True)
            neighbor = root / "program" / "formulas"
            neighbor.mkdir(parents=True)
            for name in FORMULA_NAMES + DAILY_FORMULA_NAMES:
                (desktop / name).write_text("invalid desktop formula", encoding="utf-8")
                (neighbor / name).write_text("invalid neighbor formula", encoding="utf-8")
            for frozen in (False, True):
                with self.subTest(frozen=frozen), patch("pathlib.Path.home", return_value=root / "home"), \
                     patch.object(sys, "executable", str(root / "program" / "A股盯盘.exe")), \
                     patch.object(sys, "frozen", frozen, create=True):
                    paths = default_formula_paths() + default_daily_formula_paths()
                    self.assertEqual(paths + (board_formula_path(),), bundled_formula_paths())
                    self.assertIn("moneybag", Formula(*paths[:len(FORMULA_NAMES)]).conditions)
                    self.assertIn("golden_bull", DailyFormula(*paths[len(FORMULA_NAMES):]).formulas)

    def test_missing_bundled_formula_reports_error_instead_of_external_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing-resources"
            with patch("app_paths.resource_path", return_value=missing):
                paths = default_formula_paths()
                self.assertEqual(paths, tuple(missing / name for name in FORMULA_NAMES))
                with self.assertRaises(FileNotFoundError):
                    Formula(*paths)


if __name__ == "__main__":
    unittest.main()
