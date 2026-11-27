import os
import struct
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import CHINA, is_fresh
from tdx import DAY_RECORD, read_lc1_snapshot, read_tdx_snapshot
from tdx_cache import TFZ_RECORD
from test_stock_search import tnf_record
from test_tdx import minute_record


class IntradayCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.hq = self.root / "T0002" / "hq_cache"
        self.hq.mkdir(parents=True)
        self.minute_file = self.root / "vipdoc" / "sz" / "minline" / "sz000628.lc1"
        self.minute_file.parent.mkdir(parents=True)
        self.daily = self.root / "vipdoc" / "sz" / "lday" / "sz000628.day"
        self.daily.parent.mkdir(parents=True)
        self.daily.write_bytes(DAY_RECORD.pack(20260923, 5700, 5800, 5600, 5700, 10000.0, 1000, 0) +
                               DAY_RECORD.pack(20261117, 1000, 1100, 900, 1000, 10000.0, 1000, 0))
        self.now = datetime(2026, 11, 18, 10, 3, 30, tzinfo=CHINA)
        self.minute_file.write_bytes(minute_record(self.now.replace(month=9, day=24), 900, 57.78))
        self.write_cache()

    def write_cache(self, codes=("000628",), filled=33):
        header = bytearray(50)
        struct.pack_into("<I", header, 42, 20261118)
        (self.hq / "szs.tnf").write_bytes(header + b"".join(tnf_record(code, "高新发展", "GXFZ") for code in codes))
        block = bytearray(26 * 240)
        for slot in range(240):
            minute = 570 + slot if slot < 120 else 780 + slot - 120
            price = 10 + slot * 0.01 if slot < filled else 0
            TFZ_RECORD.pack_into(block, slot * 26, minute, price, 10.0 if price else 0,
                                 100 + slot if price else 0, bytes(12))
        index = b"".join(struct.pack("<BI", 1 if code == "000628" else 0,
                                      len(codes) * 5 if code == "000628" else 0) for code in codes)
        self.cache_file = self.hq / "sz.tfz"
        self.cache_file.write_bytes(index + block)
        os.utime(self.cache_file, (self.now.timestamp(), self.now.timestamp()))

    def read(self, now=None):
        return read_tdx_snapshot("000628", self.root, "高新发展", now or self.now)

    def test_today_cache_wins_over_september_offline_file(self):
        snapshot = self.read()
        self.assertEqual(snapshot.date, "20261118")
        self.assertEqual(snapshot.minute, "1003")
        self.assertAlmostEqual(snapshot.current, 10.32, places=4)
        self.assertEqual(snapshot.previous, 10)
        self.assertEqual(snapshot.volumes[:3], [100, 101, 102])
        self.assertEqual(snapshot.averages[0], 10)
        self.assertIn(".tfz", snapshot.source_detail)
        self.assertTrue(is_fresh(snapshot, self.now))

    def test_directory_ordinal_locates_correct_stock_block(self):
        self.write_cache(codes=("000001", "000628"))
        self.assertAlmostEqual(self.read().current, 10.32, places=4)

    def test_partial_last_minute_is_not_used(self):
        self.write_cache(filled=34)
        self.assertEqual(self.read().minute, "1003")
        self.assertEqual(len(self.read().closes), 33)

    def test_file_update_for_another_stock_does_not_freshen_this_stock(self):
        later = self.now + timedelta(hours=1)
        os.utime(self.cache_file, (later.timestamp(), later.timestamp()))
        snapshot = self.read(later)
        self.assertEqual(snapshot.quote_time, "20261118100300")
        self.assertFalse(is_fresh(snapshot, later))

    def test_cache_date_must_match_file_date(self):
        earlier = self.now - timedelta(days=1)
        os.utime(self.cache_file, (earlier.timestamp(), earlier.timestamp()))
        with self.assertRaisesRegex(ValueError, "日期与交易日不一致"):
            self.read()

    def test_missing_stock_cache_does_not_fall_back_to_september(self):
        data = bytearray(self.cache_file.read_bytes())
        struct.pack_into("<BI", data, 0, 0, 0)
        self.cache_file.write_bytes(data)
        os.utime(self.cache_file, (self.now.timestamp(), self.now.timestamp()))
        with self.assertRaisesRegex(ValueError, "2026-09-24"):
            self.read()

    def test_absent_cache_rejects_very_old_minute_data(self):
        self.cache_file.unlink()
        (self.hq / "szs.tnf").unlink()
        with self.assertRaisesRegex(ValueError, "没有近期本地行情"):
            self.read()
        self.assertEqual(read_lc1_snapshot("000628", self.root, now=self.now).date, "20260924")

    def test_invalid_address_and_partial_block_are_rejected(self):
        for raw in (struct.pack("<BI", 1, 6) + bytes(6240), self.cache_file.read_bytes()[:-1]):
            self.cache_file.write_bytes(raw)
            os.utime(self.cache_file, (self.now.timestamp(), self.now.timestamp()))
            with self.assertRaises(ValueError):
                self.read()

    def test_newer_completed_lc1_is_selected(self):
        self.minute_file.write_bytes(minute_record(self.now, 605, 10.5))
        snapshot = self.read(self.now.replace(minute=6))
        self.assertIn(".lc1", snapshot.source_detail)
        self.assertAlmostEqual(snapshot.current, 10.5)

    def test_same_completed_minute_prefers_ohlc_file(self):
        self.minute_file.write_bytes(minute_record(self.now, 603, 10.32))
        self.assertIn(".lc1", self.read().source_detail)

    def test_interior_missing_minute_is_rejected(self):
        raw = bytearray(self.cache_file.read_bytes())
        TFZ_RECORD.pack_into(raw, 5 + 26, 571, 0, 0, 0, bytes(12))
        self.cache_file.write_bytes(raw)
        os.utime(self.cache_file, (self.now.timestamp(), self.now.timestamp()))
        with self.assertRaisesRegex(ValueError, "缺少中间分钟"):
            self.read()

    def test_local_cache_lookup_never_calls_public_provider(self):
        with patch("tdx.fetch_snapshot", side_effect=AssertionError("不允许联网")):
            self.assertEqual(self.read().date, "20261118")


if __name__ == "__main__":
    unittest.main()
