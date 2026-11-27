import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import default_quote_workers


class QuoteWorkerTests(unittest.TestCase):
    def test_uses_cpu_count_including_single_core_and_above_old_limits(self):
        for cores in (1, 2, 8, 16, 32, 64):
            with self.subTest(cores=cores), patch("app.os.cpu_count", return_value=cores):
                self.assertEqual(default_quote_workers(), cores)

    def test_unknown_or_invalid_cpu_count_defaults_to_eight(self):
        for cores in (None, 0, -1):
            with self.subTest(cores=cores), patch("app.os.cpu_count", return_value=cores):
                self.assertEqual(default_quote_workers(), 8)

    def test_cpu_query_failure_defaults_to_eight(self):
        for error in (OSError("CPU 信息不可用"), NotImplementedError("不支持 CPU 查询")):
            with self.subTest(error=type(error).__name__), patch("app.os.cpu_count", side_effect=error):
                self.assertEqual(default_quote_workers(), 8)


if __name__ == "__main__":
    unittest.main()
