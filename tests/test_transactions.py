"""Transaction, isolation, and concurrency tests (Stage 3, requirement 3).

Two kinds of tests, kept in separate classes:

  * App...Tests    -> go through the real Flask routes (application behavior).
  * SQLite...Demo  -> use raw connections to demonstrate SQLite's own
                      behavior (isolation, snapshots, locking) that the
                      application relies on.

Every test uses its own temporary WAL-mode database built from schema.sql.
Concurrency is coordinated with explicit ordering on separate connections,
or with threading.Event / threading.Barrier; no test relies on sleep().
"""
import sqlite3
import threading
import time
import unittest
from unittest import mock

import database
from database import get_db_connection, transaction
from helpers import AppTestCase


def novel_form(**overrides):
    form = {
        "title": "Form Title",
        "author": "Form Author",
        "total_chapters": "200",
        "current_chapter": "50",
        "rating": "8.0",
        "genre_id": "4",
        "status_id": "3",
    }
    form.update(overrides)
    return form


class RecordingConnection:
    """Wraps the app's real connection to record the SQL a route runs.

    `before_execute(sql)` lets a test act at an exact point inside a
    request (deterministic concurrency, no sleeps).
    """

    def __init__(self, conn, log, before_execute=None):
        self._conn = conn
        self._log = log
        self._before_execute = before_execute

    def execute(self, sql, params=()):
        statement = " ".join(sql.split())
        if self._before_execute:
            self._before_execute(statement)
        self._log.append(statement)
        return self._conn.execute(sql, params)

    def close(self):
        self._log.append("CLOSE")
        self._conn.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


class RecordingMixin:
    def record_route(self, before_execute=None):
        """Patch app.get_db_connection so the next requests are recorded."""
        log = []

        def factory():
            return RecordingConnection(get_db_connection(), log, before_execute)

        patcher = mock.patch("app.get_db_connection", factory)
        patcher.start()
        self.addCleanup(patcher.stop)
        return log

    @staticmethod
    def summarize(log):
        """Reduce each statement to a short label, e.g. 'SELECT genres'."""
        labels = []
        for s in log:
            if s.startswith("SELECT 1 FROM novels"):
                labels.append("SELECT novel exists")
            elif s.startswith("SELECT * FROM genres"):
                labels.append("SELECT genres")
            elif s.startswith("SELECT * FROM reading_statuses"):
                labels.append("SELECT statuses")
            elif s.startswith("SELECT n.*"):
                labels.append("SELECT report")
            else:
                labels.append(" ".join(s.split()[:2]))
        return labels


# ---------------------------------------------------------------------------
# Application-level tests (real Flask routes)
# ---------------------------------------------------------------------------

