"""Print EXPLAIN QUERY PLAN for every /report filter combination.

Uses build_report_query() from app.py, so the SQL is exactly what the
/report page runs (JOINs and ORDER BY included). The database is opened
READ-ONLY, so this script never changes any data.

Usage:
    python3 explain_report_queries.py               # uses novels.db
    python3 explain_report_queries.py path/to/other.db
"""
import sqlite3
import sys
from pathlib import Path

from app import build_report_query

# Sample filter values: genre 1 = Fantasy, status 2 = Reading.
GENRE, STATUS, MIN_R, MAX_R = 1, 2, 8.0, 10.0

COMBINATIONS = [
    ("No filters", {}),
    ("Genre only", {"genre_id": GENRE}),
    ("Status only", {"status_id": STATUS}),
    ("Rating range only", {"min_rating": MIN_R, "max_rating": MAX_R}),
    ("Genre + status", {"genre_id": GENRE, "status_id": STATUS}),
    ("Genre + rating", {"genre_id": GENRE, "min_rating": MIN_R, "max_rating": MAX_R}),
    ("Status + rating", {"status_id": STATUS, "min_rating": MIN_R, "max_rating": MAX_R}),
    ("Genre + status + rating",
     {"genre_id": GENRE, "status_id": STATUS, "min_rating": MIN_R, "max_rating": MAX_R}),
]


def query_plan(conn, sql, params):
    """Return the plan as indented lines, like the sqlite3 CLI prints it."""
    rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    depth = {0: -1}
    lines = []
    for node_id, parent, _unused, detail in rows:
        depth[node_id] = depth.get(parent, -1) + 1
        lines.append("  " * depth[node_id] + detail)
    return lines


def main():
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "novels.db"
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    try:
        indexes = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'novels' ORDER BY name"
        ).fetchall()
        print(f"Database: {db_path}")
        print("Indexes on novels:", ", ".join(r[0] for r in indexes) or "(none)")
        for label, filters in COMBINATIONS:
            sql, params = build_report_query(**filters)
            where = " ".join(sql.split()).split("WHERE 1 = 1")[1]
            print(f"\n== {label}")
            print(f"   WHERE 1 = 1{where}   params={params}")
            for line in query_plan(conn, sql, params):
                print("   " + line)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
