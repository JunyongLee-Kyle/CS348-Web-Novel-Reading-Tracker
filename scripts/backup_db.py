"""Make a consistent backup of the live SQLite database.

Uses SQLite's online backup API (Connection.backup), which is safe while the
web app is running: it copies a consistent snapshot, including changes still
in the WAL file. Copying novels.db with cp could miss those changes.

Each backup is checked with PRAGMA integrity_check, and only the newest
--keep backups are kept.

Usage:
    python scripts/backup_db.py SOURCE_DB BACKUP_DIR [--keep 14]
"""
import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

PREFIX = "novels_daily_"


def backup(source, backup_dir, keep):
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"{PREFIX}{stamp}.db"
    partial = target.with_suffix(".db.partial")

    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)) as src, \
         closing(sqlite3.connect(partial)) as dst:
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()[0]
        novels = dst.execute("SELECT COUNT(*) FROM novels").fetchone()[0]
    if result != "ok":
        partial.unlink()
        raise RuntimeError(f"integrity_check failed on backup: {result}")
    partial.rename(target)

    old = sorted(backup_dir.glob(f"{PREFIX}*.db"))[:-keep]
    for path in old:
        path.unlink()
    return target, novels, len(old)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("backup_dir", type=Path)
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    if not args.source.is_file():
        parser.error(f"source database not found: {args.source}")
    target, novels, removed = backup(args.source, args.backup_dir, args.keep)
    print(f"backup ok: {target} ({novels} novels, integrity ok, removed {removed} old)")


if __name__ == "__main__":
    sys.exit(main())