class AppTransactionBoundaryTests(RecordingMixin, AppTestCase):
    """The exact BEGIN / COMMIT / ROLLBACK / CLOSE sequence of each route."""

    def test_add_commits_on_success(self):
        log = self.record_route()
        self.assertEqual(self.client.post("/add", data=novel_form()).status_code, 302)
        self.assertEqual(self.summarize(log),
                         ["BEGIN DEFERRED", "INSERT INTO", "COMMIT", "CLOSE"])

    def test_add_rolls_back_on_constraint_violation(self):
        log = self.record_route()
        r = self.client.post("/add", data=novel_form(current_chapter="999"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.summarize(log),
                         ["BEGIN DEFERRED", "INSERT INTO", "ROLLBACK", "CLOSE"])

    def test_edit_uses_begin_immediate_for_read_then_write(self):
        log = self.record_route()
        self.assertEqual(self.client.post("/edit/1", data=novel_form()).status_code, 302)
        self.assertEqual(self.summarize(log),
                         ["BEGIN IMMEDIATE", "SELECT novel exists", "UPDATE novels",
                          "COMMIT", "CLOSE"])

    def test_edit_missing_novel_has_no_update(self):
        log = self.record_route()
        self.assertEqual(self.client.post("/edit/9999", data=novel_form()).status_code, 404)
        self.assertEqual(self.summarize(log),
                         ["BEGIN IMMEDIATE", "SELECT novel exists", "COMMIT", "CLOSE"])

    def test_report_runs_all_selects_in_one_read_transaction(self):
        log = self.record_route()
        self.assertEqual(self.client.get("/report?genre_id=1").status_code, 200)
        self.assertEqual(self.summarize(log),
                         ["BEGIN DEFERRED", "SELECT report", "SELECT genres",
                          "SELECT statuses", "COMMIT", "CLOSE"])

    def test_every_route_closes_its_connection(self):
        log = self.record_route()
        requests = [
            ("get", "/", None), ("get", "/add", None), ("get", "/edit/1", None),
            ("get", "/report", None), ("post", "/add", novel_form()),
            ("post", "/add", novel_form(rating="11")),          # CHECK fails
            ("post", "/edit/1", novel_form(genre_id="999")),    # FOREIGN KEY fails
            ("post", "/delete/2", None),
        ]
        for method, url, data in requests:
            getattr(self.client, method)(url, data=data)
        opened = len(requests)
        self.assertEqual(log.count("CLOSE"), opened)


class AppFailedWriteTests(AppTestCase):
    """Regression tests for the Step 1 discovery: a failed write used to
    leave its transaction open, locking the database for everyone."""

    def assert_write_lock_free(self):
        other = self.connect(timeout=0)
        other.execute("BEGIN IMMEDIATE")  # raises "database is locked" if held
        other.execute("ROLLBACK")

    def test_failed_write_does_not_block_next_write(self):
        r = self.client.post("/add", data=novel_form(current_chapter="999"))
        self.assertEqual(r.status_code, 400)
        self.assert_write_lock_free()

        start = time.monotonic()
        r = self.client.post("/add", data=novel_form(title="After Failure"))
        self.assertEqual(r.status_code, 302)
        self.assertLess(time.monotonic() - start, 1.0)  # no lock wait
        self.assertEqual(len(self.query(
            "SELECT 1 FROM novels WHERE title = 'After Failure'")), 1)

    def test_invalid_edit_returns_400_and_keeps_original_record(self):
        original = tuple(self.query("SELECT * FROM novels WHERE novel_id = 1")[0])
        cases = {
            "current > total (CHECK)": {"current_chapter": "500"},
            "rating out of range (CHECK)": {"rating": "10.5"},
            "negative chapters (CHECK)": {"total_chapters": "-1", "current_chapter": "0"},
            "unknown genre (FOREIGN KEY)": {"genre_id": "999"},
            "unknown status (FOREIGN KEY)": {"status_id": "999"},
        }
        for label, override in cases.items():
            with self.subTest(case=label):
                r = self.client.post("/edit/1", data=novel_form(**override))
                self.assertEqual(r.status_code, 400)
                body = r.get_data(as_text=True)
                self.assertIn("Invalid data", body)
                self.assertNotIn("sqlite", body.lower())  # no internal details
                self.assertEqual(
                    tuple(self.query("SELECT * FROM novels WHERE novel_id = 1")[0]), original
                )
                self.assert_write_lock_free()


class AppConcurrencyTests(RecordingMixin, AppTestCase):
    def test_report_uses_one_snapshot_while_another_user_commits(self):
        """Another connection commits BETWEEN the report's SELECTs.

        The hook runs right before the genres SELECT, i.e. after the report
        query already ran inside the transaction. The page must not show
        the new genre (same snapshot); the next request must.
        """
        writer = self.connect()
        done = []

        def commit_in_between(statement):
            if statement.startswith("SELECT * FROM genres") and not done:
                done.append(True)
                writer.execute("INSERT INTO genres (name) VALUES ('Horror')")
                writer.execute(
                    "INSERT INTO novels (title, total_chapters, current_chapter, "
                    "rating, genre_id, status_id) VALUES ('Snapshot Novel', 10, 1, 1.0, "
                    "(SELECT genre_id FROM genres WHERE name = 'Horror'), 1)"
                )  # autocommit: both are committed immediately

        self.record_route(before_execute=commit_in_between)
        total_before = self.novel_count()

        first = self.client.get("/report").get_data(as_text=True)
        self.assertTrue(done, "the concurrent commit happened during the request")
        self.assertIn(f"Total Novels: {total_before}", first)
        self.assertNotIn("Horror", first)
        self.assertNotIn("Snapshot Novel", first)

        second = self.client.get("/report").get_data(as_text=True)
        self.assertIn(f"Total Novels: {total_before + 1}", second)
        self.assertIn("Horror", second)
        self.assertIn("Snapshot Novel", second)

    def test_reads_continue_while_writer_holds_lock_and_writes_get_503(self):
        database.BUSY_TIMEOUT_SECONDS = 0.2  # keep the test fast
        other = self.connect()
        other.execute("BEGIN IMMEDIATE")
        other.execute("UPDATE novels SET title = 'Uncommitted Title' WHERE novel_id = 1")

        # WAL: readers are not blocked, and they do not see uncommitted data.
        r = self.client.get("/report")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Solo Leveling", r.get_data(as_text=True))
        self.assertNotIn("Uncommitted Title", r.get_data(as_text=True))

        # Only one writer: the app waits for the busy timeout, then reports busy.
        for method, url in [("post", "/add"), ("post", "/edit/2"), ("post", "/delete/3")]:
            with self.subTest(route=url):
                r = getattr(self.client, method)(url, data=novel_form())
                self.assertEqual(r.status_code, 503)
                body = r.get_data(as_text=True)
                self.assertIn("busy", body)
                self.assertNotIn("sqlite", body.lower())

        other.execute("COMMIT")
        self.assertEqual(self.client.post("/add", data=novel_form()).status_code, 302)
        self.assertIn("Uncommitted Title", self.client.get("/").get_data(as_text=True))

    def test_waiting_edit_runs_after_other_writer_commits(self):
        """A second writer WAITS (busy timeout) and then proceeds: serialized."""
        other = self.connect()
        other.execute("BEGIN IMMEDIATE")
        other.execute("UPDATE novels SET rating = 1.0 WHERE novel_id = 1")

        reached_begin = threading.Event()

        def signal(statement):
            if statement == "BEGIN IMMEDIATE":
                reached_begin.set()

        self.record_route(before_execute=signal)
        result = {}

        def edit_request():
            client = self.client.application.test_client()
            result["status"] = client.post("/edit/1", data=novel_form(rating="8.0")).status_code

        thread = threading.Thread(target=edit_request)
        thread.start()
        self.assertTrue(reached_begin.wait(timeout=5))
        # The edit cannot acquire the write lock until this commit.
        other.execute("COMMIT")
        thread.join(timeout=10)

        self.assertEqual(result.get("status"), 302)
        # The edit ran second, so its value is the final one.
        self.assertEqual(self.query("SELECT rating FROM novels WHERE novel_id = 1")[0]["rating"], 8.0)

    def test_stale_form_last_write_wins_documented_limitation(self):
        """BEGIN IMMEDIATE serializes the two writes but does NOT detect that
        user B submitted a form loaded before user A's change. This is an
        application-level lost update; the test documents current behavior."""
        original = self.query("SELECT * FROM novels WHERE novel_id = 1")[0]
        loaded_form = novel_form(
            title=original["title"], author=original["author"],
            total_chapters=str(original["total_chapters"]),
            current_chapter=str(original["current_chapter"]),
            rating=str(original["rating"]), genre_id=str(original["genre_id"]),
            status_id=str(original["status_id"]),
        )
        # Both users load the edit page (same values). User A saves a new rating.
        self.client.post("/edit/1", data=dict(loaded_form, rating="6.0"))
        # User B, with the stale form, only meant to change the title.
        self.client.post("/edit/1", data=dict(loaded_form, title="B's Title"))

        row = self.query("SELECT title, rating FROM novels WHERE novel_id = 1")[0]
        self.assertEqual(row["title"], "B's Title")
        self.assertEqual(row["rating"], original["rating"])  # A's 6.0 was lost


class AppIntegrityTests(AppTestCase):
    def test_connection_settings(self):
        conn = get_db_connection()
        try:
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertIsNone(conn.isolation_level)
        finally:
            conn.close()

    def test_integrity_after_mixed_successful_and_failed_operations(self):
        self.client.post("/add", data=novel_form())
        self.client.post("/add", data=novel_form(genre_id="999"))
        self.client.post("/edit/1", data=novel_form(current_chapter="999"))
        self.client.post("/edit/2", data=novel_form(title="ok"))
        self.client.post("/delete/3")
        self.assertEqual(self.query("PRAGMA integrity_check")[0][0], "ok")
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])
        orphans = self.query("""
            SELECT COUNT(*) AS c FROM novels n
            LEFT JOIN genres g ON n.genre_id = g.genre_id
            LEFT JOIN reading_statuses s ON n.status_id = s.status_id
            WHERE g.genre_id IS NULL OR s.status_id IS NULL
        """)[0]["c"]
        self.assertEqual(orphans, 0)


