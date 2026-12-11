"""Tests for scripts/backup_db.py (daily backup of the deployed database)."""
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from helpers import PROJECT_ROOT

spec = importlib.util.spec_from_file_location(
    "backup_db", PROJECT_ROOT / "scripts" / "backup_db.py")
backup_db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup_db)


def rows(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT * FROM novels ORDER BY novel_id").fetchall()


class BackupScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "live.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((PROJECT_ROOT / "schema.sql").read_text())

    def test_backup_includes_uncheckpointed_wal_changes(self):
        """A write that is still only in the WAL file is in the backup."""
        writer = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA wal_autocheckpoint = 0")  # keep it in the WAL
        writer.execute("UPDATE novels SET title = 'Only In WAL' WHERE novel_id = 1")
        self.assertGreater((self.dir / "live.db-wal").stat().st_size, 0)

        target, novels, removed = backup_db.backup(self.db, self.dir / "b", keep=3)
        self.assertEqual(novels, 15)
        self.assertEqual(rows(target), rows(self.db))
        self.assertEqual(rows(target)[0][1], "Only In WAL")

    def test_keeps_only_newest_backups(self):
        backups = self.dir / "b"
        backups.mkdir()
        for day in range(1, 6):  # five older backups
            (backups / f"{backup_db.PREFIX}2026120{day}T000000Z.db").write_bytes(b"")
        target, _, removed = backup_db.backup(self.db, backups, keep=3)
        kept = sorted(p.name for p in backups.glob(f"{backup_db.PREFIX}*.db"))
        self.assertEqual(removed, 3)
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[-1], target.name)  # the new one is kept
        self.assertEqual(list(backups.glob("*.partial")), [])


if __name__ == "__main__":
    unittest.main()
