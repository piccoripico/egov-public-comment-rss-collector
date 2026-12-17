import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from pcm.database import connect
from pcm.cli import backup


class Schema(unittest.TestCase):
    def test_initial_schema_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite3"
            copy = Path(tmp) / "copy.sqlite3"
            with closing(connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
                backup(db, copy)
            for file in (path, copy):
                with closing(connect(file, readonly=True)) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)

    def test_development_schema_is_rejected_without_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE sample (id INTEGER)")
                db.execute("PRAGMA user_version=10")
            before = path.read_bytes()
            for readonly in (True, False):
                with self.subTest(readonly=readonly):
                    with self.assertRaisesRegex(ValueError, "Unsupported DB schema"):
                        with closing(connect(path, readonly=readonly)):
                            pass
                    self.assertEqual(path.read_bytes(), before)