# ---------------------------------------------------------------------------
# SQLite behavior demonstrations (separate raw connections)
# ---------------------------------------------------------------------------

class SQLiteTransactionDemo(AppTestCase):
    def test_committed_transaction_persists(self):
        conn = self.connect()
        with transaction(conn):
            conn.execute("UPDATE novels SET rating = 4.4 WHERE novel_id = 1")
        conn.close()
        fresh = self.connect()
        self.assertEqual(fresh.execute("SELECT rating FROM novels WHERE novel_id = 1").fetchone()[0], 4.4)

    def test_first_statement_undone_when_second_fails(self):
        """Uses the app's transaction() helper. Statement 1 succeeds, statement
        2 violates a CHECK constraint, so statement 1 must be rolled back too."""
        conn = self.connect()
        before = [tuple(r) for r in conn.execute("SELECT * FROM novels ORDER BY novel_id")]

        with self.assertRaises(sqlite3.IntegrityError):
            with transaction(conn):
                cur = conn.execute(
                    "INSERT INTO novels (title, total_chapters, current_chapter, genre_id, status_id) "
                    "VALUES ('Rolled Back Novel', 10, 0, 1, 1)"
                )
                inserted_id = cur.lastrowid
                # Visible INSIDE the transaction...
                self.assertEqual(len(conn.execute(
                    "SELECT 1 FROM novels WHERE novel_id = ?", (inserted_id,)).fetchall()), 1)
                conn.execute(  # ...then this fails: current_chapter > total_chapters
                    "UPDATE novels SET current_chapter = total_chapters + 1 WHERE novel_id = 1"
                )

        self.assertFalse(conn.in_transaction)
        after = [tuple(r) for r in conn.execute("SELECT * FROM novels ORDER BY novel_id")]
        self.assertEqual(after, before)  # the INSERT was undone
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM novels WHERE title = 'Rolled Back Novel'").fetchone()[0], 0)

    def test_transaction_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            with transaction(self.connect(), "EXCLUSIVE; DROP TABLE novels"):
                pass


