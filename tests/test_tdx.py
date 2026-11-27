import copy
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import AlertGate, CHINA, Formula, is_fresh
from tdx import (DAY_RECORD, MINUTE_RECORD, detect_tdx_directory, get_snapshot,
                 read_tdx_snapshot, vipdoc_directory)


def minute_record(day, minute, close, amount=100000, shares=10000):
    date = (day.year - 2004) * 2048 + day.month * 100 + day.day
    return MINUTE_RECORD.pack(date, minute, close, close + 0.1, close - 0.1,
                              close, amount, shares, 0)


class TdxTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.vipdoc = self.root / "vipdoc"
        self.minutes = self.vipdoc / "sz" / "minline" / "sz000628.lc1"
        self.daily = self.vipdoc / "sz" / "lday" / "sz000628.day"
        self.minutes.parent.mkdir(parents=True)
        self.daily.parent.mkdir(parents=True)
        self.now = datetime(2026, 11, 18, 10, 3, 30, tzinfo=CHINA)
        self.previous_day = self.now.replace(day=17)
        self.minutes.write_bytes(minute_record(self.previous_day, 900, 9.8) +
                                 minute_record(self.now, 571, 10) +
                                 minute_record(self.now, 572, 10.1, 202000, 20000) +
                                 minute_record(self.now, 603, 10.2, 102000, 10000))
        self.daily.write_bytes(DAY_RECORD.pack(20261117, 980, 990, 970, 980, 100000.0, 10000, 0))

    def snapshot(self):
        return read_tdx_snapshot("000628", self.root, "高新发展", self.now)

    def test_install_and_vipdoc_paths(self):
        self.assertEqual(vipdoc_directory(self.root), self.vipdoc)
        self.assertEqual(vipdoc_directory(self.vipdoc), self.vipdoc)
        for path in ("", self.root / "missing"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                vipdoc_directory(path)

    def test_reads_minutes_units_vwap_ohlc_and_previous(self):
        s = self.snapshot()
        self.assertEqual(s.source, "tdx")
        self.assertEqual(s.name, "高新发展")
        self.assertEqual(s.date, "20261118")
        self.assertEqual(s.minutes, ["0930", "0931", "1002"])
        self.assertEqual(s.quote_time, "20261118100300")
        self.assertEqual(s.volumes, [100, 200, 100])
        self.assertAlmostEqual(s.averages[-1], 404000 / 40000)
        self.assertAlmostEqual(s.previous, 9.8)
        self.assertAlmostEqual(s.high, 10.3, places=4)
        self.assertAlmostEqual(s.low, 9.9, places=4)
        self.assertTrue(is_fresh(s, self.now))

    def test_ignores_current_unfinished_and_future_minutes(self):
        with self.minutes.open("ab") as file:
            file.write(minute_record(self.now, 604, 10.3))
        self.assertEqual(self.snapshot().minute, "1002")

    def test_old_file_stays_old_even_if_mtime_is_today(self):
        s = read_tdx_snapshot("000628", self.root, now=self.now.replace(day=19))
        self.assertEqual(s.date, "20261118")
        self.assertFalse(is_fresh(s, self.now.replace(day=19)))
        self.assertEqual(s.quote_time, "20261118100300")

    def test_previous_close_uses_data_date_not_today(self):
        with self.daily.open("ab") as file:
            file.write(DAY_RECORD.pack(20261118, 1000, 1100, 900, 1050, 100000.0, 10000, 0))
        self.assertEqual(self.snapshot().previous, 9.8)

    def test_previous_close_can_come_from_minute_history(self):
        self.daily.unlink()
        self.assertAlmostEqual(self.snapshot().previous, 9.8, places=4)

    def test_stale_daily_file_does_not_override_newer_minute_close(self):
        self.daily.write_bytes(DAY_RECORD.pack(20261116, 800, 900, 700, 850, 100000.0, 10000, 0))
        self.assertAlmostEqual(self.snapshot().previous, 9.8, places=4)

    def test_missing_previous_close_is_reported(self):
        self.daily.unlink()
        self.minutes.write_bytes(minute_record(self.now, 571, 10))
        with self.assertRaisesRegex(ValueError, "前一交易日"):
            self.snapshot()

    def test_missing_empty_partial_or_corrupt_file(self):
        original = self.minutes.read_bytes()
        for raw in (b"", original + b"x", minute_record(self.now, 571, float("nan")),
                    minute_record(self.now, 603, 10) + minute_record(self.now, 572, 10)):
            self.minutes.write_bytes(raw)
            with self.subTest(raw_size=len(raw)), self.assertRaises(ValueError):
                self.snapshot()
        self.minutes.unlink()
        with self.assertRaisesRegex(ValueError, "文件不存在"):
            self.snapshot()

    def test_local_mode_never_uses_network(self):
        with (patch("tdx.china_now", return_value=self.now),
              patch("tdx.fetch_snapshot", side_effect=AssertionError("本地模式不能访问网络"))):
            result = get_snapshot("000628", "tdx", str(self.root), "高新发展")
            self.assertEqual(result.source, "tdx")
            self.minutes.unlink()
            with self.assertRaisesRegex(ValueError, "文件不存在"):
                get_snapshot("000628", "tdx", str(self.root))

    def test_public_mode_routes_to_public_provider(self):
        with patch("tdx.fetch_snapshot", return_value="PUBLIC") as public:
            self.assertEqual(get_snapshot("000628", "public"), "PUBLIC")
            public.assert_called_once_with("000628")
        with self.assertRaises(ValueError):
            get_snapshot("000628", "unknown")

    def test_switching_source_has_independent_baseline(self):
        public = self.snapshot()
        public.source, public.minute = "public", "0931"
        public.minutes, public.closes = public.minutes[:2], public.closes[:2]
        local = self.snapshot()
        gate = AlertGate()
        gate.process(public, {"moneybag": [0, 0]}, ["moneybag"], 0, self.now)
        self.assertEqual(gate.process(local, {"moneybag": [0, 0, 1]}, ["moneybag"], 0, self.now), [])
        public = copy.deepcopy(local)
        public.source = "public"
        events = gate.process(public, {"moneybag": [0, 0, 1]}, ["moneybag"], 0, self.now)
        self.assertEqual(len(events), 1)

    def test_auto_detect_respects_tdx_home(self):
        with patch.dict(os.environ, {"TDX_HOME": str(self.root)}):
            self.assertEqual(detect_tdx_directory(), str(self.root))

    def test_local_snapshot_runs_both_signal_formulas(self):
        path = Path(__file__).parent
        formula = Formula(path / "fixture_formula.txt", path / "fixture_galaxy.txt")
        signals, support, resistance = formula.calculate(self.snapshot(), 0.3)
        self.assertIn("moneybag", signals)
        self.assertIn("dealer", signals)
        self.assertEqual(len(support), 3)
        self.assertEqual(len(resistance), 3)


if __name__ == "__main__":
    unittest.main()
