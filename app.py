from flask import Flask, render_template, request, redirect, url_for
from database import get_db_connection


app = Flask(__name__)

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
        title = request.form["title"]
        author = request.form["author"]
        total_chapters = int(request.form["total_chapters"])
        current_chapter = int(request.form["current_chapter"])
        rating = request.form.get("rating")
        genre_id = int(request.form["genre_id"])
        status_id = int(request.form["status_id"])

        if rating == "":
            rating = None
        else:
            rating = float(rating)

        conn.execute("""
            INSERT INTO novels
            (title, author, total_chapters,
             current_chapter, rating, genre_id, status_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            title, author, total_chapters,
            current_chapter, rating, genre_id, status_id
        ))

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
        title = request.form["title"]
        author = request.form["author"]
        total_chapters = int(request.form["total_chapters"])
        current_chapter = int(request.form["current_chapter"])
        rating = request.form.get("rating")
        genre_id = int(request.form["genre_id"])
        status_id = int(request.form["status_id"])

        rating = float(rating) if rating else None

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
        """, (
            title, author, total_chapters,
            current_chapter, rating,
            genre_id, status_id, novel_id
        ))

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
    conn = get_db_connection()

    genre_id = request.args.get("genre_id", type=int)
    status_id = request.args.get("status_id", type=int)
    min_rating = request.args.get("min_rating", type=float)
    max_rating = request.args.get("max_rating", type=float)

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