class SQLiteIsolationDemo(AppTestCase):
    def rating(self, conn):
        return conn.execute("SELECT rating FROM novels WHERE novel_id = 1").fetchone()[0]

    def test_uncommitted_changes_are_invisible_to_other_connections(self):
        writer, reader = self.connect(), self.connect()
        original = self.rating(reader)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE novels SET rating = 0.5 WHERE novel_id = 1")
        self.assertEqual(self.rating(writer), 0.5)       # writer sees its own change
        self.assertEqual(self.rating(reader), original)  # reader does not
        writer.execute("COMMIT")
        self.assertEqual(self.rating(reader), 0.5)       # visible after commit

    def test_rolled_back_changes_are_never_visible(self):
        writer, reader = self.connect(), self.connect()
        original = self.rating(reader)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE novels SET rating = 0.5 WHERE novel_id = 1")
        writer.execute("ROLLBACK")
        self.assertEqual(self.rating(reader), original)

    def test_reader_keeps_snapshot_until_its_transaction_ends(self):
        reader, writer = self.connect(), self.connect()
        original = self.rating(reader)

        reader.execute("BEGIN")             # DEFERRED
        self.assertEqual(self.rating(reader), original)  # snapshot starts here

        writer.execute("UPDATE novels SET rating = 0.5 WHERE novel_id = 1")  # commits
        self.assertEqual(self.rating(writer), 0.5)

        self.assertEqual(self.rating(reader), original)  # still the old snapshot
        reader.execute("COMMIT")
        reader.execute("BEGIN")             # new read transaction
        self.assertEqual(self.rating(reader), 0.5)       # sees the committed change
        reader.execute("COMMIT")


