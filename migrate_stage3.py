"""Upgrade an EXISTING Stage 2 database to Stage 3. Safe to run repeatedly.

What it does:
  1. Makes a backup copy with SQLite's online backup API.
  2. Records every row of genres, reading_statuses, and novels.
  3. Creates the Stage 3 indexes (IF NOT EXISTS) inside one transaction.
  4. Re-reads every row; if anything differs, it rolls back.
  5. Switches the database to WAL journal mode (persistent setting).
  6. Runs PRAGMA integrity_check and foreign_key_check.

It only ADDS indexes and changes the journal mode; it never inserts,
updates, or deletes rows.

Usage:
    python3 migrate_stage3.py                # migrates novels.db
    python3 migrate_stage3.py path/to/other.db
"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# Must match the CREATE INDEX statements in schema.sql (a test checks this).
INDEX_STATEMENTS = {
    "idx_novels_genre_status_rating":
        "CREATE INDEX IF NOT EXISTS idx_novels_genre_status_rating "
        "ON novels (genre_id, status_id, rating)",
    "idx_novels_status":
        "CREATE INDEX IF NOT EXISTS idx_novels_status ON novels (status_id)",
    "idx_novels_rating":
        "CREATE INDEX IF NOT EXISTS idx_novels_rating ON novels (rating)",
}

TABLES = {
    "genres": "genre_id",
    "reading_statuses": "status_id",
    "novels": "novel_id",
}


def snapshot_rows(conn):
    """Every row of every table, in primary-key order (exact values)."""
    return {
        table: conn.execute(f"SELECT * FROM {table} ORDER BY {pk}").fetchall()
        for table, pk in TABLES.items()  # table/pk names are constants above
    }


def backup_database(conn, backup_dir):
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = backup_dir / f"novels_before_stage3_{stamp}.db"
    dest = sqlite3.connect(backup_path)
    try:
        conn.backup(dest)  # SQLite online backup API
    finally:
        dest.close()
    return backup_path


def existing_indexes(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'novels'"
    ).fetchall()
    return {r[0] for r in rows}


def migrate(db_path, backup_dir=PROJECT_ROOT / "backups"):
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"{db_path} does not exist (use init_db.py for a new database)")

    # isolation_level=None: no implicit transactions; we issue BEGIN/COMMIT ourselves.
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        backup_path = backup_database(conn, backup_dir)
        before = snapshot_rows(conn)
        already = existing_indexes(conn)

        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in INDEX_STATEMENTS.values():
                conn.execute(statement)
            if snapshot_rows(conn) != before:
                raise RuntimeError("row data changed during migration")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

        # WAL journal mode (persistent; must be set outside a transaction).
        # Setting it again when it is already WAL is a no-op.
        journal_mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if journal_mode != "wal":
            raise RuntimeError(f"could not enable WAL mode (got {journal_mode!r})")

        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or fk_errors:
            raise RuntimeError(f"integrity_check={integrity!r}, foreign_key_check={fk_errors}")

        created = sorted(set(INDEX_STATEMENTS) - already)
        return {
            "backup": backup_path,
            "created": created,
            "already_present": sorted(set(INDEX_STATEMENTS) & already),
            "row_counts": {t: len(rows) for t, rows in before.items()},
            "integrity_check": integrity,
            "journal_mode": journal_mode,
        }
    finally:
        conn.close()


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "novels.db"
    result = migrate(target)
    print(f"Migrated: {target}")
    print(f"  Backup:          {result['backup']}")
    print(f"  Indexes created: {', '.join(result['created']) or '(none, already present)'}")
    print(f"  Already present: {', '.join(result['already_present']) or '(none)'}")
    print(f"  Rows unchanged:  {result['row_counts']}")
    print(f"  journal_mode:    {result['journal_mode']}")
    print(f"  integrity_check: {result['integrity_check']}")


if __name__ == "__main__":
    main()
