import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, poll_delay
from tdx_refresh import MINUTE_COMMAND, TdxRefresher, WindowsTdxBackend, stock_message_code


class RefreshTests(unittest.TestCase):
    def test_market_encoding(self):
        self.assertEqual(stock_message_code("600519"), 7600519)
        self.assertEqual(stock_message_code("000628"), 6000628)
        self.assertEqual(stock_message_code("920001"), 4920001)
        with self.assertRaises(ValueError):
            stock_message_code("sz600519")

    def test_only_enabled_codes_passed_in_order_and_deduplicated(self):
        backend = Mock()
        backend.find_window.return_value = 123
        refresher = TdxRefresher(backend, settle_seconds=0)
        self.assertEqual(refresher.refresh(["000628", "sz000628", "688172"], "install"), 2)
        backend.find_window.assert_called_once_with("install")
        self.assertEqual([call.args for call in backend.open_minute.call_args_list],
                         [(123, "sz000628"), (123, "sh688172")])

    def test_stop_cancels_remaining_refreshes(self):
        backend, cancel = Mock(), threading.Event()
        backend.open_minute.side_effect = lambda *_: cancel.set()
        self.assertEqual(TdxRefresher(backend).refresh(["000628", "688172"], "install", cancel), 1)
        self.assertEqual(backend.open_minute.call_count, 1)
        backend.reset_mock()
        self.assertEqual(TdxRefresher(backend).refresh(["000628"], "install", cancel), 0)
        backend.find_window.assert_not_called()

    def test_failure_is_reported_and_does_not_retry_or_broadcast(self):
        backend = Mock()
        backend.open_minute.side_effect = OSError("客户端未响应")
        with self.assertRaisesRegex(OSError, "未响应"):
            TdxRefresher(backend).refresh(["000628", "688172"], "install")
        self.assertEqual(backend.open_minute.call_count, 1)

    def test_directed_stock_and_minute_messages(self):
        # 只验证协议，不向用户正在运行的客户端发送测试消息。
        backend = WindowsTdxBackend.__new__(WindowsTdxBackend)
        backend.stock_message = 50000
        backend.send = Mock()
        backend.user = Mock()
        backend.open_minute(123, "sz000628")
        self.assertEqual([call.args for call in backend.send.call_args_list],
                         [(123, 0, 0)])
        self.assertEqual([call.args for call in backend.user.PostMessageW.call_args_list],
                         [(123, 50000, 6000628, 0), (123, 0x111, MINUTE_COMMAND, 0)])

    def test_one_second_setting_and_elapsed_poll_delay(self):
        app = App.__new__(App)
        app.config = dict(DEFAULTS, interval=1)
        app.imports = ()
        app.validate_config()
        app.config["interval"] = 0
        with self.assertRaisesRegex(ValueError, "interval"):
            app.validate_config()
        self.assertEqual(poll_delay(1, 100, 100.25), 750)
        self.assertEqual(poll_delay(1, 100, 102), 100)


if __name__ == "__main__":
    unittest.main()
