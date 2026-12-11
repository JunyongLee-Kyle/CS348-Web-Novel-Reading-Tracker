
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# Default: novels.db next to this file. Set NOVELS_DB to use another
# database file (e.g. a demo copy) without touching the real data:
#     NOVELS_DB=demo_novels.db python3 app.py
DATABASE = Path(
    os.environ.get("NOVELS_DB") or Path(__file__).resolve().parent / "novels.db"
)

# How long a connection waits for another connection's write lock
# before giving up with "database is locked" (sqlite3.OperationalError).
BUSY_TIMEOUT_SECONDS = 5.0

TRANSACTION_MODES = {"DEFERRED", "IMMEDIATE"}


def get_db_connection():
    """Open a connection configured the same way for every request.

    - timeout: SQLite's busy timeout (waits for locks instead of failing at once).
    - isolation_level=None: Python never opens transactions implicitly; the
      app starts them explicitly with transaction() below, so every
      transaction boundary is visible in the code.
    - foreign_keys: SQLite's default is OFF, so it is turned on for every
      connection.
    WAL journal mode is stored in the database file itself (set by
    init_db.py / migrate_stage3.py), so it does not need to be set here.
    """
    conn = sqlite3.connect(
        DATABASE, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(conn, mode="DEFERRED"):
    """Run a block of statements as ONE transaction.

    Commits if the block finishes normally; rolls back if it raises, then
    re-raises the exception. Either way, no transaction (and no lock) is
    left open on the connection.

    mode="DEFERRED"  : default; takes a read snapshot at the first SELECT.
    mode="IMMEDIATE" : takes the write lock at BEGIN, for read-then-write.
    """
    if mode not in TRANSACTION_MODES:
        raise ValueError(f"unsupported transaction mode: {mode}")
    conn.execute(f"BEGIN {mode}")  # mode is one of the two fixed strings above
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
