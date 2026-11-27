"""用独立进程验证异常记录，避免修改测试宿主的全局异常钩子。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CrashLogTests(unittest.TestCase):
    def test_thread_and_main_exceptions_are_written_with_faulthandler_enabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            script = """
import faulthandler, sys, threading
from crash_log import install_crash_logging
path = install_crash_logging(sys.argv[1])
assert install_crash_logging(sys.argv[1]) == path
assert faulthandler.is_enabled()
def fail():
    raise RuntimeError('thread-crash-probe')
thread = threading.Thread(target=fail, name='quote-probe')
thread.start()
thread.join()
try:
    raise ValueError('main-crash-probe')
except ValueError:
    sys.excepthook(*sys.exc_info())
print(str(path))
"""
            result = subprocess.run([sys.executable, "-c", script, temporary], cwd=ROOT,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            paths = list(Path(temporary).glob("crash-*.log"))
            self.assertEqual(len(paths), 1)
            content = paths[0].read_text(encoding="utf-8")
            self.assertIn("thread-crash-probe", content)
            self.assertIn("main-crash-probe", content)
            self.assertIn("quote-probe", content)
            self.assertIn("Traceback", content)


if __name__ == "__main__":
    unittest.main()