class SQLiteWriterConcurrencyDemo(AppTestCase):
    def test_second_writer_times_out_while_first_holds_lock(self):
        first = self.connect()
        second = self.connect(timeout=0.2)
        first.execute("BEGIN IMMEDIATE")

        start = time.monotonic()
        with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
            second.execute("BEGIN IMMEDIATE")
        waited = time.monotonic() - start
        self.assertGreaterEqual(waited, 0.15)  # it waited for the busy timeout

        first.execute("COMMIT")
        second.execute("BEGIN IMMEDIATE")      # now succeeds
        second.execute("COMMIT")

    def test_concurrent_read_modify_write_with_begin_immediate_loses_nothing(self):
        """Two threads each add 1 to the same counter 50 times."""
        per_thread = 50
        start_line = threading.Barrier(2)
        errors = []
        conn = self.connect()
        conn.execute("UPDATE novels SET current_chapter = 0, total_chapters = 1000 WHERE novel_id = 1")

        def worker():
            c = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
            try:
                start_line.wait()
                for _ in range(per_thread):
                    with transaction(c, "IMMEDIATE"):
                        value = c.execute(
                            "SELECT current_chapter FROM novels WHERE novel_id = 1").fetchone()[0]
                        c.execute("UPDATE novels SET current_chapter = ? WHERE novel_id = 1",
                                  (value + 1,))
            except Exception as e:  # pragma: no cover - reported below
                errors.append(e)
            finally:
                c.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        self.assertEqual(errors, [])
        final = conn.execute("SELECT current_chapter FROM novels WHERE novel_id = 1").fetchone()[0]
        self.assertEqual(final, 2 * per_thread)

    def test_deferred_read_then_write_fails_if_another_writer_committed(self):
        """Why the edit route uses BEGIN IMMEDIATE instead of plain BEGIN.

        With DEFERRED, the transaction reads first (snapshot), another
        connection commits, and the later write cannot upgrade: SQLite
        returns SQLITE_BUSY at once, even with a busy timeout, because
        waiting cannot make the old snapshot current again.
        """
        a = self.connect(timeout=3)
        b = self.connect()
        a.execute("BEGIN DEFERRED")
        a.execute("SELECT * FROM novels WHERE novel_id = 1").fetchone()
        b.execute("UPDATE novels SET rating = 1.0 WHERE novel_id = 1")  # commits

        start = time.monotonic()
        with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
            a.execute("UPDATE novels SET title = 'x' WHERE novel_id = 1")
        self.assertLess(time.monotonic() - start, 1.0)  # failed without waiting 3 s
        a.execute("ROLLBACK")

        # With IMMEDIATE, the lock is taken first, so no one can commit
        # between the read and the write.
        a.execute("BEGIN IMMEDIATE")
        a.execute("SELECT * FROM novels WHERE novel_id = 1").fetchone()
        blocked = self.connect(timeout=0.1)
        with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
            blocked.execute("UPDATE novels SET rating = 2.0 WHERE novel_id = 1")
        a.execute("UPDATE novels SET title = 'x' WHERE novel_id = 1")  # succeeds
        a.execute("COMMIT")


if __name__ == "__main__":
    unittest.main()
