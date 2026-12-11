"""Before/after check for the Stage 3 locking bug.

Bug (found in Step 1): a write that violated a CHECK constraint returned
HTTP 500 and left its transaction open, so the NEXT write waited for the
busy timeout and failed with "database is locked".

This script never touches novels.db: it builds a temporary database from
the given project's schema.sql and sends requests through Flask's test client.

Usage:
    python3 scripts/lock_bug_probe.py .                 # current code (fixed)
    git worktree add /tmp/before_step3 4fe33ec          # code before Step 3
    python3 scripts/lock_bug_probe.py /tmp/before_step3 # shows the bug
    git worktree remove /tmp/before_step3
"""
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

project = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(project))

import database  # noqa: E402  (from the project given above)

tmpdir = tempfile.TemporaryDirectory()
db = Path(tmpdir.name) / "probe.db"
conn = sqlite3.connect(db)
conn.executescript((project / "schema.sql").read_text())
conn.close()
database.DATABASE = db

from app import app  # noqa: E402

app.config["TESTING"] = False   # handle errors like the real server does
app.logger.disabled = True      # keep the output short
client = app.test_client()

form = dict(title="Probe", author="A", total_chapters="10", current_chapter="1",
            rating="5", genre_id="1", status_id="1")


def lock_state():
    other = sqlite3.connect(db, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        return "FREE"
    except sqlite3.OperationalError as e:
        return f"HELD by another connection ({e})"
    finally:
        other.close()


print(f"Project: {project}")
r = client.post("/add", data=dict(form, current_chapter="99"))
print(f"1. Invalid write (current 99 > total 10): HTTP {r.status_code}")
print(f"2. Write lock right after the failed write: {lock_state()}")
start = time.monotonic()
r = client.post("/add", data=form)
print(f"3. Next VALID write: HTTP {r.status_code} after {time.monotonic() - start:.2f}s")
check = sqlite3.connect(db)
saved = check.execute("SELECT COUNT(*) FROM novels WHERE title = 'Probe'").fetchone()[0]
check.close()
print(f"4. Valid row saved: {saved}")
