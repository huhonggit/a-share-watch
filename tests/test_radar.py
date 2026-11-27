import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from radar import RadarLauncher, query_script, radar_code, radar_size, write_json
from app_paths import resource_path


class RadarTests(unittest.TestCase):
    def test_stock_codes_and_query_script(self):
        for code in ("688172", "sh688172", "sz000001", "bj920000"):
            self.assertEqual(radar_code(code), code[-6:])
            self.assertIn(json.dumps(code[-6:]), query_script(code))
        for code in (None, "60000", "600000';alert(1)", "６０００００", "ab600000", "688172.html"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                query_script(code)

    def test_size_restoration_clamping_and_invalid_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "radar-window.json"
            self.assertEqual(radar_size(directory, (1920, 1080)), {"width": 1280, "height": 800, "maximized": False})
            write_json(path, {"width": 1100, "height": 720, "maximized": True})
            self.assertEqual(radar_size(directory, (900, 600)), {"width": 900, "height": 600, "maximized": True})
            write_json(path, {"width": True, "height": -1})
            self.assertEqual(radar_size(directory, (1920, 1080))["width"], 1280)
            self.assertFalse(list(directory.glob("*.tmp")))

    def test_launch_deduplicates_clicks_and_only_stops_owned_children(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, child = Mock(), Mock()
            child.poll.return_value = None
            launcher = RadarLauncher(root, temporary, Mock())
            with patch("radar.subprocess.Popen", return_value=child) as popen:
                launcher.open("sh688172")
                with patch("radar.time.monotonic", return_value=100000):
                    launcher.open("688172")
            self.assertEqual(popen.call_count, 1)
            command = popen.call_args.args[0]
            self.assertEqual(command[command.index("--radar") + 1], "688172")
            session = launcher.children[0][1]
            self.assertTrue((session / "activate.json").exists())
            self.assertEqual(launcher.by_code["688172"], launcher.children[0])
            with patch("radar.threading.Thread") as thread:
                launcher.close()
                self.assertTrue((session / "stop").exists())
                thread.assert_called_once()
            launcher.cleanup(session)
            self.assertFalse(session.exists())

    def test_distinct_stocks_and_reopening_a_closed_window(self):
        with tempfile.TemporaryDirectory() as temporary:
            launcher = RadarLauncher(Mock(), temporary, Mock())
            first, second, reopened = Mock(), Mock(), Mock()
            for child in (first, second, reopened):
                child.poll.return_value = None
            with patch("radar.subprocess.Popen", side_effect=(first, second, reopened)) as popen:
                launcher.open("sh688172")
                launcher.open("sz000001")
                launcher.open("sh688172")
                self.assertEqual(popen.call_count, 2)
                original_session = launcher.by_code["688172"][1]
                (original_session / "closing").touch()
                launcher.open("sh688172")
                self.assertEqual(popen.call_count, 3)
                self.assertIs(launcher.by_code["688172"][0], reopened)
            first.poll.return_value, first.returncode = 0, 0
            launcher.poll()
            self.assertIs(launcher.by_code["688172"][0], reopened)
            self.assertFalse(original_session.exists())
            with patch("radar.threading.Thread"):
                sessions = [session for _, session in launcher.children]
                launcher.close()
            self.assertFalse(launcher.by_code)
            for session in sessions:
                launcher.cleanup(session)

    def test_html_contains_the_original_query_controls(self):
        html = resource_path("大单雷达功能加强整合版.html").read_text(encoding="utf-8")
        self.assertIn('id="codeInput"', html)
        self.assertIn('id="btnQuery"', html)
        self.assertIn('mainMonitorDetail', html)


if __name__ == "__main__":
    unittest.main()
