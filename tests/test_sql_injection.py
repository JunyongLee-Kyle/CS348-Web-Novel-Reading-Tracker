"""SQL injection tests (Stage 3, requirement 1).

All tests run against a temporary database built from schema.sql.
Run from the project root:  python -m unittest discover -s tests -v
"""
import ast
import re
import sqlite3
import unittest

from helpers import PROJECT_ROOT, AppTestCase

EXPECTED_TABLES = {"genres", "reading_statuses", "novels"}

INJECTION_STRINGS = [
    "'); DROP TABLE novels; --",
    "' OR '1'='1",
    "x'; DELETE FROM novels WHERE '1'='1",
    "Robert'); UPDATE novels SET rating = 0; --",
]


def novel_form(**overrides):
    form = {
        "title": "Test Novel",
        "author": "Test Author",
        "total_chapters": "100",
        "current_chapter": "10",
        "rating": "8.0",
        "genre_id": "1",
        "status_id": "2",
    }
    form.update(overrides)
    return form


def report_count(response):
    match = re.search(r"Total Novels: (\d+)", response.get_data(as_text=True))
    return int(match.group(1))


class TextFieldInjectionTests(AppTestCase):
    """Malicious text in title/author must be stored as plain data."""

    def test_add_stores_injection_strings_literally(self):
        for payload in INJECTION_STRINGS:
            with self.subTest(payload=payload):
                before = self.novel_count()
                r = self.client.post("/add", data=novel_form(title=payload, author=payload))
                self.assertEqual(r.status_code, 302)

                self.assertEqual(self.table_names() & EXPECTED_TABLES, EXPECTED_TABLES)
                self.assertEqual(self.novel_count(), before + 1)
                row = self.query(
                    "SELECT title, author FROM novels ORDER BY novel_id DESC LIMIT 1"
                )[0]
                self.assertEqual(row["title"], payload)
                self.assertEqual(row["author"], payload)

        # No other novel had its rating changed by the UPDATE payload.
        self.assertEqual(
            self.query("SELECT COUNT(*) AS c FROM novels WHERE rating = 0")[0]["c"], 0
        )

    def test_edit_with_injection_changes_only_target_row(self):
        others_before = self.query(
            "SELECT * FROM novels WHERE novel_id != 1 ORDER BY novel_id"
        )
        payload = "x' WHERE 1=1; --"
        r = self.client.post("/edit/1", data=novel_form(title=payload))
        self.assertEqual(r.status_code, 302)

        self.assertEqual(self.query("SELECT title FROM novels WHERE novel_id = 1")[0]["title"], payload)
        others_after = self.query(
            "SELECT * FROM novels WHERE novel_id != 1 ORDER BY novel_id"
        )
        self.assertEqual([tuple(r) for r in others_before], [tuple(r) for r in others_after])

    def test_apostrophes_in_real_titles_work(self):
        r = self.client.post("/add", data=novel_form(title="The Novel's Extra"))
        self.assertEqual(r.status_code, 302)
        rows = self.query("SELECT title FROM novels WHERE title = ?", ("The Novel's Extra",))
        self.assertEqual(len(rows), 1)


class ReportFilterInjectionTests(AppTestCase):
    """Report filters are converted to numbers. Blank = no filter;
    any other non-numeric value is rejected with HTTP 400."""

    def setUp(self):
        super().setUp()
        self.total = self.novel_count()

    def test_valid_filters_still_work(self):
        expected = self.query(
            "SELECT COUNT(*) AS c FROM novels WHERE genre_id = 1 AND status_id = 2 "
            "AND rating >= 9.0 AND rating <= 10.0"
        )[0]["c"]
        r = self.client.get("/report?genre_id=1&status_id=2&min_rating=9.0&max_rating=10.0")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(report_count(r), expected)

    def test_injection_in_filters_is_rejected(self):
        payloads = {
            "genre_id": ["1 OR 1=1", "1; DROP TABLE novels", "1) OR (1=1"],
            "status_id": ["2 OR 1=1", "' OR '1'='1"],
            "min_rating": ["0 OR 1=1", "9; DELETE FROM novels"],
            "max_rating": ["10 OR 1=1"],
        }
        for field, values in payloads.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    r = self.client.get("/report", query_string={field: value})
                    self.assertEqual(r.status_code, 400)
        self.assertEqual(self.table_names() & EXPECTED_TABLES, EXPECTED_TABLES)
        self.assertEqual(self.novel_count(), self.total)

    def test_invalid_numeric_filters_are_rejected(self):
        for field in ["genre_id", "status_id", "min_rating", "max_rating"]:
            for value in ["abc", "nan", "inf", "-inf", "1e999", "1.5x"]:
                with self.subTest(field=field, value=value):
                    r = self.client.get("/report", query_string={field: value})
                    self.assertEqual(r.status_code, 400)
        # Ratings may be decimals, but genre/status ids must be integers.
        self.assertEqual(self.client.get("/report?genre_id=1.5").status_code, 400)

    def test_blank_filters_mean_no_filter(self):
        # This is what the form sends for "All Genres" / empty rating boxes.
        r = self.client.get("/report?genre_id=&status_id=&min_rating=&max_rating=")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(report_count(r), self.total)
        r = self.client.get("/report?min_rating=+&max_rating=")  # whitespace only
        self.assertEqual(r.status_code, 200)
        self.assertEqual(report_count(r), self.total)


