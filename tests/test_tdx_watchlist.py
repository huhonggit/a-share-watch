import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tdx_watchlist import detect_watchlist_root, read_watchlist


class TdxWatchlistTests(unittest.TestCase):
    def test_detects_watchlist_without_a_market_data_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "T0002" / "blocknew" / "ZXG.blk"
            path.parent.mkdir(parents=True)
            path.write_text("1600519\n0000001\n2920001\n1588170\n0159915\n1600519\n1399001\ninvalid\n",
                            encoding="utf-8-sig")
            with patch("tdx_watchlist.candidate_tdx_roots", return_value=[root / "missing", root]):
                self.assertEqual(detect_watchlist_root(), root)
                self.assertEqual(read_watchlist(root), (["sh600519", "sz000001", "bj920001", "sh588170", "sz159915"], 2))
