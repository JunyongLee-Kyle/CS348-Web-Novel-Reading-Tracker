"""CSRF protection tests (Flask-WTF CSRFProtect).

Every state-changing request (POST /add, /edit/<id>, /delete/<id>) must
carry the csrf_token that this site rendered into its own form. A page on
another site cannot read that token, so it cannot forge the request, even
though the browser would attach the Basic Auth credentials automatically.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import PROJECT_ROOT, AppTestCase

from app import app


def novel_form(**overrides):
    form = {
        "title": "CSRF Novel", "author": "A", "total_chapters": "10",
        "current_chapter": "1", "rating": "5", "genre_id": "1", "status_id": "1",
    }
    form.update(overrides)
    return form


def token_from(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return match.group(1) if match else None


class CsrfEnforcedTests(AppTestCase):
    def setUp(self):
        super().setUp()
        app.config["WTF_CSRF_ENABLED"] = True  # restored by AppTestCase cleanup

    def token(self, url="/add", client=None):
        html = (client or self.client).get(url).get_data(as_text=True)
        token = token_from(html)
        self.assertIsNotNone(token, f"no csrf_token in {url}")
        return token

    def test_forms_include_hidden_token(self):
        for url in ["/", "/add", "/edit/1"]:
            with self.subTest(url=url):
                html = self.client.get(url).get_data(as_text=True)
                self.assertRegex(html, r'<input type="hidden" name="csrf_token" value="[^"]+">')
        # The report form is GET-only (it changes nothing), so it has no token.
        self.assertIsNone(token_from(self.client.get("/report").get_data(as_text=True)))

    def test_post_without_token_is_rejected_and_changes_nothing(self):
        before = [tuple(r) for r in self.query("SELECT * FROM novels ORDER BY novel_id")]
        for url, data in [("/add", novel_form()), ("/edit/1", novel_form()),
                          ("/delete/2", {})]:
            with self.subTest(url=url):
                r = self.client.post(url, data=data)
                self.assertEqual(r.status_code, 400)
                self.assertIn("Invalid or missing form token", r.get_data(as_text=True))
        after = [tuple(r) for r in self.query("SELECT * FROM novels ORDER BY novel_id")]
        self.assertEqual(after, before)

    def test_wrong_token_is_rejected(self):
        self.token()  # start a session
        r = self.client.post("/add", data=novel_form(csrf_token="not-a-real-token"))
        self.assertEqual(r.status_code, 400)

    def test_token_from_another_session_is_rejected(self):
        """An attacker's own token does not work in the victim's session."""
        attacker = app.test_client()
        attacker_token = self.token(client=attacker)
        self.token()  # victim has their own session
        before = self.novel_count()
        r = self.client.post("/add", data=novel_form(csrf_token=attacker_token))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.novel_count(), before)

    def test_valid_token_allows_add_edit_delete(self):
        before = self.novel_count()
        r = self.client.post("/add", data=novel_form(csrf_token=self.token("/add")))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.novel_count(), before + 1)

        r = self.client.post("/edit/1", data=novel_form(
            title="Edited With Token", csrf_token=self.token("/edit/1")))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.query("SELECT title FROM novels WHERE novel_id = 1")[0][0],
                         "Edited With Token")

        r = self.client.post("/delete/2", data={"csrf_token": self.token("/")})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.query("SELECT * FROM novels WHERE novel_id = 2"), [])

    def test_get_requests_do_not_need_a_token(self):
        for url in ["/", "/add", "/edit/1", "/report", "/report?genre_id=1"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_session_cookie_flags(self):
        r = self.client.get("/add")
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class SecretKeyConfigTests(unittest.TestCase):
    """The secret key comes from a file outside Git in production."""

    def run_app_import(self, env_overrides):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("NOVELS_")}
        env.update(env_overrides)
        return subprocess.run(
            [sys.executable, "-c",
             "import app; print(len(app.app.config['SECRET_KEY'])); "
             "print(app.app.config['SESSION_COOKIE_SECURE'])"],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True,
        )

    def test_key_read_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "secret_key"
            key_file.write_text("k" * 64 + "\n")
            out = self.run_app_import({"NOVELS_SECRET_KEY_FILE": str(key_file),
                                       "NOVELS_COOKIE_SECURE": "1"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["64", "True"])

    def test_short_key_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "secret_key"
            key_file.write_text("short")
            out = self.run_app_import({"NOVELS_SECRET_KEY_FILE": str(key_file)})
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("too short", out.stderr)

    def test_development_default_is_random_and_cookie_not_secure(self):
        out = self.run_app_import({})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["64", "False"])


if __name__ == "__main__":
    unittest.main()