class FormValidationTests(AppTestCase):
    """Non-numeric values in numeric fields are rejected with HTTP 400."""

    def test_non_numeric_fields_rejected(self):
        cases = [
            {"total_chapters": "abc"},
            {"current_chapter": "10; DROP TABLE novels"},
            {"genre_id": "1 OR 1=1"},
            {"status_id": ""},
            {"rating": "nine"},
            {"rating": "nan"},
            {"rating": "inf"},
        ]
        for override in cases:
            with self.subTest(override=override):
                before = self.novel_count()
                r = self.client.post("/add", data=novel_form(**override))
                self.assertEqual(r.status_code, 400)
                self.assertEqual(self.novel_count(), before)

                r = self.client.post("/edit/1", data=novel_form(**override))
                self.assertEqual(r.status_code, 400)

    def test_blank_rating_still_allowed(self):
        r = self.client.post("/add", data=novel_form(rating=""))
        self.assertEqual(r.status_code, 302)
        row = self.query("SELECT rating FROM novels ORDER BY novel_id DESC LIMIT 1")[0]
        self.assertIsNone(row["rating"])


class RouteParameterTests(AppTestCase):
    """novel_id in the URL is restricted to integers by Flask's <int:> converter."""

    def test_non_integer_ids_do_not_reach_sql(self):
        before = self.novel_count()
        self.assertEqual(self.client.get("/edit/1 OR 1=1").status_code, 404)
        self.assertEqual(self.client.post("/delete/1 OR 1=1").status_code, 404)
        self.assertEqual(self.client.post("/delete/1;DROP TABLE novels").status_code, 404)
        self.assertEqual(self.novel_count(), before)
        self.assertEqual(self.table_names() & EXPECTED_TABLES, EXPECTED_TABLES)


class ParameterBindingDemo(AppTestCase):
    """Shows WHY binding matters, using a SELECT on the test database only."""

    def test_concatenation_is_vulnerable_but_binding_is_not(self):
        payload = "' OR '1'='1"
        conn = sqlite3.connect(self.db_path)
        try:
            # UNSAFE (for demonstration only, never used in the app):
            unsafe_sql = "SELECT * FROM novels WHERE title = '" + payload + "'"
            unsafe_rows = conn.execute(unsafe_sql).fetchall()

            # SAFE: the payload is bound as one string value.
            safe_rows = conn.execute(
                "SELECT * FROM novels WHERE title = ?", (payload,)
            ).fetchall()
        finally:
            conn.close()

        self.assertEqual(len(unsafe_rows), self.novel_count())  # every row leaked
        self.assertEqual(len(safe_rows), 0)  # no novel has that literal title


class StaticAuditTests(unittest.TestCase):
    """Scan app.py: no execute() call may build SQL from formatted strings."""

    def setUp(self):
        self.tree = ast.parse((PROJECT_ROOT / "app.py").read_text())

    def test_execute_never_receives_formatted_sql(self):
        execute_calls = [
            node for node in ast.walk(self.tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"execute", "executemany", "executescript"}
        ]
        self.assertGreater(len(execute_calls), 0)
        for call in execute_calls:
            sql_arg = call.args[0]
            with self.subTest(line=call.lineno):
                self.assertNotIsInstance(sql_arg, ast.JoinedStr, "f-string SQL")
                self.assertFalse(
                    isinstance(sql_arg, ast.BinOp), "SQL built with + or % in execute()"
                )
                self.assertFalse(
                    isinstance(sql_arg, ast.Call)
                    and isinstance(sql_arg.func, ast.Attribute)
                    and sql_arg.func.attr == "format",
                    ".format() SQL",
                )

    def test_dynamic_report_query_appends_only_constants(self):
        for node in ast.walk(self.tree):
            if (
                isinstance(node, ast.AugAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "query"
            ):
                with self.subTest(line=node.lineno):
                    self.assertIsInstance(node.value, ast.Constant)
                    self.assertIsInstance(node.value.value, str)


if __name__ == "__main__":
    unittest.main()
