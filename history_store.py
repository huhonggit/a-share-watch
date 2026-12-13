"""信号与运行记录统一落盘，滚动保留 72 小时，支持分批读取与旧提醒导入。"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from concurrent.futures import Future
from queue import Empty, SimpleQueue
from threading import Lock, Thread
from datetime import datetime, timedelta
from pathlib import Path

from engine import BOARD_SIGNALS, CHINA, SIGNALS, SIGNAL_LABEL_ALIASES, atomic_json, canonical_signal_label, china_now


class HistoryStore:
    def __init__(self, directory, *, memory=False):
        self.directory = Path(directory)
        self.memory = memory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(":memory:" if memory else self.directory / "history.sqlite3", timeout=3)
        try:
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    stamp REAL NOT NULL,
                    payload TEXT NOT NULL,
                    signal_type TEXT NOT NULL DEFAULT '',
                    legacy_key TEXT UNIQUE
                );
                CREATE INDEX IF NOT EXISTS records_time ON records(stamp DESC, id DESC);
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            self.prune()
            if "signal_type" not in {column[1] for column in self.connection.execute("PRAGMA table_info(records)")}:
                # 旧记录只有 JSON 内容；在一个事务中补齐筛选字段，不改写原始内容。
                self.connection.execute("BEGIN")
                self.connection.execute("ALTER TABLE records ADD COLUMN signal_type TEXT NOT NULL DEFAULT ''")
                rows = self.connection.execute("SELECT id, payload FROM records")
                while batch := rows.fetchmany(1000):
                    self.connection.executemany("UPDATE records SET signal_type=? WHERE id=?",
                        [(str(json.loads(payload)["signal"]), identity) for identity, payload in batch])
                self.connection.commit()
            self.connection.execute("CREATE INDEX IF NOT EXISTS records_signal_time ON records(signal_type, stamp DESC, id DESC)")
            self.connection.commit()
        except Exception:
            self.connection.close()
            raise

    @staticmethod
    def cutoff(now=None):
        return ((now or china_now()) - timedelta(days=3)).timestamp()

    def prune(self, now=None):
        cutoff = self.cutoff(now)
        self.connection.execute("DELETE FROM records WHERE stamp < ?", (cutoff,))
        self.connection.commit()
        return cutoff

    def append(self, category, code, signal, detail, name="", *, event=None, now=None,
               legacy_key=None, commit=True):
        now = (now or china_now()).astimezone(CHINA)
        record = {"time": now.isoformat(timespec="microseconds"), "category": category,
                  "code": code, "name": name, "signal": canonical_signal_label(signal or category), "detail": detail}
        if event is not None:
            record["event"] = event
        cursor = self.connection.execute(
            "INSERT OR IGNORE INTO records(stamp, payload, signal_type, legacy_key) VALUES (?, ?, ?, ?)",
            (now.timestamp(), json.dumps(record, ensure_ascii=False), record["signal"], legacy_key))
        if commit:
            self.connection.commit()
        if not cursor.rowcount:
            return None
        record.update(id=cursor.lastrowid, stamp=now.timestamp())
        return record

    @staticmethod
    def matches_stock(record, query="", codes=None):
        query = query.strip().lower()
        return (not query or query in str(record.get("code") or "").lower()
                or query in str(record.get("name") or "").lower()
                or record.get("code") in (codes or ()))

    def load(self, limit=500, before=None, now=None, signal_types=None, *, stock_query="", stock_codes=None):
        now = now or china_now()
        parameters = [self.cutoff(now), now.timestamp() + 60]
        where = "stamp >= ? AND stamp <= ?"
        if signal_types is not None:
            if not signal_types:
                return []
            signal_types = set(map(canonical_signal_label, signal_types))
            signal_types.update(alias for alias, current in SIGNAL_LABEL_ALIASES.items() if current in signal_types)
            where += " AND signal_type IN (" + ",".join("?" for _ in signal_types) + ")"
            parameters.extend(signal_types)
        query = stock_query.strip().lower()
        if query:
            # 在 LIMIT 前筛选全部三天记录，避免只检索已加载的 500 行。
            where += (" AND (instr(lower(COALESCE(json_extract(payload, '$.code'), '')), ?) > 0"
                      " OR instr(lower(COALESCE(json_extract(payload, '$.name'), '')), ?) > 0"
                      " OR json_extract(payload, '$.code') IN (SELECT value FROM json_each(?)))")
            parameters.extend((query, query, json.dumps(sorted(set(stock_codes or ())))))
        if before is not None:
            where += " AND (stamp, id) < (?, ?)"
            parameters.extend(before)
        parameters.append(limit)
        rows = self.connection.execute(
            f"SELECT id, stamp, payload FROM records WHERE {where} ORDER BY stamp DESC, id DESC LIMIT ?",
            parameters)
        records = []
        for identity, stamp, payload in rows:
            record = json.loads(payload)
            record["signal"] = canonical_signal_label(record["signal"])
            record.update(id=identity, stamp=stamp)
            records.append(record)
        return records

    def signal_types(self, now=None):
        now = now or china_now()
        return sorted({canonical_signal_label(row[0]) for row in self.connection.execute(
            "SELECT DISTINCT signal_type FROM records WHERE stamp >= ? AND stamp <= ? ORDER BY signal_type",
            (self.cutoff(now), now.timestamp() + 60))})

    def import_alerts(self, now=None):
        """只执行一次；旧 JSONL 原样保留，坏行跳过，不让一条损坏记录阻断恢复。"""
        if self.connection.execute("SELECT 1 FROM metadata WHERE key='legacy_alerts_imported'").fetchone():
            return 0
        now = now or china_now()
        cutoff = self.cutoff(now)
        imported, failed = 0, False
        for path in sorted((self.directory / "alerts").glob("*.jsonl")):
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", path.stem):
                continue
            try:
                day = datetime.strptime(path.stem, "%Y-%m-%d").date()
            except ValueError:
                continue
            if not datetime.fromtimestamp(cutoff, CHINA).date() <= day <= now.date():
                continue
            try:
                with path.open(encoding="utf-8-sig", errors="replace") as source:
                    for index, line in enumerate(source):
                        try:
                            event = json.loads(line)
                            if not isinstance(event, dict):
                                continue
                            timestamp = event.get("time", path.stem + "T00:00:00+08:00")
                            stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                            if stamp.tzinfo is None:
                                stamp = stamp.replace(tzinfo=CHINA)
                            if not cutoff <= stamp.timestamp() <= now.timestamp():
                                continue
                            signal = str(event.get("signal", "提醒"))
                            key = f"{path.name}:{index}:{hashlib.sha256(line.encode('utf-8')).hexdigest()}"
                            record = self.append("提醒", str(event.get("code", "")), SIGNALS.get(signal, BOARD_SIGNALS.get(signal, signal)),
                                str(event.get("detail", "")), str(event.get("name", "")), event=event,
                                now=stamp, legacy_key=key, commit=False)
                            imported += record is not None
                        except (ValueError, TypeError, AttributeError):
                            continue
            except OSError:
                failed = True
        if not failed:
            self.connection.execute("INSERT INTO metadata(key,value) VALUES('legacy_alerts_imported','1')")
        self.connection.commit()
        return imported

    def close(self):
        self.connection.close()


class AlertHistoryWriter:
    """One FIFO for log batches, retention and state saves. Only the consumer opens SQLite."""
    def __init__(self, directory):
        self.directory = directory
        self.queue = SimpleQueue()
        self.lock = Lock()
        self.closed = False
        self.store = None
        self.thread = Thread(target=self._run, name="alert-history", daemon=True)
        self.thread.start()

    def _enqueue(self, operation, data):
        future = Future()
        with self.lock:
            if self.closed:
                raise RuntimeError("日志写入队列已关闭")
            future.set_running_or_notify_cancel()
            self.queue.put((operation, data, future))
        return future

    def submit(self, entries):
        return self._enqueue("records", (entries, china_now()))

    def save_state(self, path, state):
        return self._enqueue("state", (path, state))

    def prune(self):
        return self._enqueue("prune", None)

    def append_error(self, text):
        return self._enqueue("trace", text)

    def _database(self):
        if self.store is None:
            self.store = HistoryStore(self.directory)
        return self.store

    def _write_records(self, jobs):
        try:
            store = self._database()
            results = []
            with store.connection:
                for _, (entries, stamp), _ in jobs:
                    records = []
                    for entry in entries:
                        try:
                            record = store.append(**entry, now=stamp, commit=False)
                            records.append(("history_record", record))
                        except (ValueError, TypeError, OverflowError, RecursionError,
                                sqlite3.DataError, sqlite3.IntegrityError) as error:
                            records.append(("log_failed", (entry, str(error))))
                    results.append(records)
        except Exception as error:
            for _, _, future in jobs:
                future.set_exception(error)
        else:
            for (_, _, future), records in zip(jobs, results):
                future.set_result(records)

    def _run(self):
        job = self.queue.get()
        try:
            while job is not None:
                operation, data, future = job
                if operation == "records":
                    jobs = [job]
                    # Group adjacent producers into one transaction; state and prune are FIFO barriers.
                    while len(jobs) < 64:
                        try:
                            job = self.queue.get_nowait()
                        except Empty:
                            break
                        if job is None or job[0] != "records":
                            break
                        jobs.append(job)
                    self._write_records(jobs)
                    if job is None or job[0] != "records":
                        continue
                else:
                    try:
                        result = None
                        if operation == "state":
                            atomic_json(*data)
                        elif operation == "trace":
                            with (self.directory / "errors.log").open("a", encoding="utf-8") as output:
                                output.write(data)
                        else:
                            result = self._database().prune()
                    except Exception as error:
                        future.set_exception(error)
                    else:
                        future.set_result(result)
                job = self.queue.get()
        finally:
            if self.store is not None:
                self.store.close()

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.queue.put(None)
        self.thread.join()
