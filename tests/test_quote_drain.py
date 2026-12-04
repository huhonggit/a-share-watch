import queue
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import App


class QuoteDrainTests(unittest.TestCase):
    def test_burst_yields_and_schedules_only_one_state_write(self):
        messages = queue.Queue()
        pending = {str(index): 1 for index in range(80)}
        for code in pending:
            messages.put(("done", 0, code))
        app = SimpleNamespace(closing=False, messages=messages, pending_quotes=pending,
                              root=Mock(), drain=Mock(), state_path=None,
                              gate=SimpleNamespace(state={}), state_save_timer=None,
                              save_signal_state=Mock())
        with patch("app.atomic_json", side_effect=lambda *_: time.sleep(0.004)) as write:
            App.drain(app)
        self.assertFalse(messages.empty())
        self.assertLess(len(pending), 80)
        write.assert_not_called()
        app.root.after.assert_any_call(250, app.save_signal_state)
        app.root.after.assert_any_call(10, app.drain)
