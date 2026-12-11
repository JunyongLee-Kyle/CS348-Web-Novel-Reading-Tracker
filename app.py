import math
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from flask import Flask, render_template, request, redirect, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from database import get_db_connection, transaction


def load_secret_key():
    """Secret key for signing the session cookie that holds the CSRF token.

    Production: NOVELS_SECRET_KEY_FILE points to a file outside Git with
    restricted permissions (all Gunicorn workers must share the same key).
    Local development: if it is not set, a random key is generated for this
    process only (tokens stop working after a restart, which is harmless).
    """
    key_file = os.environ.get("NOVELS_SECRET_KEY_FILE")
    if key_file:
        key = Path(key_file).read_text().strip()
        if len(key) < 32:
            raise RuntimeError("secret key in NOVELS_SECRET_KEY_FILE is too short")
        return key
    return secrets.token_hex(32)


app = Flask(__name__)
app.config["SECRET_KEY"] = load_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Over HTTPS (production), only send the session cookie over HTTPS.
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("NOVELS_COOKIE_SECURE") == "1"

# CSRF protection (Flask-WTF): every POST must carry a valid csrf_token
# from a form this site rendered. Protects add, edit, and delete.
csrf = CSRFProtect(app)

# Behind Nginx (production): trust its X-Forwarded-* headers so Flask
# knows the original request used HTTPS and the public host name.
if os.environ.get("NOVELS_BEHIND_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    app.logger.warning("CSRF check failed: %s", error.description)
    return "Invalid or missing form token. Please reload the page and try again.", 400


def parse_finite_float(value):
    """Convert text to a float, rejecting NaN and Infinity.

    float() accepts "nan" and "inf", which are not meaningful ratings
    (SQLite stores NaN as NULL). Raises ValueError for any bad input.
    """
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("value must be a finite number")
    return number


def parse_optional_filter(args, name, convert):
    """Return None if the filter is missing or blank; otherwise convert it.

    Raises ValueError if a non-blank value cannot be converted.
    """
    raw = args.get(name, "").strip()
    if raw == "":
        return None
    return convert(raw)


def parse_novel_form(form):
    """Convert submitted form fields to Python types BEFORE any SQL runs.

    Returns a tuple in the column order used by the INSERT and UPDATE
    statements. Raises ValueError if a numeric field is not a number.
    Text fields (title, author) are returned unchanged: they are never
    put into SQL text, only passed as bound ? parameters.
    """
    rating = form.get("rating", "").strip()
    return (
        form["title"],
        form["author"],
        int(form["total_chapters"]),
        int(form["current_chapter"]),
        parse_finite_float(rating) if rating else None,
        int(form["genre_id"]),
        int(form["status_id"]),
    )


def build_report_query(genre_id=None, status_id=None,
                       min_rating=None, max_rating=None):
    """Build the /report SQL and its parameter list.

    Kept in one function so the /report route, the EXPLAIN QUERY PLAN
    script (explain_report_queries.py), and the tests all run exactly
    the same SQL.
    """
    # Dynamic SQL, built safely: only FIXED strings written in this file
    # (" AND n.genre_id = ?", ...) are appended to the query text. User
    # values go only into `params` and are bound to the ? placeholders,
    # so they are always treated as data, never as SQL.
    query = """
        SELECT n.*, g.name AS genre, s.name AS status
        FROM novels n
        JOIN genres g ON n.genre_id = g.genre_id
        JOIN reading_statuses s ON n.status_id = s.status_id
        WHERE 1 = 1
    """
    params = []

    if genre_id is not None:
        query += " AND n.genre_id = ?"
        params.append(genre_id)

    if status_id is not None:
        query += " AND n.status_id = ?"
        params.append(status_id)

    if min_rating is not None:
        query += " AND n.rating >= ?"
        params.append(min_rating)

    if max_rating is not None:
        query += " AND n.rating <= ?"
        params.append(max_rating)

    query += " ORDER BY n.title"

    return query, params

@app.errorhandler(sqlite3.IntegrityError)
def handle_integrity_error(error):
    # A CHECK / FOREIGN KEY / NOT NULL rule rejected the data. The transaction
    # was already rolled back by transaction(); the details stay in the log.
    app.logger.warning("Integrity error: %s", error)
    return (
        "Invalid data: the values break a database rule "
        "(e.g. current chapter cannot exceed total chapters, "
        "rating must be 0-10, genre/status must exist).",
        400,
    )


@app.errorhandler(sqlite3.OperationalError)
def handle_operational_error(error):
    # Most likely "database is locked": another connection held the write
    # lock longer than the busy timeout. Do not expose internal details.
    app.logger.warning("Database operational error: %s", error)
    if "locked" in str(error) or "busy" in str(error):
        return "The database is busy. Please try again in a moment.", 503
    return "A database error occurred.", 500


def load_dropdown_options(conn):
    """Genre and status options for the <select> menus (read from the DB)."""
    genres = conn.execute(
        "SELECT * FROM genres ORDER BY name"
    ).fetchall()

    statuses = conn.execute(
        "SELECT * FROM reading_statuses ORDER BY status_id"
    ).fetchall()

    return genres, statuses


# Every route opens its connection with closing(...), so the connection is
# closed even if an exception is raised. Every group of statements runs in
# transaction(...), which commits on success and rolls back on any error.

@app.route("/")
def index():
    with closing(get_db_connection()) as conn:
        # A single SELECT is already atomic (SQLite runs it in its own
        # read transaction), so no explicit transaction is needed here.
        novels = conn.execute("""
            SELECT
                n.novel_id,
                n.title,
                n.author,
                n.total_chapters,
                n.current_chapter,
                n.rating,
                g.name AS genre,
                s.name AS status
            FROM novels n
            JOIN genres g ON n.genre_id = g.genre_id
            JOIN reading_statuses s ON n.status_id = s.status_id
            ORDER BY n.novel_id
        """).fetchall()

    return render_template("index.html", novels=novels)


@app.route("/add", methods=["GET", "POST"])
def add_novel():
    if request.method == "POST":
        try:
            values = parse_novel_form(request.form)
        except ValueError:
            return "Invalid input: chapters, rating, genre, and status must be numbers.", 400

        with closing(get_db_connection()) as conn:
            with transaction(conn):
                # All 7 values are bound to ? placeholders; none are put into the SQL text.
                conn.execute("""
                    INSERT INTO novels
                    (title, author, total_chapters,
                     current_chapter, rating, genre_id, status_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, values)

        return redirect(url_for("index"))

    with closing(get_db_connection()) as conn:
        with transaction(conn):
            genres, statuses = load_dropdown_options(conn)

    return render_template(
        "add_novel.html",
        genres=genres,
        statuses=statuses
    )


@app.route("/edit/<int:novel_id>", methods=["GET", "POST"])
def edit_novel(novel_id):
    if request.method == "POST":
        try:
            values = parse_novel_form(request.form)
        except ValueError:
            return "Invalid input: chapters, rating, genre, and status must be numbers.", 400

        with closing(get_db_connection()) as conn:
            # Read-then-write: BEGIN IMMEDIATE takes the write lock up front,
            # so no other connection can change or delete this novel between
            # the existence check and the UPDATE. Form parsing happens
            # BEFORE this point to keep the locked section short.
            with transaction(conn, "IMMEDIATE"):
                exists = conn.execute(
                    "SELECT 1 FROM novels WHERE novel_id = ?",
                    (novel_id,)
                ).fetchone()

                if exists is not None:
                    # Bound parameters: the 7 form values followed by the novel_id from the URL.
                    conn.execute("""
                        UPDATE novels
                        SET title = ?,
                            author = ?,
                            total_chapters = ?,
                            current_chapter = ?,
                            rating = ?,
                            genre_id = ?,
                            status_id = ?
                        WHERE novel_id = ?
                    """, values + (novel_id,))

        if exists is None:
            return "Novel not found", 404
        return redirect(url_for("index"))

    with closing(get_db_connection()) as conn:
        # One read transaction: the novel and the dropdown options come
        # from the same snapshot.
        with transaction(conn):
            novel = conn.execute(
                "SELECT * FROM novels WHERE novel_id = ?",
                (novel_id,)
            ).fetchone()
            genres, statuses = load_dropdown_options(conn)

    if novel is None:
        return "Novel not found", 404

    return render_template(
        "edit_novel.html",
        novel=novel,
        genres=genres,
        statuses=statuses
    )


@app.route("/delete/<int:novel_id>", methods=["POST"])
def delete_novel(novel_id):
    with closing(get_db_connection()) as conn:
        with transaction(conn):
            conn.execute(
                "DELETE FROM novels WHERE novel_id = ?",
                (novel_id,)
            )

    return redirect(url_for("index"))


@app.route("/report")
def report():
    # Filters are converted to numbers before any SQL runs.
    # Missing or blank filter -> no filter ("All Genres", empty rating box).
    # Any other non-numeric value (e.g. "abc", "1 OR 1=1", "nan") -> HTTP 400.
    try:
        genre_id = parse_optional_filter(request.args, "genre_id", int)
        status_id = parse_optional_filter(request.args, "status_id", int)
        min_rating = parse_optional_filter(request.args, "min_rating", parse_finite_float)
        max_rating = parse_optional_filter(request.args, "max_rating", parse_finite_float)
    except ValueError:
        return "Invalid filter: genre, status, and ratings must be numbers.", 400

    query, params = build_report_query(genre_id, status_id, min_rating, max_rating)

    with closing(get_db_connection()) as conn:
        # One read transaction for all three SELECTs. In WAL mode the
        # snapshot is fixed at the first SELECT, so the rows, the statistics
        # computed from them, and the dropdown options all reflect the same
        # committed state, even if another user commits in between.
        with transaction(conn):
            novels = conn.execute(query, params).fetchall()
            genres, statuses = load_dropdown_options(conn)

    count = len(novels)

    rated = [n["rating"] for n in novels
             if n["rating"] is not None]

    avg_rating = (
        sum(rated) / len(rated) if rated else None
    )

    progress = [
        n["current_chapter"] / n["total_chapters"] * 100
        for n in novels if n["total_chapters"] > 0
    ]

    avg_progress = (
        sum(progress) / len(progress) if progress else None
    )

    return render_template(
        "report.html",
        novels=novels,
        genres=genres,
        statuses=statuses,
        genre_id=genre_id,
        status_id=status_id,
        min_rating=min_rating,
        max_rating=max_rating,
        count=count,
        avg_rating=avg_rating,
        avg_progress=avg_progress
    )


if __name__ == "__main__":
    app.run(debug=True)
