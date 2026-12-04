import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app_paths import prepare_data_directory


class DataMigrationTests(unittest.TestCase):
    def test_copies_wal_history_once_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder) / "old", Path(folder) / "new"
            old.mkdir()
            (old / "settings.json").write_text('{"source": "old"}', encoding="utf-8")
            with closing(sqlite3.connect(old / "history.sqlite3")) as source:
                source.execute("PRAGMA journal_mode=WAL")
                source.execute("CREATE TABLE records (id INTEGER)")
                source.execute("INSERT INTO records VALUES (3)")
                source.commit()
                prepare_data_directory(new, old)
                with closing(sqlite3.connect(new / "history.sqlite3")) as copied:
                    self.assertEqual(copied.execute("SELECT id FROM records").fetchall(), [(3,)])
            self.assertEqual((new / "settings.json").read_text(encoding="utf-8"), '{"source": "old"}')
            (new / "settings.json").write_text('{"source": "new"}', encoding="utf-8")
            prepare_data_directory(new, old)
            self.assertEqual((new / "settings.json").read_text(encoding="utf-8"), '{"source": "new"}')
            self.assertEqual((old / "settings.json").read_text(encoding="utf-8"), '{"source": "old"}')
