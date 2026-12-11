"""Before/after check for the Stage 3 locking bug.

Bug (found in Step 1): a write that violated a CHECK constraint returned
HTTP 500 and left its transaction open, so the NEXT write waited for the
busy timeout and failed with "database is locked".

The requests run against a THROWAWAY temporary database, never against
the real one:
  * with --source DB: a copy of DB made with SQLite's backup API
    (DB itself is only read, never written);
  * without --source: a new database built from the project's schema.sql.

Usage (demo):
    git worktree add /tmp/before_step3 before-step3     # code before Step 3 (tag)
    python3 scripts/lock_bug_probe.py /tmp/before_step3 --source demo_novels.db
    python3 scripts/lock_bug_probe.py . --source demo_novels.db
    git worktree remove /tmp/before_step3
"""
import argparse
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("project", nargs="?", default=".",
                    help="project folder whose app.py to test (default: .)")
parser.add_argument("--source", help="database to copy for the test (read-only)")
args = parser.parse_args()

project = Path(args.project).resolve()
sys.path.insert(0, str(project))

import database  # noqa: E402  (from the project given above)

tmpdir = tempfile.TemporaryDirectory()
db = Path(tmpdir.name) / "probe.db"
conn = sqlite3.connect(db)
if args.source:
    source_path = Path(args.source).resolve()
    if not source_path.exists():
        sys.exit(f"--source {source_path} does not exist")
    source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    source.backup(conn)  # copy into the temporary database
    source.close()
else:
    conn.executescript((project / "schema.sql").read_text())
conn.close()
database.DATABASE = db

from app import app  # noqa: E402

app.config["TESTING"] = False   # handle errors like the real server does
app.config["WTF_CSRF_ENABLED"] = False  # this probe tests database behavior, not CSRF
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
print(f"Database: temporary copy of {args.source}" if args.source
      else "Database: temporary database built from schema.sql")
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
