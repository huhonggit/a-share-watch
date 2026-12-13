import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
import unittest
from unittest.mock import patch

from history_store import AlertHistoryWriter, HistoryStore


def entry(detail):
    return dict(category="提醒", signal="吸筹", code="sh600000", detail=detail)


class AsyncHistoryTests(unittest.TestCase):
    def test_slow_disk_accepts_parallel_producers_and_close_flushes_in_order(self):
        with TemporaryDirectory() as directory:
            writer = AlertHistoryWriter(directory)
            entered, release = Event(), Event()
            writer_threads = set()
            append = HistoryStore.append

            def slow(store, *args, **kwargs):
                writer_threads.add(get_ident())
                entered.set()
                if not release.wait(10):
                    raise TimeoutError("disk was not released")
                return append(store, *args, **kwargs)

            def producer(number):
                return [writer.submit([entry(f"{number}-{i}")]) for i in range(100)]

            with patch.object(HistoryStore, "append", slow):
                try:
                    first = writer.submit([entry("first")])
                    self.assertTrue(entered.wait(3))
                    with ThreadPoolExecutor(8) as producers:
                        futures = [f for batch in producers.map(producer, range(8)) for f in batch]
                    self.assertFalse(first.done() or any(f.done() for f in futures))
                    state = Path(directory) / "state.json"
                    saved = writer.save_state(state, {"checkpoint": 800})
                    last = writer.submit([entry("last")])
                    self.assertFalse(state.exists())
                finally:
                    release.set()
                    writer.close()
            self.assertEqual(len(writer_threads), 1)
            self.assertNotIn(get_ident(), writer_threads)
            saved.result()
            self.assertEqual(json.loads(state.read_text()), {"checkpoint": 800})
            self.assertEqual(last.result()[0][0], "history_record")
            store = HistoryStore(directory)
            try:
                rows = [row["detail"] for row in reversed(store.load(limit=1000))]
                self.assertEqual(len(rows), 802)
                self.assertEqual((rows[0], rows[-1]), ("first", "last"))
                for number in range(8):
                    self.assertEqual([row for row in rows if row.startswith(f"{number}-")],
                                     [f"{number}-{i}" for i in range(100)])
            finally:
                store.close()

    def test_invalid_entry_does_not_rollback_neighbours_or_later_writes(self):
        with TemporaryDirectory() as directory:
            writer = AlertHistoryWriter(directory)
            try:
                batch = writer.submit([entry("before"), entry(object()), entry("after")]).result(timeout=5)
                self.assertEqual([kind for kind, _ in batch], ["history_record", "log_failed", "history_record"])
                self.assertEqual(writer.submit([entry("next")]).result(timeout=5)[0][0], "history_record")
            finally:
                writer.close()
