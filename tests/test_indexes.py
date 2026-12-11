"""Index tests (Stage 3, requirement 2).

Plans are checked on temporary databases only. Index usage is checked
with EXPLAIN QUERY PLAN on the exact SQL that /report runs.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from helpers import PROJECT_ROOT, AppTestCase

from app import build_report_query
from explain_report_queries import COMBINATIONS, query_plan
from init_db import init_db
from migrate_stage3 import INDEX_STATEMENTS, migrate, snapshot_rows

COMPOSITE = "idx_novels_genre_status_rating"
STATUS = "idx_novels_status"
RATING = "idx_novels_rating"

# Expected index for each /report filter combination (observed with
# EXPLAIN QUERY PLAN on SQLite 3.51.1 without ANALYZE statistics).
EXPECTED_INDEX = {
    "No filters": None,
    "Genre only": COMPOSITE,
    "Status only": STATUS,
    "Rating range only": RATING,
    "Genre + status": COMPOSITE,
    "Genre + rating": COMPOSITE,
    "Status + rating": STATUS,
    "Genre + status + rating": COMPOSITE,
}


def plan_text(db_path, label):
    filters = dict(COMBINATIONS)[label]
    sql, params = build_report_query(**filters)
    conn = sqlite3.connect(db_path)
    try:
        return "\n".join(query_plan(conn, sql, params))
    finally:
        conn.close()


class IndexDefinitionTests(AppTestCase):
    def index_columns(self, name):
        return [r["name"] for r in self.query(f"PRAGMA index_info({name})")]

    def test_schema_creates_expected_indexes_and_column_order(self):
        self.assertEqual(self.index_columns(COMPOSITE), ["genre_id", "status_id", "rating"])
        self.assertEqual(self.index_columns(STATUS), ["status_id"])
        self.assertEqual(self.index_columns(RATING), ["rating"])

    def test_schema_and_migration_define_identical_indexes(self):
        schema_sql = {
            r["name"]: " ".join(r["sql"].split())
            for r in self.query(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            )
        }
        for name, statement in INDEX_STATEMENTS.items():
            normalized = " ".join(statement.replace("IF NOT EXISTS ", "").split())
            self.assertEqual(schema_sql[name], normalized)


class QueryPlanTests(AppTestCase):
    def test_each_filter_combination_uses_expected_index(self):
        for label, expected in EXPECTED_INDEX.items():
            with self.subTest(combination=label):
                plan = plan_text(self.db_path, label)
                if expected is None:
                    self.assertIn("SCAN n", plan)
                else:
                    self.assertIn(f"SEARCH n USING INDEX {expected}", plan)
                    self.assertNotIn("SCAN n", plan)

    def test_full_composite_search_for_all_three_filters(self):
        plan = plan_text(self.db_path, "Genre + status + rating")
        self.assertIn(
            f"{COMPOSITE} (genre_id=? AND status_id=? AND rating>? AND rating<?)", plan
        )

    def test_order_by_title_still_needs_a_sort(self):
        # No index covers ORDER BY n.title, so SQLite sorts the result.
        for label in EXPECTED_INDEX:
            with self.subTest(combination=label):
                self.assertIn("USE TEMP B-TREE FOR ORDER BY", plan_text(self.db_path, label))

    def test_each_index_is_needed_for_some_combination(self):
        """Dropping any one index makes at least one combination scan."""
        for dropped, combination in [
            (COMPOSITE, "Genre only"),
            (STATUS, "Status only"),
            (RATING, "Rating range only"),
        ]:
            with self.subTest(dropped=dropped):
                conn = sqlite3.connect(self.db_path)
                conn.execute(f"DROP INDEX {dropped}")  # test database only
                conn.commit()
                conn.close()
                self.assertIn("SCAN n", plan_text(self.db_path, combination))
                conn = sqlite3.connect(self.db_path)
                conn.execute(INDEX_STATEMENTS[dropped])
                conn.commit()
                conn.close()

    def test_indexes_do_not_change_report_results(self):
        with_idx = {}
        for label, filters in COMBINATIONS:
            sql, params = build_report_query(**filters)
            with_idx[label] = [tuple(r) for r in self.query(sql, params)]

        conn = sqlite3.connect(self.db_path)
        for name in INDEX_STATEMENTS:
            conn.execute(f"DROP INDEX {name}")  # test database only
        conn.commit()
        conn.close()

        for label, filters in COMBINATIONS:
            with self.subTest(combination=label):
                sql, params = build_report_query(**filters)
                self.assertEqual([tuple(r) for r in self.query(sql, params)], with_idx[label])
        # Sanity: the filtered combinations really filter something.
        self.assertLess(len(with_idx["Genre + status + rating"]), len(with_idx["No filters"]))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db_path = self.tmp / "stage2.db"
        # Simulate a Stage 2 database: same schema and data, no indexes.
        init_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        for name in INDEX_STATEMENTS:
            conn.execute(f"DROP INDEX {name}")
        conn.execute("UPDATE novels SET rating = 7.3 WHERE novel_id = 2")  # non-default data
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")  # Stage 2 used the default mode
        conn.close()

    def tearDown(self):
        self._tmp.cleanup()

    def rows(self, path):
        conn = sqlite3.connect(path)
        try:
            return snapshot_rows(conn)
        finally:
            conn.close()

    def test_migration_adds_indexes_and_preserves_every_row(self):
        before = self.rows(self.db_path)
        result = migrate(self.db_path, backup_dir=self.tmp / "backups")

        self.assertEqual(result["created"], sorted(INDEX_STATEMENTS))
        self.assertEqual(self.rows(self.db_path), before)
        self.assertEqual(result["integrity_check"], "ok")
        self.assertEqual(result["journal_mode"], "wal")
        conn = sqlite3.connect(self.db_path)  # persistent: a NEW connection sees WAL
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        conn.close()
        # The backup is a full, readable copy of the pre-migration data.
        self.assertTrue(result["backup"].exists())
        self.assertEqual(self.rows(result["backup"]), before)

    def test_migration_is_idempotent(self):
        migrate(self.db_path, backup_dir=self.tmp / "backups")
        after_first = self.rows(self.db_path)
        second = migrate(self.db_path, backup_dir=self.tmp / "backups")
        self.assertEqual(second["created"], [])
        self.assertEqual(second["journal_mode"], "wal")
        self.assertEqual(second["already_present"], sorted(INDEX_STATEMENTS))
        self.assertEqual(self.rows(self.db_path), after_first)

    def test_migration_refuses_missing_database(self):
        with self.assertRaises(FileNotFoundError):
            migrate(self.tmp / "missing.db", backup_dir=self.tmp / "backups")
        self.assertFalse((self.tmp / "missing.db").exists())


class InitDbTests(unittest.TestCase):
    def test_creates_fresh_database_and_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fresh.db"
            init_db(path)
            conn = sqlite3.connect(path)
            count = conn.execute("SELECT COUNT(*) FROM novels").fetchone()[0]
            conn.close()
            self.assertEqual(count, 15)
            conn = sqlite3.connect(path)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            conn.close()
            with self.assertRaises(FileExistsError):
                init_db(path)


if __name__ == "__main__":
    unittest.main()
