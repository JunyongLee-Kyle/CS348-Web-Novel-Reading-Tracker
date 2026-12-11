"""Shared test setup.

Every test gets its OWN temporary database built from schema.sql, so the
production database (novels.db) is never opened or modified by tests.
"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import database  # noqa: E402
from app import app  # noqa: E402

PRODUCTION_DB = PROJECT_ROOT / "novels.db"


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test.db"

        conn = sqlite3.connect(self.db_path)
        conn.executescript((PROJECT_ROOT / "schema.sql").read_text())
        conn.close()

        # Point the app at the test database for the duration of this test.
        self._original_db = database.DATABASE
        database.DATABASE = self.db_path
        assert database.DATABASE != PRODUCTION_DB

        app.config["TESTING"] = True  # let unexpected exceptions fail the test
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE = self._original_db
        self._tmpdir.cleanup()

    def query(self, sql, params=()):
        """Run a read-only check against the test database."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def table_names(self):
        rows = self.query("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {r["name"] for r in rows}

    def novel_count(self):
        return self.query("SELECT COUNT(*) AS c FROM novels")[0]["c"]
