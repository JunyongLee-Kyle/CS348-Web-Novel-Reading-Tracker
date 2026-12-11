"""Application tests: CRUD, report filtering/statistics, dropdowns.

All requests go through the real Flask routes against a temporary
database built from schema.sql.
"""
import re
import unittest

from markupsafe import escape

from helpers import AppTestCase


def novel_form(**overrides):
    form = {
        "title": "New Novel",
        "author": "New Author",
        "total_chapters": "120",
        "current_chapter": "30",
        "rating": "7.5",
        "genre_id": "2",
        "status_id": "2",
    }
    form.update(overrides)
    return form


def page_text(response):
    """Response HTML with whitespace collapsed, for simple matching."""
    return " ".join(response.get_data(as_text=True).split())


class CrudTests(AppTestCase):
    def test_index_lists_every_novel(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        for row in self.query("SELECT title FROM novels"):
            self.assertIn(str(escape(row["title"])), html)

    def test_add_novel_persists_exact_values(self):
        r = self.client.post("/add", data=novel_form())
        self.assertEqual(r.status_code, 302)
        row = self.query("SELECT * FROM novels ORDER BY novel_id DESC LIMIT 1")[0]
        self.assertEqual(
            (row["title"], row["author"], row["total_chapters"], row["current_chapter"],
             row["rating"], row["genre_id"], row["status_id"]),
            ("New Novel", "New Author", 120, 30, 7.5, 2, 2),
        )

    def test_edit_novel_updates_only_that_novel(self):
        others = [tuple(r) for r in self.query("SELECT * FROM novels WHERE novel_id != 2")]
        r = self.client.post("/edit/2", data=novel_form(title="Edited", rating=""))
        self.assertEqual(r.status_code, 302)
        row = self.query("SELECT * FROM novels WHERE novel_id = 2")[0]
        self.assertEqual(row["title"], "Edited")
        self.assertIsNone(row["rating"])
        self.assertEqual(
            [tuple(r) for r in self.query("SELECT * FROM novels WHERE novel_id != 2")], others
        )

    def test_edit_form_shows_current_values(self):
        r = self.client.get("/edit/1")
        self.assertEqual(r.status_code, 200)
        self.assertIn('value="Solo Leveling"', r.get_data(as_text=True))

    def test_delete_novel(self):
        before = self.novel_count()
        r = self.client.post("/delete/3")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.novel_count(), before - 1)
        self.assertEqual(self.query("SELECT * FROM novels WHERE novel_id = 3"), [])

    def test_delete_missing_novel_changes_nothing(self):
        before = self.novel_count()
        self.assertEqual(self.client.post("/delete/9999").status_code, 302)
        self.assertEqual(self.novel_count(), before)

    def test_missing_novel_returns_404(self):
        before = self.novel_count()
        self.assertEqual(self.client.get("/edit/9999").status_code, 404)
        self.assertEqual(self.client.post("/edit/9999", data=novel_form()).status_code, 404)
        self.assertEqual(self.novel_count(), before)  # nothing was inserted


