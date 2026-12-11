import math

from flask import Flask, render_template, request, redirect, url_for
from database import get_db_connection


app = Flask(__name__)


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

@app.route("/")
def index():
    conn = get_db_connection()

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

    conn.close()

    return render_template("index.html", novels=novels)


@app.route("/add", methods=["GET", "POST"])
def add_novel():
    conn = get_db_connection()

    if request.method == "POST":
        try:
            values = parse_novel_form(request.form)
        except ValueError:
            conn.close()
            return "Invalid input: chapters, rating, genre, and status must be numbers.", 400

        # All 7 values are bound to ? placeholders; none are put into the SQL text.
        conn.execute("""
            INSERT INTO novels
            (title, author, total_chapters,
             current_chapter, rating, genre_id, status_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, values)

        conn.commit()
        conn.close()

        return redirect(url_for("index"))

    genres = conn.execute(
        "SELECT * FROM genres ORDER BY name"
    ).fetchall()

    statuses = conn.execute(
        "SELECT * FROM reading_statuses ORDER BY status_id"
    ).fetchall()

    conn.close()

    return render_template(
        "add_novel.html",
        genres=genres,
        statuses=statuses
    )


@app.route("/edit/<int:novel_id>", methods=["GET", "POST"])
def edit_novel(novel_id):
    conn = get_db_connection()

    novel = conn.execute(
        "SELECT * FROM novels WHERE novel_id = ?",
        (novel_id,)
    ).fetchone()

    if novel is None:
        conn.close()
        return "Novel not found", 404

    if request.method == "POST":
        try:
            values = parse_novel_form(request.form)
        except ValueError:
            conn.close()
            return "Invalid input: chapters, rating, genre, and status must be numbers.", 400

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

        conn.commit()
        conn.close()
        return redirect(url_for("index"))

    genres = conn.execute(
        "SELECT * FROM genres ORDER BY name"
    ).fetchall()

    statuses = conn.execute(
        "SELECT * FROM reading_statuses ORDER BY status_id"
    ).fetchall()

    conn.close()

    return render_template(
        "edit_novel.html",
        novel=novel,
        genres=genres,
        statuses=statuses
    )


@app.route("/delete/<int:novel_id>", methods=["POST"])
def delete_novel(novel_id):
    conn = get_db_connection()

    conn.execute(
        "DELETE FROM novels WHERE novel_id = ?",
        (novel_id,)
    )

    conn.commit()
    conn.close()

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

    conn = get_db_connection()

    query, params = build_report_query(genre_id, status_id, min_rating, max_rating)

    novels = conn.execute(query, params).fetchall()

    genres = conn.execute(
        "SELECT * FROM genres ORDER BY name"
    ).fetchall()

    statuses = conn.execute(
        "SELECT * FROM reading_statuses ORDER BY status_id"
    ).fetchall()

    conn.close()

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
