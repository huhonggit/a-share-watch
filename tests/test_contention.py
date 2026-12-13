import json
import multiprocessing
import time
import unittest
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import Mock, patch

from app import App, POPUP_BATCH_SIZE
from daily import DailyProvider
from engine import atomic_json
from market_process import MarketClient, MarketData
from test_daily import sample


def write_documents(path, writer, gate):
    gate.wait(timeout=20)
    for index in range(25):
        atomic_json(path, {"writer": writer, "data": str(index) * 1000})


class ContentionTests(unittest.TestCase):
    def test_history_fallback_isolates_bad_record_and_finishes_batch(self):
        event = {"signal": "valid", "code": "sz000628", "name": "测试", "detail": "提醒"}
        for memory in (True, False):
            with self.subTest(memory=memory):
                app = Mock(pending_history=0, generation=1, messages=SimpleQueue())
                app.history_store.memory = memory
                app.signal_labels.return_value = {"valid": "有效"}
                failed = Future()
                failed.set_exception(OSError("database offline"))
                app.history_writer.submit.return_value = failed
                app.queue_records = lambda entries: App.queue_records(app, entries)
                App.store_alerts(app, [None, {"signal": "valid"}, event])
                kinds = []
                while not app.messages.empty():
                    kinds.append(app.messages.get_nowait()[0])
                self.assertEqual(kinds, ["invalid_alert", "invalid_alert", "notify_alert"] +
                                 ([] if memory else ["log_failed", "history_done"]))
                if memory:
                    app.history_store.append.assert_called_once()

    def test_modal_popup_backlog_drains_in_order_across_ui_ticks(self):
        app = Mock(popups=[], busy=False, pending_popup_events=deque())
        events = list(range(POPUP_BATCH_SIZE * 3 + 1))
        app.root.tk.call.return_value = "modal"
        App.dispatch_popups(app, events)
        app.notify.assert_not_called()
        app.root.tk.call.return_value = ""
        for _ in range(4):
            App.dispatch_popups(app, [])
        batches = [call.args[0] for call in app.notify.call_args_list]
        self.assertLessEqual(max(map(len, batches)), POPUP_BATCH_SIZE)
        self.assertEqual([event for batch in batches for event in batch], events)
        self.assertFalse(app.pending_popup_events)

    def test_atomic_save_from_four_processes(self):
        ctx = multiprocessing.get_context("spawn")
        gate = ctx.Barrier(4)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            processes = [ctx.Process(target=write_documents, args=(path, writer, gate))
                         for writer in range(4)]
            try:
                for process in processes:
                    process.start()
                for process in processes:
                    process.join(30)
                    self.assertEqual(process.exitcode, 0)
            finally:
                for process in processes:
                    if process.is_alive():
                        process.terminate()
                        process.join()
            result = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(result["writer"], range(4))
            self.assertEqual(result["data"], "24" * 1000)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_daily_fetch_coalesces_only_matching_codes(self):
        provider = DailyProvider()
        gate = Barrier(8)
        entered, release = Event(), Event()
        snapshot = sample()

        def fetch(code):
            if code == "sz000628":
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("second symbol blocked")
            return snapshot

        def get_same():
            gate.wait(timeout=5)
            return provider.get("sz000628")

        with patch("daily.fetch_daily_snapshot", side_effect=fetch) as transport, ThreadPoolExecutor(9) as pool:
            same = [pool.submit(get_same) for _ in range(8)]
            try:
                self.assertTrue(entered.wait(5))
                self.assertIs(pool.submit(provider.get, "sh600000").result(timeout=3), snapshot)
            finally:
                release.set()
            self.assertTrue(all(job.result(timeout=5) is snapshot for job in same))
            self.assertEqual(transport.call_count, 2)

    def test_daily_failure_can_retry_and_idle_data_expires(self):
        provider = DailyProvider()
        snapshot = sample()
        with patch("daily.fetch_daily_snapshot", side_effect=[OSError("offline"), snapshot, snapshot]):
            with self.assertRaises(OSError):
                provider.get("sz000628")
            self.assertIs(provider.get("sz000628"), snapshot)
            with patch("daily.time.monotonic", return_value=time.monotonic() + 400):
                provider.get("sh600000")
            self.assertNotIn("sz000628", provider.cache)

    def test_upstream_reset_keeps_healthy_market_process(self):
        client = MarketClient(None)
        client.manager = manager = Mock()
        client.proxy = MarketData()
        with patch("market_process.fetch_snapshot", side_effect=[ConnectionResetError("upstream"), "ok"]):
            with self.assertRaisesRegex(OSError, "upstream"):
                client.minute("sh600000")
            self.assertIs(client.manager, manager)
            manager.shutdown.assert_not_called()
            self.assertEqual(client.minute("sh600000"), "ok")