class ReportTests(AppTestCase):
    COMBINATIONS = [
        ("", ""),
        ("genre_id=1", "genre_id = 1"),
        ("status_id=2", "status_id = 2"),
        ("min_rating=9&max_rating=10", "rating >= 9 AND rating <= 10"),
        ("genre_id=1&status_id=2", "genre_id = 1 AND status_id = 2"),
        ("genre_id=1&min_rating=9", "genre_id = 1 AND rating >= 9"),
        ("status_id=3&max_rating=9.2", "status_id = 3 AND rating <= 9.2"),
        ("genre_id=1&status_id=2&min_rating=9&max_rating=10",
         "genre_id = 1 AND status_id = 2 AND rating >= 9 AND rating <= 10"),
        ("genre_id=6&status_id=5", "genre_id = 6 AND status_id = 5"),  # no matches
    ]

    def test_filters_and_statistics_match_sql(self):
        for query_string, where in self.COMBINATIONS:
            with self.subTest(filters=query_string or "none"):
                where_sql = f"WHERE {where}" if where else ""
                # Test-only SQL; `where` comes from the constant list above.
                expected = self.query(f"""
                    SELECT COUNT(*) AS c,
                           AVG(rating) AS avg_rating,
                           AVG(CASE WHEN total_chapters > 0
                               THEN current_chapter * 100.0 / total_chapters END) AS avg_progress
                    FROM novels {where_sql}
                """)[0]
                titles = [r["title"] for r in self.query(
                    f"SELECT title FROM novels {where_sql} ORDER BY title")]

                r = self.client.get("/report?" + query_string)
                self.assertEqual(r.status_code, 200)
                text = page_text(r)
                self.assertIn(f"Total Novels: {expected['c']}", text)
                avg_r = "N/A" if expected["avg_rating"] is None else f"{expected['avg_rating']:.2f}"
                avg_p = "N/A" if expected["avg_progress"] is None else f"{expected['avg_progress']:.1f}%"
                self.assertIn(f"Average Rating: {avg_r}", text)
                self.assertIn(f"Average Progress: {avg_p}", text)

                # Rows appear in ORDER BY title order.
                html = r.get_data(as_text=True)
                positions = [html.index(str(escape(t))) for t in titles]
                self.assertEqual(positions, sorted(positions))
                if not titles:
                    self.assertIn("No novels found.", html)

    def test_selected_filters_are_kept_in_form(self):
        r = self.client.get("/report?genre_id=1&min_rating=8.5")
        html = page_text(r)
        self.assertRegex(html, r'<option value="1" selected > Fantasy')
        self.assertIn('name="min_rating" min="0" max="10" step="0.1" value="8.5"', html)


class DropdownTests(AppTestCase):
    def options(self, html, select_name):
        block = re.search(rf'<select name="{select_name}".*?</select>', html, re.S).group(0)
        return [" ".join(o.split()) for o in re.findall(r">\s*([^<]+?)\s*</option>", block)]

    def test_dropdowns_come_from_database(self):
        genres = [r["name"] for r in self.query("SELECT name FROM genres ORDER BY name")]
        statuses = [r["name"] for r in self.query(
            "SELECT name FROM reading_statuses ORDER BY status_id")]
        for url in ["/add", "/edit/1", "/report"]:
            with self.subTest(url=url):
                html = self.client.get(url).get_data(as_text=True)
                got_genres = [g for g in self.options(html, "genre_id") if g != "All Genres"]
                got_statuses = [s for s in self.options(html, "status_id") if s != "All Statuses"]
                self.assertEqual(got_genres, genres)
                self.assertEqual(got_statuses, statuses)

    def test_new_genre_appears_without_code_change(self):
        conn = self.connect()
        conn.execute("INSERT INTO genres (name) VALUES ('Horror')")
        for url in ["/add", "/edit/1", "/report"]:
            with self.subTest(url=url):
                html = self.client.get(url).get_data(as_text=True)
                self.assertIn("Horror", self.options(html, "genre_id"))


class DatabasePathConfigTests(unittest.TestCase):
    """NOVELS_DB lets the demo use a copy instead of novels.db."""

    def database_path(self, env_value):
        import os
        import subprocess
        import sys

        from helpers import PROJECT_ROOT

        env = dict(os.environ)
        env.pop("NOVELS_DB", None)
        if env_value is not None:
            env["NOVELS_DB"] = env_value
        out = subprocess.run(
            [sys.executable, "-c", "import database; print(database.DATABASE)"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()

    def test_default_is_novels_db(self):
        self.assertTrue(self.database_path(None).endswith("novels.db"))
        self.assertTrue(self.database_path("").endswith("novels.db"))

    def test_env_var_overrides_path(self):
        self.assertEqual(self.database_path("demo_novels.db"), "demo_novels.db")


if __name__ == "__main__":
    unittest.main()
