"""Create a NEW database from schema.sql (tables, indexes, sample data).

Use this in a fresh environment where novels.db does not exist yet.
It refuses to touch an existing file, so it can never erase your data.
For an existing Stage 2 database, run migrate_stage3.py instead.

Usage:
    python3 init_db.py                 # creates novels.db
    python3 init_db.py path/to/new.db
"""
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
SCHEMA = PROJECT_ROOT / "schema.sql"


def init_db(db_path):
    db_path = Path(db_path)
    if db_path.exists():
        raise FileExistsError(
            f"{db_path} already exists; not overwriting. "
            "Use migrate_stage3.py to upgrade an existing database."
        )
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA.read_text())
    finally:
        conn.close()
    return db_path


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "novels.db"
    try:
        init_db(target)
    except FileExistsError as e:
        print(e)
        sys.exit(1)
    print(f"Created {target} from {SCHEMA.name}")


if __name__ == "__main__":
    main()
