import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import CHINA
from history_store import HistoryStore

NOW = datetime(2026, 11, 18, 14, 0, 30, tzinfo=CHINA)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.clock = patch("history_store.china_now", return_value=NOW)
        self.clock.start()
        self.store = HistoryStore(self.directory)

    def tearDown(self):
        self.store.close()
        self.clock.stop()
        self.temporary.cleanup()

    def test_signal_and_runtime_records_survive_restart_with_metadata(self):
        self.store.append("运行", "", "", "开始盯盘")
        event = {"signal": "dealer", "price": 10.2, "formula": "test", "source": "public"}
        self.store.append("提醒", "sz000628", "庄", "真实信号内容", "备注", event=event)
        self.store.close()
        self.store = HistoryStore(self.directory)
        records = self.store.load()
        self.assertEqual([row["detail"] for row in records], ["真实信号内容", "开始盯盘"])
        self.assertEqual(records[0]["event"], event)
        self.assertEqual(records[0]["name"], "备注")
        self.assertEqual(records[0]["time"][:10], "2026-11-18")

    def test_rolling_72_hours_boundary_and_running_cleanup(self):
        for hours in (73, 72, 71, 24, 0):
            self.store.append("运行", "", "", str(hours), now=NOW - timedelta(hours=hours))
        self.store.prune(NOW)
        self.assertEqual([row["detail"] for row in self.store.load(now=NOW)], ["0", "24", "71", "72"])
        self.store.prune(NOW + timedelta(hours=2))
        self.assertEqual([row["detail"] for row in self.store.load(now=NOW + timedelta(hours=2))], ["0", "24"])

    def test_paging_preserves_more_than_1000_records_even_with_equal_timestamps(self):
        for index in range(1201):
            self.store.append("运行", "", "", str(index), commit=False)
        self.store.connection.commit()
        first = self.store.load()
        second = self.store.load(before=(first[-1]["stamp"], first[-1]["id"]))
        third = self.store.load(before=(second[-1]["stamp"], second[-1]["id"]))
        self.assertEqual([len(first), len(second), len(third)], [500, 500, 201])
        self.assertEqual(len({row["id"] for row in first + second + third}), 1201)
        self.assertEqual(third[-1]["detail"], "0")

    def test_import_old_alerts_once_ignores_bad_lines_and_expired_events(self):
        directory = self.directory / "alerts"
        directory.mkdir()
        event = {"code": "sz000628", "name": "旧备注", "signal": "moneybag", "detail": "旧提醒",
                 "time": (NOW - timedelta(days=1)).isoformat()}
        path = directory / "2026-11-17.jsonl"
        path.write_text(json.dumps(event, ensure_ascii=False) + '\n{bad\n[]\n', encoding="utf-8")
        expired = dict(event, time=(NOW - timedelta(days=4)).isoformat())
        (directory / "2026-11-14.jsonl").write_text(json.dumps(expired) + "\n", encoding="utf-8")
        self.assertEqual(self.store.import_alerts(), 1)
        self.assertEqual(self.store.import_alerts(), 0)
        self.store.close()
        self.store = HistoryStore(self.directory)
        self.assertEqual(self.store.import_alerts(), 0)
        records = self.store.load()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["event"], event)
        self.assertEqual("分时买入", records[0]["signal"])
        self.assertTrue(path.exists(), "旧版归档不应被改写或删除")

    def test_legacy_import_filters_within_day_not_just_filename(self):
        directory = self.directory / "alerts"
        directory.mkdir()
        events = [{"signal": "dealer", "detail": str(hours), "time": (NOW - timedelta(hours=hours)).isoformat()}
                  for hours in (73, 72, 71)]
        (directory / "2026-11-15.jsonl").write_text("\n".join(json.dumps(event) for event in events), encoding="utf-8")
        self.assertEqual(self.store.import_alerts(), 2)
        self.assertEqual([row["detail"] for row in self.store.load()], ["71", "72"])

    def test_restore_does_not_append_or_duplicate_loaded_records(self):
        self.store.append("提醒", "sh600000", "吸筹", "一次")
        before = self.store.connection.total_changes
        for _ in range(3):
            self.assertEqual(len(self.store.load()), 1)
        self.assertEqual(self.store.connection.total_changes, before)

    def test_signal_filter_applies_before_paging_and_matches_exact_type(self):
        for index in range(600):
            self.store.append("运行", "", "", str(index), commit=False)
        event = self.store.append("提醒", "sh600000", "庄", "较早的庄信号", now=NOW - timedelta(hours=1))
        self.store.append("运行错误", "", "", "错误应独立于运行类型")
        records = self.store.load(limit=1, signal_types=["庄"])
        self.assertEqual([row["id"] for row in records], [event["id"]])
        self.assertEqual(self.store.load(signal_types=[]), [])
        self.assertEqual(len(self.store.load(signal_types=["运行错误"])), 1)
        first = self.store.load(limit=300, signal_types=["运行"])
        second = self.store.load(limit=300, signal_types=["运行"], before=(first[-1]["stamp"], first[-1]["id"]))
        self.assertEqual(len({row["id"] for row in first + second}), 600)
        self.assertEqual(set(self.store.signal_types()), {"运行", "分时低吸", "运行错误"})

    def test_stock_query_searches_older_records_and_combines_with_signal_type(self):
        older = self.store.append("提醒", "sh688172", "庄", "目标旧记录", "芯片观察", now=NOW - timedelta(hours=2))
        self.store.append("提醒", "sh688172", "分时买入", "其它信号", "芯片观察", now=NOW - timedelta(hours=1))
        for index in range(650):
            self.store.append("提醒", "sz000628", "庄", str(index), "其它股票", commit=False)
        self.store.connection.commit()
        for query, codes in (("688172", None), ("SH688172", None), ("观察", None), ("ydw", {"sh688172"})):
            with self.subTest(query=query):
                rows = self.store.load(limit=1, signal_types=["庄"], stock_query=query, stock_codes=codes)
                self.assertEqual([row["id"] for row in rows], [older["id"]])
        self.assertEqual(self.store.load(stock_query="not_found"), [])
        self.assertEqual(self.store.load(stock_query="688172", signal_types=[]), [])

    def test_stock_filtered_pagination_has_no_missing_or_duplicate_records(self):
        for index in range(620):
            self.store.append("提醒", "sh688172", "庄", str(index), "燕东微", commit=False)
        for index in range(600):
            self.store.append("提醒", "sz000628", "庄", str(index), "高新发展", commit=False)
        self.store.connection.commit()
        first = self.store.load(stock_query="688172")
        second = self.store.load(stock_query="688172", before=(first[-1]["stamp"], first[-1]["id"]))
        self.assertEqual([len(first), len(second)], [500, 120])
        self.assertEqual(len({row["id"] for row in first + second}), 620)
        self.assertTrue(all(row["code"] == "sh688172" for row in first + second))

    def test_stock_filter_treats_search_as_literal_and_live_matching_agrees_with_sql(self):
        self.store.append("提醒", "sh688172", "庄", "目标", "观察_100%")
        self.store.append("提醒", "sz000628", "庄", "其它", "普通备注")
        self.store.append("运行", "", "", "全局日志")
        all_records = self.store.load()
        for query, codes in (("", set()), ("%", set()), ("_", set()), ("' OR 1=1 --", set()),
                             ("ydw", {"sh688172"}), ("SH688", set()), ("观察", set())):
            with self.subTest(query=query):
                expected = [row["id"] for row in all_records if self.store.matches_stock(row, query, codes)]
                actual = self.store.load(stock_query=query, stock_codes=codes)
                self.assertEqual([row["id"] for row in actual], expected)

    def test_renamed_signal_filters_old_records_without_rewriting_payload_or_event(self):
        event = {"signal": "moneybag", "price": 10.2}
        for label in ("钱袋子（银河分时）", "钱袋子(银河分时)"):
            payload = {"signal": label, "detail": "旧名称信号", "event": event}
            self.store.connection.execute("INSERT INTO records(stamp,payload,signal_type) VALUES(?,?,?)",
                (NOW.timestamp(), json.dumps(payload, ensure_ascii=False), label))
        self.store.connection.commit()
        self.store.append("提醒", "sz000628", "分时买入", "新信号", event=event)
        records = self.store.load(signal_types=["分时买入"])
        self.assertEqual(len(records), 3)
        self.assertTrue(all(record["signal"] == "分时买入" and record["event"] == event for record in records))
        self.assertEqual(self.store.signal_types(), ["分时买入"])
        self.assertEqual(len(self.store.load(signal_types=["钱袋子（银河分时）"])), 3)
        original = json.loads(self.store.connection.execute("SELECT payload FROM records ORDER BY id LIMIT 1").fetchone()[0])
        self.assertEqual(original["signal"], "钱袋子（银河分时）")

    def test_intraday_dip_rename_preserves_old_records_and_internal_event_key(self):
        event = {"signal": "dealer", "price": 10.2}
        payload = {"signal": "庄", "detail": "旧信号记录", "event": event}
        original = json.dumps(payload, ensure_ascii=False)
        self.store.connection.execute("INSERT INTO records(stamp,payload,signal_type) VALUES(?,?,?)",
                                      (NOW.timestamp(), original, "庄"))
        self.store.connection.commit()
        self.store.append("提醒", "sh688172", "分时低吸", "新名称信号", event=event)
        records = self.store.load(signal_types=["分时低吸"])
        self.assertEqual(len(records), 2)
        self.assertTrue(all(row["signal"] == "分时低吸" and row["event"] == event for row in records))
        self.assertEqual(len(self.store.load(signal_types=["庄"])), 2)
        self.assertEqual(self.store.signal_types(), ["分时低吸"])
        self.assertEqual(self.store.connection.execute("SELECT payload FROM records ORDER BY id LIMIT 1").fetchone()[0], original)

    def test_board_suffix_preserves_all_old_labels_filtering_and_payloads(self):
        from engine import BOARD_SIGNALS, BOARD_SIGNAL_LABEL_ALIASES
        originals = {}
        for old, label in BOARD_SIGNAL_LABEL_ALIASES.items():
            key = next(key for key, value in BOARD_SIGNALS.items() if value == label)
            event = {"signal": key, "price": 10.2}
            payload = json.dumps({"signal": old, "detail": "旧抓板信号", "event": event}, ensure_ascii=False)
            cursor = self.store.connection.execute("INSERT INTO records(stamp,payload,signal_type) VALUES(?,?,?)",
                                                  (NOW.timestamp(), payload, old))
            originals[cursor.lastrowid] = payload
            self.store.append("提醒", "sz000628", label, "新抓板信号", event=event)
            for query in (old, label):
                rows = self.store.load(signal_types=[query])
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(row["signal"] == label and row["event"] == event for row in rows))
            self.assertTrue(label.endswith("(抓板)"))
            self.assertEqual(label.count("抓板)"), 1)
        self.assertEqual(set(self.store.signal_types()), set(BOARD_SIGNALS.values()))
        for identity, payload in originals.items():
            self.assertEqual(self.store.connection.execute("SELECT payload FROM records WHERE id=?", (identity,)).fetchone()[0], payload)

    def test_board_breakout_shorter_name_preserves_previous_names_and_event(self):
        from engine import BOARD_SIGNALS, SIGNALS
        self.assertNotIn("board_breakout", SIGNALS)
        self.assertEqual(BOARD_SIGNALS["board_breakout"], "突破(抓板)")
        labels = ("突破（分时）", "突破（分时）(抓板)", "突破(分时)(抓板)")
        event = {"signal": "board_breakout", "price": 10.2}
        for label in labels:
            payload = json.dumps({"signal": label, "event": event}, ensure_ascii=False)
            self.store.connection.execute("INSERT INTO records(stamp,payload,signal_type) VALUES(?,?,?)",
                                          (NOW.timestamp(), payload, label))
        self.store.connection.commit()
        self.store.append("提醒", "sz000628", "突破(抓板)", "新名称", event=event)
        for label in (*labels, "突破(抓板)"):
            rows = self.store.load(signal_types=[label])
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(row["signal"] == "突破(抓板)" and row["event"] == event for row in rows))

    def test_strong_breakout_rename_preserves_history_and_filtering(self):
        event = {"signal": "daily_main_entry", "price": 11.5}
        for label in ("主力进场（日线）", "主力进场(日线)"):
            payload = {"signal": label, "detail": "旧记录", "event": event}
            self.store.connection.execute("INSERT INTO records(stamp,payload,signal_type) VALUES(?,?,?)",
                (NOW.timestamp(), json.dumps(payload, ensure_ascii=False), label))
        self.store.connection.commit()
        self.store.append("提醒", "sz000628", "强势突破（日线）", "新信号", event=event)
        records = self.store.load(signal_types=["强势突破（日线）"])
        self.assertEqual(len(records), 3)
        self.assertTrue(all(row["signal"] == "强势突破（日线）" and row["event"] == event for row in records))
        self.assertEqual(self.store.signal_types(), ["强势突破（日线）"])
        self.assertEqual(len(self.store.load(signal_types=["主力进场（日线）"])), 3)

    def test_old_database_migrates_filter_types_without_losing_payload(self):
        self.store.close()
        path = self.directory / "history.sqlite3"
        path.unlink()
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE records(id INTEGER PRIMARY KEY AUTOINCREMENT, stamp REAL NOT NULL, payload TEXT NOT NULL, legacy_key TEXT UNIQUE)")
        payload = {"time": NOW.isoformat(), "category": "提醒", "code": "sh600000", "name": "旧备注",
                   "signal": "吸筹", "detail": "原始历史记录", "event": {"price": 10.2}}
        connection.executemany("INSERT INTO records(stamp,payload,legacy_key) VALUES(?,?,?)",
                           [(NOW.timestamp(), json.dumps(payload), f"legacy-key-{index}") for index in range(1201)])
        connection.commit()
        connection.close()
        self.store = HistoryStore(self.directory)
        records = self.store.load(limit=1500, signal_types=["吸筹"])
        self.assertEqual(len(records), 1201)
        for key, value in payload.items():
            self.assertEqual(records[0][key], value)
        self.assertEqual({record["id"] for record in records}, set(range(1, 1202)))


if __name__ == "__main__":
    unittest.main()
