import queue
import time
import unittest
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch

from app import App, QuoteBatch


class QuoteDrainTests(unittest.TestCase):
    def test_popup_failure_does_not_stop_next_drain(self):
        app = SimpleNamespace(closing=False, messages=queue.Queue(), root=Mock(), pending_history=0,
                              dispatch_popups=Mock(side_effect=[RuntimeError("模拟弹窗失败"), None]),
                              write_error=Mock(), log=Mock())
        app.drain = lambda: App.drain(app)
        app.drain()
        app.log.assert_called_once_with("弹窗错误", "", "", "模拟弹窗失败")
        app.write_error.assert_called_once()
        delay, next_drain = app.root.after.call_args.args
        self.assertEqual(delay, 150)
        next_drain()
        self.assertEqual(app.dispatch_popups.call_count, 2)
        self.assertEqual(app.root.after.call_count, 2)

    def test_burst_yields_and_schedules_only_one_state_write(self):
        messages = queue.Queue()
        pending = {str(index): QuoteBatch(1, Event()) for index in range(80)}
        for code in pending:
            messages.put(("done", 0, code))
        app = SimpleNamespace(closing=False, messages=messages, pending_quotes=pending,
                              root=Mock(tk=Mock(call=Mock(return_value=""))), drain=Mock(), state_path=None,
                              dispatch_popups=Mock(),
                              gate=SimpleNamespace(state={}), state_save_timer=None,
                              save_signal_state=Mock())
        with patch("app.atomic_json", side_effect=lambda *_: time.sleep(0.004)) as write:
            App.drain(app)
        self.assertFalse(messages.empty())
        self.assertLess(len(pending), 80)
        write.assert_not_called()
        app.root.after.assert_any_call(250, app.save_signal_state)
        app.root.after.assert_any_call(10, app.drain)
