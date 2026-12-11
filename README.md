# Web Novel Reading Tracker (CS348 Stage 3)

A small Flask + SQLite web application for keeping track of web novels:
what you are reading, how far you are, and how you rated each one.
Stage 3 adds **SQL injection protection, indexes, and transaction /
concurrency handling** on top of the Stage 2 application, without changing
its features or user interface. For grading it is deployed on a Google
Cloud VM at **<https://35.208.69.28/>** (HTTPS, password-protected; see
[Section 12](#12-csrf-protection-and-deployment) and `DEPLOYMENT.md`).

---

## Contents

1. [Technology stack](#1-technology-stack)
2. [Database design](#2-database-design)
3. [Installation and running](#3-installation-and-running)
4. [Application features](#4-application-features)
5. [SQL injection protection](#5-sql-injection-protection)
6. [Indexes](#6-indexes)
7. [Transactions](#7-transactions)
8. [Isolation, WAL mode, and concurrency](#8-isolation-wal-mode-and-concurrency)
9. [Testing](#9-testing)
10. [Known limitations](#10-known-limitations)
11. [AI Usage](#11-ai-usage)
12. [CSRF protection and deployment](#12-csrf-protection-and-deployment)
13. [Project files](#13-project-files)
14. [References](#14-references)

---

## 1. Technology stack

| Part | Technology |
|---|---|
| Language | Python 3 (developed on 3.13.12; also tested on 3.9.6) |
| Web framework | Flask 3.1 (Jinja templates) |
| Database | SQLite, through Python's built-in `sqlite3` module |
| Tests | Python's built-in `unittest` (no extra test libraries) |
| CSRF protection | Flask-WTF 1.3 (`CSRFProtect`) |
| Deployment | Gunicorn 27 + Nginx + systemd on Ubuntu 26.04 (Google Cloud), Python 3.13.18 / SQLite 3.55.0 from Miniforge |

The third-party dependencies are Flask and Flask-WTF (`requirements.txt`).
Gunicorn is used only on the server (`DEPLOYMENT.md`).

---

## 2. Database design

Three tables (unchanged from Stage 2):

```
genres (genre_id PK, name UNIQUE NOT NULL)
reading_statuses (status_id PK, name UNIQUE NOT NULL)
novels (novel_id PK, title, author, total_chapters, current_chapter,
        rating, genre_id FK -> genres, status_id FK -> reading_statuses)
```

- `genres` 1 : N `novels`, and `reading_statuses` 1 : N `novels`.
- Constraints: chapter counts ≥ 0, `current_chapter <= total_chapters`,
  `rating` is NULL or between 0 and 10, genre and status must exist
  (foreign keys).
- SQLite does **not** enforce foreign keys unless `PRAGMA foreign_keys = ON`
  is set on each connection
  ([SQLite docs](https://www.sqlite.org/pragma.html#pragma_foreign_keys));
  `get_db_connection()` in `database.py` does this for every connection.

Stage 3 additions to the schema (`schema.sql`):

- Three indexes on `novels` ([Section 6](#6-indexes)).
- `PRAGMA journal_mode = WAL` ([Section 8](#8-isolation-wal-mode-and-concurrency)).

---

## 3. Installation and running

```bash
git clone https://github.com/JunyongLee-Kyle/CS348-Web-Novel-Reading-Tracker.git
cd CS348-Web-Novel-Reading-Tracker

python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Database setup

The repository includes `novels.db` (the database used in the demo, already
migrated to Stage 3). Pick **one** of the following:

| Situation | Command | What it does |
|---|---|---|
| Use the included `novels.db` | nothing to do | Already has the indexes and WAL mode |
| Start from scratch | `rm novels.db` then `python3 init_db.py` | Creates a new `novels.db` from `schema.sql` (tables, indexes, WAL, sample data). It refuses to overwrite an existing file. |
| Upgrade an existing Stage 2 database | `python3 migrate_stage3.py` | Makes a backup, adds the indexes, turns on WAL mode, and checks that no row changed. Safe to run more than once. |

### Run the app

```bash
python3 -m flask --app app run --debug --port 5001
```

Then open <http://127.0.0.1:5001>.

- `python3 app.py` also works, but it uses port 5000. On macOS, port 5000
  is often taken by the AirPlay Receiver, so port 5001 is used above.
- To run against a **copy** of the database (for example in a demo), set
  `NOVELS_DB`:

  ```bash
  sqlite3 novels.db ".backup demo_novels.db"      # safe copy (SQLite backup API)
  NOVELS_DB=demo_novels.db python3 -m flask --app app run --debug --port 5001
  ```

### Run the tests

```bash
python3 -m unittest discover -s tests -v
```

The tests never open `novels.db`. Each test builds its own temporary
database from `schema.sql`.

---

## 4. Application features

| Page | Route | What it does |
|---|---|---|
| Library | `GET /` | Lists every novel with genre, progress, rating, status |
| Add | `GET/POST /add` | Form to add a novel |
| Edit | `GET/POST /edit/<id>` | Form to edit a novel |
| Delete | `POST /delete/<id>` | Deletes a novel (with a browser confirm) |
| Report | `GET /report` | Filters by genre, status, and rating range; shows count, average rating, and average progress |

The genre and status dropdowns are loaded from the database
(`load_dropdown_options()` in `app.py`), so a new genre added to the
`genres` table appears in every form without code changes.

**Error responses added in Stage 3** (plain text, no template changes):

| Situation | Response |
|---|---|
| A number field contains text (e.g. `abc`, `nan`, `inf`) | 400 "Invalid input…" |
| A report filter is not a number (e.g. `1 OR 1=1`) | 400 "Invalid filter…" |
| A blank report filter ("All Genres", empty rating box) | Treated as "no filter" (200) |
| The data breaks a database rule (CHECK / FOREIGN KEY) | 400 "Invalid data…" |
| Another user holds the write lock for more than 5 seconds | 503 "The database is busy…" |

SQLite error details are written to the server log, not shown to the user.

---

## 5. SQL injection protection

### Every query uses parameter binding

Every SQL statement in `app.py` uses `?` placeholders. User values are
passed separately in a tuple or list:

```python
# app.py, add_novel()
conn.execute("""
    INSERT INTO novels
    (title, author, total_chapters,
     current_chapter, rating, genre_id, status_id)
    VALUES (?, ?, ?, ?, ?, ?, ?)
""", values)
```

| Route | Statement | User input | How it reaches SQLite |
|---|---|---|---|
| `/add` | INSERT | 7 form fields | 7 `?` placeholders |
| `/edit/<id>` | SELECT, UPDATE | 7 form fields + id | `?` placeholders; id is also limited to integers by Flask's `<int:>` route converter |
| `/delete/<id>` | DELETE | id | `?` + `<int:>` |
| `/report` | SELECT built at runtime | 4 filters | `?` placeholders (see below) |
| `/`, dropdowns | SELECT | none | no user input |

**Why binding prevents injection:** with `?`, SQLite compiles the SQL text
first and receives the values separately, as data. A value can never change
the structure of the statement. A title like `' OR '1'='1` is stored and
compared as exactly that string. The Python documentation says:
*"Always use placeholders instead of string formatting to bind Python values
to SQL statements, to avoid SQL injection attacks"*
([sqlite3 tutorial](https://docs.python.org/3/library/sqlite3.html#tutorial),
[placeholders how-to](https://docs.python.org/3/library/sqlite3.html#how-to-use-placeholders-to-bind-values-in-sql-queries)).

### Dynamic report SQL is still safe

`build_report_query()` in `app.py` builds the report query at runtime
because the filters are optional:

```python
query = """SELECT n.*, g.name AS genre, s.name AS status
           FROM novels n
           JOIN genres g ON n.genre_id = g.genre_id
           JOIN reading_statuses s ON n.status_id = s.status_id
           WHERE 1 = 1"""
params = []
if genre_id is not None:
    query += " AND n.genre_id = ?"      # fixed text written in app.py
    params.append(genre_id)             # user value goes here only
...
query += " ORDER BY n.title"
```

Only **fixed strings written in the source code** are added to the SQL
text. User values only go into `params`. A test (`StaticAuditTests`) parses
`app.py` and fails if any `execute()` call receives an f-string, `+`, `%`,
or `.format()` SQL, or if `query +=` ever adds something other than a
constant string.

### Input validation (defense in depth)

Numbers are converted **before** any SQL runs:

- `parse_novel_form()`: `int()` for chapters, genre, and status;
  `parse_finite_float()` for rating. Invalid input gets a 400.
- `parse_finite_float()` rejects `nan` and `inf`. Before Stage 3, a rating
  of `nan` was silently saved as NULL, and `inf` crashed the request.
- `parse_optional_filter()`: a blank filter means "no filter"; any other
  non-numeric filter gets a 400.

### Injection tests (`tests/test_sql_injection.py`, 13 tests)

- Payloads such as `'); DROP TABLE novels; --` and `' OR '1'='1` in
  title/author are stored literally; all tables still exist; no other row
  changes.
- Payloads in report filters and URL ids are rejected (400 / 404) and
  change nothing.
- `ParameterBindingDemo` (on a test database): building the SQL by string
  concatenation with `' OR '1'='1` returned **all 15 rows**; the same value
  bound with `?` returned **0 rows**.

---

## 6. Indexes

### Definitions (`schema.sql`, also created by `migrate_stage3.py`)

```sql
CREATE INDEX IF NOT EXISTS idx_novels_genre_status_rating
    ON novels (genre_id, status_id, rating);
CREATE INDEX IF NOT EXISTS idx_novels_status ON novels (status_id);
CREATE INDEX IF NOT EXISTS idx_novels_rating ON novels (rating);
```

### Which queries they support

The report page filters `novels` by genre, status, and rating range, joins
to `genres` and `reading_statuses`, and sorts by title. `EXPLAIN QUERY PLAN` was run on the
**exact SQL from `build_report_query()`** for all
8 filter combinations (`python3 explain_report_queries.py`; full output in
`docs/eqp_before.txt` and `docs/eqp_after.txt`). The sample values are
genre 1, status 2, and rating 8.0–10.0.

| Filters | Before indexes | After indexes |
|---|---|---|
| None | `SCAN n` | `SCAN n` (all rows needed) |
| Genre | `SCAN n` | `SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=?)` |
| Status | `SCAN n` | `SEARCH n USING INDEX idx_novels_status (status_id=?)` |
| Rating range | `SCAN n` | `SEARCH n USING INDEX idx_novels_rating (rating>? AND rating<?)` |
| Genre + status | `SCAN n` | `SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=? AND status_id=?)` |
| Genre + rating | `SCAN n` | `SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=?)` |
| Status + rating | `SCAN n` | `SEARCH n USING INDEX idx_novels_status (status_id=?)` |
| Genre + status + rating | `SCAN n` | `SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=? AND status_id=? AND rating>? AND rating<?)` |

Example: the full plan for genre + status + rating, before and after.

```
BEFORE                                         AFTER
SEARCH g USING INTEGER PRIMARY KEY (rowid=?)   SEARCH g USING INTEGER PRIMARY KEY (rowid=?)
SEARCH s USING INTEGER PRIMARY KEY (rowid=?)   SEARCH s USING INTEGER PRIMARY KEY (rowid=?)
SCAN n                                         SEARCH n USING INDEX idx_novels_genre_status_rating
                                                 (genre_id=? AND status_id=? AND rating>? AND rating<?)
USE TEMP B-TREE FOR ORDER BY                   USE TEMP B-TREE FOR ORDER BY
```

Notes on reading the plans:

- `SCAN n` reads every row of `novels`. `SEARCH n USING INDEX` jumps to
  only the matching index entries.
- `genres` and `reading_statuses` are always looked up by primary key.
- SQLite prints a range as `rating>? AND rating<?` even though the query
  uses `>=` and `<=`. A test (`test_indexes_do_not_change_report_results`)
  confirms that all 8 combinations return **exactly the same rows** with
  and without the indexes.

### Why each index exists (and none is redundant)

On a copy of the database, I dropped each index in turn and re-ran the
plans:

| Index | Used for | Without it |
|---|---|---|
| `(genre_id, status_id, rating)` | genre; genre + status; genre + rating; all three | "Genre only" goes back to `SCAN n` |
| `(status_id)` | status; status + rating | "Status only" goes back to `SCAN n` |
| `(rating)` | rating range | "Rating range only" goes back to `SCAN n` |

A separate index on `genre_id` alone would be redundant, because the
composite index already starts with `genre_id`.

### Composite index column order (leftmost prefix rule)

A composite index is sorted by its first column, then by the second within
the first, and so on (like a phone book sorted by last name, then first
name). From the SQLite optimizer docs:
*"The initial columns of the index must be used with the = or IN or IS
operators. The right-most column that is used can employ inequalities."*
([optoverview.html](https://www.sqlite.org/optoverview.html#where_clause_analysis))

What this means for `(genre_id, status_id, rating)`:

- **Genre**, **genre + status**, and **genre + status + rating** use a
  continuous run of columns from the left, so the index search can use all
  of them.
- **Status alone** cannot use the composite index, because it would skip
  the leftmost column. That is why `idx_novels_status` exists.
- **Genre + rating** can only use the genre part. The rating range cannot be
  used in the search because `status_id` sits between the two columns. The
  plan shows exactly this: `(genre_id=?)`.
- **Equality columns first, range column last:** `genre_id = ?` and
  `status_id = ?` narrow the search to one block of the index, and the
  rating range is then a single slice of that block. If `rating` came first,
  a rating range would stop genre and status from being used in the search.

### Why `USE TEMP B-TREE FOR ORDER BY` is still there

Every plan sorts the result in a temporary B-tree, because the indexes are
ordered by genre/status/rating, not by `title`
([eqp.html](https://www.sqlite.org/eqp.html#temporary_sorting_b_trees)).

- An index on `title` could avoid the sort. But SQLite normally uses one
  index per table in this kind of query, so it would have to choose between
  an index for **filtering** and one for **ordering**.
- The filtered results are small, so sorting them is cheap. I did not add a
  fourth index for this.

### Costs of the indexes (measured, not estimated)

- **Storage:** the database file grew from 24,576 bytes to 36,864 bytes,
  which is 3 pages of 4 KiB, one per index (measured with the `dbstat`
  table). At this size, that is the minimum of one page each.
- **Writes:** SQLite's bytecode (`EXPLAIN <statement>`) for the app's own
  statements shows the extra work per write:

  | Statement | Index entries inserted | Index entries deleted |
  |---|---|---|
  | INSERT (add novel) | 3 | 0 |
  | DELETE (delete novel) | 0 | 3 |
  | UPDATE (edit; sets every column) | 3 | 3 |
  | UPDATE of `title` only (for comparison) | 0 | 0 |

  The edit route updates every column, so it maintains all three indexes on
  every edit, even when genre, status, and rating did not change.

- **Speed:** I am **not** claiming any measured speed-up. With 15 rows, a
  timing comparison would just be noise. The evidence here is the change
  from `SCAN` to `SEARCH` in the query plans.
- **Statistics:** `ANALYZE` has not been run, so the planner chooses indexes
  using built-in estimates
  ([lang_analyze.html](https://www.sqlite.org/lang_analyze.html)). With
  statistics on real data, it might choose differently. For example, for
  status + rating it currently picks the status index rather than the
  rating index.

---

## 7. Transactions

### Connection setup (`database.py`)

```python
conn = sqlite3.connect(DATABASE, timeout=BUSY_TIMEOUT_SECONDS,   # 5 s
                       isolation_level=None)
conn.execute("PRAGMA foreign_keys = ON")
```

- `timeout=5`: if another connection holds the write lock, wait up to 5
  seconds before raising `database is locked`
  ([sqlite3.connect](https://docs.python.org/3/library/sqlite3.html#sqlite3.connect),
  [busy_timeout](https://www.sqlite.org/c3ref/busy_timeout.html)).
- `isolation_level=None`: despite its name, this Python setting does **not**
  set an isolation level. It turns off Python's automatic `BEGIN` before
  INSERT/UPDATE/DELETE
  ([transaction control](https://docs.python.org/3/library/sqlite3.html#transaction-control-via-the-isolation-level-attribute)),
  so the app writes every `BEGIN` / `COMMIT` / `ROLLBACK` explicitly and
  they are visible in the code.

### The `transaction()` helper (`database.py`)

```python
@contextmanager
def transaction(conn, mode="DEFERRED"):
    conn.execute(f"BEGIN {mode}")        # mode must be DEFERRED or IMMEDIATE
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
```

Every route uses it together with `contextlib.closing`:

```python
with closing(get_db_connection()) as conn:     # always closes the connection
    with transaction(conn):                    # COMMIT on success, ROLLBACK on error
        conn.execute("INSERT INTO novels ...", values)
```

`with conn:` on a Python `sqlite3` connection does **not** close it
([context manager how-to](https://docs.python.org/3/library/sqlite3.html#how-to-use-the-connection-context-manager)),
which is why `closing()` is used. Database errors are then turned into user
messages by `@app.errorhandler`
([Flask error handling](https://flask.palletsprojects.com/en/stable/errorhandling/)).

### Transaction boundaries per route

A test (`AppTransactionBoundaryTests`) records the exact statements each
route sends and checks these sequences:

| Route | Statements |
|---|---|
| `POST /add` | `BEGIN DEFERRED` → INSERT → `COMMIT` (or `ROLLBACK` on error) → close |
| `POST /delete` | `BEGIN DEFERRED` → DELETE → `COMMIT` → close |
| `POST /edit` | `BEGIN IMMEDIATE` → `SELECT 1` (does the novel exist?) → UPDATE → `COMMIT` → close |
| `POST /edit` (missing id) | `BEGIN IMMEDIATE` → `SELECT 1` → `COMMIT` → close → 404 |
| `GET /report` | `BEGIN DEFERRED` → report SELECT → genres SELECT → statuses SELECT → `COMMIT` → close |
| `GET /add`, `GET /edit` | one read transaction for the form data and dropdowns |
| `GET /` | a single SELECT, which SQLite already runs atomically |

Form input is checked **before** `BEGIN`, so locks are held only for the
SQL statements themselves.

### BEGIN DEFERRED vs. BEGIN IMMEDIATE

From [lang_transaction.html](https://www.sqlite.org/lang_transaction.html):
*"The default transaction behavior is DEFERRED"*, meaning *"the transaction
does not actually start until the database is first accessed."*
*"IMMEDIATE causes the database connection to start a new write
immediately, without waiting for a write statement."*

The edit route is a **read-then-write**: it checks that the novel exists,
then updates it. With `BEGIN DEFERRED`:

1. The transaction reads first and gets a snapshot of the database.
2. Another user commits a change.
3. The UPDATE now needs to upgrade to a write. SQLite cannot do that,
   because the snapshot is out of date, so it fails with `SQLITE_BUSY`.

The test `test_deferred_read_then_write_fails_if_another_writer_committed`
shows this: the upgrade failed with `database is locked` **immediately (0.000 s) even
with a 3-second timeout**, because waiting cannot make an old snapshot
current again. SQLite's isolation page describes the same case and the fix:
*"If the BEGIN IMMEDIATE operation succeeds, then no subsequent operations
in that transaction will ever fail with an SQLITE_BUSY error"*
([isolation.html](https://www.sqlite.org/isolation.html)).

With `BEGIN IMMEDIATE`, the edit takes the write lock **first**. Nobody can
commit between the existence check and the UPDATE, and a competing writer
**waits** (up to the busy timeout) instead of failing halfway through.

**What `BEGIN IMMEDIATE` does *not* do:** it makes competing *writes* happen
one after another, but it cannot know that a form was loaded *before*
someone else saved. See [stale forms](#10-known-limitations).

### Rollback: a successful first statement is undone

`test_first_statement_undone_when_second_fails`:

1. Inside one `transaction()`, an INSERT succeeds; the new row is visible
   inside the transaction.
2. The next UPDATE breaks the `current_chapter <= total_chapters` CHECK.
3. After the automatic `ROLLBACK`, the inserted row is **gone** and the
   table is identical to before.

### The bug this fixed: a failed write locked the database

In Stage 2, a write that broke a CHECK constraint raised an exception
*before* `conn.commit()` / `conn.close()`. The connection was never closed,
so its open transaction kept holding the write lock.
`scripts/lock_bug_probe.py` runs the same requests against the old and new
code, each on a temporary database:

| | Before (tag `before-step3`: the code before the transaction changes) | After |
|---|---|---|
| Invalid write (current 99 > total 10) | HTTP 500 | HTTP 400 |
| Write lock right afterwards | **held** (`database is locked`) | free |
| Next valid write | **HTTP 500 after 5.24 s** | HTTP 302 after 0.00 s |

Two layers each fix this on their own: the explicit `ROLLBACK` in
`transaction()`, and `closing()`, because closing a connection also rolls
back its open transaction.

---

## 8. Isolation, WAL mode, and concurrency

These are three **different** ideas:

| Concept | Question it answers | In this project |
|---|---|---|
| **Isolation level** | What can one transaction see of others' changes? | SQLite gives **SERIALIZABLE** isolation between connections: *"Transactions in SQLite are SERIALIZABLE"* ([isolation.html](https://www.sqlite.org/isolation.html)). There is no per-transaction setting to change, and none is needed. |
| **Transaction mode** (`DEFERRED` / `IMMEDIATE` / `EXCLUSIVE`) | *When* does the transaction take its locks? | DEFERRED for reads and simple writes, IMMEDIATE for read-then-write. *"EXCLUSIVE and IMMEDIATE are the same in WAL mode"* ([lang_transaction.html](https://www.sqlite.org/lang_transaction.html)). |
| **Journal mode** (`DELETE` / `WAL`) | How are changes written to disk, and who blocks whom? | **WAL** (set in `schema.sql` and by `migrate_stage3.py`; stored in the database file) |

### WAL mode

- *"WAL provides more concurrency as readers do not block writers and a
  writer does not block readers"*
  ([wal.html](https://www.sqlite.org/wal.html#overview)).
- *"There can only be one writer at a time"*
  ([wal.html](https://www.sqlite.org/wal.html#concurrency)). A second writer
  waits for the busy timeout, then gets `database is locked`.
- **Snapshots:** a reader *"continues to see an unchanging 'snapshot' of the
  database file as it existed at the moment in time when the read
  transaction started"* ([isolation.html](https://www.sqlite.org/isolation.html)).
  For a `BEGIN DEFERRED` transaction, the read starts at its first SELECT.
- **Persistent:** *"PRAGMA journal_mode=WAL is persistent"*
  ([wal.html](https://www.sqlite.org/wal.html#persistence_of_wal_mode)).
  While the app runs, SQLite keeps two side files, `novels.db-wal` and
  `novels.db-shm`. They are usually removed when the last connection closes.

The original Stage 2 database used the default `delete` journal mode. In
that mode, a writer committing its changes blocks readers.

### The report reads one consistent snapshot

`/report` runs three SELECTs (novels, genres, statuses) inside one
`BEGIN DEFERRED … COMMIT`. In WAL mode, all three see the same committed
state, so the rows, the statistics computed from them, and the dropdown
options always match.

`test_report_uses_one_snapshot_while_another_user_commits` checks this in a
predictable way:

1. A hook runs **between** the report's SELECTs.
2. In that hook, another connection commits a new genre and a new novel.
3. The page shows the old count and neither new item.
4. The next request shows both.

When I removed the transaction on purpose, this test failed.

### What happens with several users at once

These were checked through the real Flask routes (tests and a real-HTTP
run on a demo copy):

| Situation | Result |
|---|---|
| Many users only reading | All proceed in parallel (WAL readers do not block each other or the writer) |
| One user saving while others read | Readers keep working (0.00 s) and do **not** see the uncommitted change |
| Two users saving at the same moment | The second waits for the lock, then runs (writes are serialized) |
| A user holds the write lock for more than 5 s | Other writers get **503** "The database is busy" after 5 s (measured 5.23 s over real HTTP). No details are leaked. |
| A save fails a CHECK / FOREIGN KEY rule | 400, rolled back, the lock is released at once, and the next save works |
| Two threads each add 1 to a counter 50 times, using `BEGIN IMMEDIATE` | Final value **100** (no lost updates) |

The Flask development server handles each request in its own thread, and
every request opens its own connection, so connections are never shared
between threads.

---

## 9. Testing

```bash
python3 -m unittest discover -s tests -v
```

**Actual result** (full output in `docs/test_results.txt`):

```
Mac, project .venv (Python 3.13.18, SQLite 3.54.1, Flask 3.1.3, Flask-WTF 1.3.0):
Ran 72 tests in 1.629s
OK

Server, as the service user (Python 3.13.18, SQLite 3.55.0):
Ran 72 tests in 2.439s
OK
```

The first 60 tests are the Stage 3 suite from before deployment, and they
still pass unchanged. Adding CSRF protection added 10 tests
(`test_csrf.py`), and the backup script added 2 (`test_backup.py`).

| File | Tests | Covers |
|---|---|---|
| `test_app.py` | 13 | CRUD through the routes; report count, average rating, and average progress compared with SQL for 9 filter combinations; ORDER BY title; dropdowns loaded from the DB; `NOVELS_DB` setting |
| `test_sql_injection.py` | 13 | Injection payloads in every input; invalid numbers; blank filters; concatenation vs. binding; static audit of `app.py` |
| `test_indexes.py` | 11 | Index columns and order; expected index for all 8 filter combinations; each index necessary; same results with or without indexes; migration idempotent, preserves every row, backs up, enables WAL; `init_db.py` |
| `test_transactions.py` | 23 | **App tests (14):** exact BEGIN/COMMIT/ROLLBACK/close per route, the lock-bug regression, invalid edits leave the record unchanged, report snapshot, 503 under lock, waiting writer, stale-form behavior, connection settings, integrity checks. **SQLite demonstrations (9):** commit persists, rollback of the first statement, uncommitted and rolled-back data invisible, reader snapshot, writer timeout, 2×50 concurrent increments, DEFERRED-upgrade failure. |
| `test_csrf.py` | 10 | Hidden token in every POST form (not in the GET report form); POST without a token, with a wrong token, or with another session's token → 400 and nothing changes; valid token allows add/edit/delete; GET needs no token; cookie flags; secret key read from a file, too-short key refused, random key in development |
| `test_backup.py` | 2 | Backup includes changes still only in the WAL file; keeps only the newest N backups |

The other test files run with CSRF checking turned off
(`WTF_CSRF_ENABLED = False` in `tests/helpers.py`), so they test the
database logic by itself. `test_csrf.py` turns it back on.

How the tests were made trustworthy:

- **Never touch real data:** every test uses a temporary database built
  from `schema.sql`. The production `novels.db` hash was the same before
  and after every test run.
- **No `sleep()` for ordering:** concurrency tests use separate
  connections with explicit step order, `threading.Event`, or
  `threading.Barrier`.
- **Tests can fail:** in a scratch copy of the code, things were broken on
  purpose (removed the report transaction, removed `ROLLBACK`, used
  DEFERRED for edit). Each break made 2–3 tests fail.
- **Fresh clone:** the repository was cloned into a new folder, `novels.db`
  was deleted, a new virtualenv was set up from `requirements.txt`,
  `init_db.py` was run, and all 60 tests in the suite at that time passed
  (Python 3.9.6, SQLite 3.51.0). The deployment repeated this on the
  server from a Git bundle: 72 tests passed (Section 12).
- **Data preserved:** after all migrations, a hash of every value in all
  three tables matches the hash taken before Stage 3. `integrity_check` is
  `ok` and `foreign_key_check` finds nothing.

Other useful commands:

```bash
python3 explain_report_queries.py               # query plans for all 8 filter combinations
python3 scripts/lock_bug_probe.py .             # locking-bug check on the current code
sqlite3 novels.db "PRAGMA journal_mode; PRAGMA integrity_check; PRAGMA foreign_key_check;"
```

---

## 10. Known limitations

- **Stale forms / lost updates.** If two people open the same edit page, A
  saves, and then B saves from the old form, B's save overwrites A's change
  (last write wins). `BEGIN IMMEDIATE` makes the two saves happen one after
  another but cannot detect that B's form was out of date.
  `test_stale_form_last_write_wins_documented_limitation` shows this. A fix
  would need a version column or a comparison of the original values, which
  is a new feature, so it was not added.
- **One writer at a time.** WAL allows one writer. Under heavy writes, users
  may wait up to 5 s and then see a 503.
- **Same computer only.** *"All processes using a database must be on the
  same host computer; WAL does not work over a network filesystem"*
  ([wal.html](https://www.sqlite.org/wal.html#overview)).
- **SQLite WAL-reset bug.** SQLite's documentation says a rare bug *"is
  likely present in all version of SQLite from 3.7.0 … through 3.51.2"* and
  *"is fixed in version 3.51.3 (2026-03-13) and later"*. It only happens
  when *"two or more database connections … attempt to write or checkpoint
  at the same instant"*, and it *"could, in rare cases, lead to database
  corruption"* ([wal.html](https://www.sqlite.org/wal.html#the_wal_reset_bug)).
  The **deployed server uses SQLite 3.55.0** (Miniforge environment;
  `DEPLOYMENT.md`), so it is not affected. On the development Mac, the
  default `python3` (Miniconda base) still has **3.51.1**, which is
  affected. The project's `.venv` (built from the `cs348_stage3` conda
  environment) has 3.54.1. To be safe locally, run the app with a Python
  whose `sqlite3.sqlite_version` is 3.51.3 or later, and keep backups.
- **No ANALYZE statistics.** Index choices rely on SQLite's default
  estimates.
- **Tiny dataset.** With 15 rows, the evidence for indexes is the query
  plans, not timings.
- **Invalid report filters** return a plain-text 400 page rather than a
  message on the report form.
- **Development server.** `--debug` and the built-in server are for local
  use only: *"Do not run the development server or debugger in a production
  environment"* ([Flask quickstart](https://flask.palletsprojects.com/en/stable/quickstart/#debug-mode)).
  The deployed server uses Gunicorn behind Nginx instead (Section 12).
- **Deployment limitations** (short-lived certificate that relies on
  automatic renewal, one shared Basic Auth account, single VM) are listed
  in `DEPLOYMENT.md` Section 8.
- **Timing assertions.** Two tests check timings (a lock wait of at least
  0.15 s, and an immediate failure under 1 s). An extremely slow machine
  could make them flaky.
- **Backups.** While the app runs, copy the database with
  `sqlite3 novels.db ".backup copy.db"` or `scripts/backup_db.py`, not by
  copying the file, because recent changes may still be in `novels.db-wal`.

---

## 11. AI Usage

AI tools were used in this project as described below. Claude Code
carried out each step only after the student approved it. The
verification is listed in two parts: checks run with Claude Code
(automated) and checks the student performed personally.

### ChatGPT

ChatGPT was used for:

- Stage 2 project planning and database design discussions.
- SQL and Flask implementation guidance.
- Stage 2 demo preparation and the database design document.
- Stage 3 requirement analysis.
- Discussions of index selection and transaction design.
- Reviewing Claude Code's implementation plans and reported results.
- Explaining database concepts.

### Claude Code (Anthropic), used for Stage 3

Claude Code worked in the project folder, step by step. The student
approved each step before the next one started.

- **Code inspection:** read `app.py`, `database.py`, `schema.sql`, the
  templates, and `novels.db`; reported what already met Stage 3 and what
  did not.
- **SQL injection audit:** checked every query, and found that all already
  used parameters. Added comments and 13 injection/validation tests.
- **Input validation:** wrote `parse_novel_form()`,
  `parse_finite_float()`, and `parse_optional_filter()`. This fixed
  crashes on non-numeric input and the silent saving of `nan` ratings.
- **Indexes:** proposed indexes (the student chose to add the status
  index); wrote `explain_report_queries.py`, `migrate_stage3.py`, and
  `init_db.py`; captured before/after query plans; ran the "drop each
  index" check and the storage/bytecode measurements.
- **Transactions and concurrency:** wrote the `transaction()` helper, used
  `BEGIN IMMEDIATE` for edit, added the report snapshot, WAL mode, the busy
  timeout, and the error handlers; found and fixed the "failed write locks
  the database" bug.
- **Automated testing:** wrote the 60 `unittest` tests, the deliberate
  break checks, the fresh-clone check, and a real-HTTP rehearsal on a demo
  copy of the database.
- **Documentation and demo:** wrote this README, `DEMO_GUIDE.md`, and
  `STUDY_GUIDE.md`; checked technical claims against the official SQLite,
  Python, and Flask documentation linked below.
- **Git:** created the local repository and commits; rewrote the history
  to use the student's GitHub noreply address and remove local paths
  (approved by the student) before anything was published. The repository
  (branch `main` and tag `before-step3`) was pushed to
  <https://github.com/JunyongLee-Kyle/CS348-Web-Novel-Reading-Tracker> by
  the student.
- **CSRF protection** (requested by the student for the deployment): added
  Flask-WTF `CSRFProtect`, hidden token fields in the three POST forms
  (no visible change), the secret-key loading, cookie settings, and the
  10 tests in `test_csrf.py`.
- **Deployment assistance** (each phase approved by the student first):
  - Installed the Google Cloud CLI on the Mac (Homebrew; approved). The
    student signed in through the browser.
  - Ran all VM commands over `gcloud compute ssh`:
    - read-only inspection;
    - 1 GB swap file;
    - Miniforge (checksum-verified) and the `cs348_stage3` environment
      with SQLite 3.55.0;
    - service user, read-only code, data copy made with the backup API;
    - Gunicorn/systemd units, Nginx, and the lego certificate client
      (checksum-verified);
    - Let's Encrypt IP certificate (staging test first) with a renewal
      timer;
    - Basic Auth;
    - SSH hardening;
    - daily backups (`scripts/backup_db.py`, 2 tests).
  - Created one firewall rule (443, this VM only) and disabled the unused
    RDP rule.
  - Ran the end-to-end checks in `DEPLOYMENT.md` Section 4, including a
    VM reboot.
  - Wrote `DEPLOYMENT.md` (setup, verification, cleanup), the files in
    `deploy/`, and `docs/deployment/`.
  - Created no new billable resources. The VM and static IP were set up
    by the student beforehand.
  - Claude Code generated the Basic Auth password and the Flask secret
    key **on the VM**. They are stored only there, in root-only files,
    and are not in this repository.

### Automated verification (run with Claude Code)

- **Test suite:** all 72 `unittest` tests pass on the development Mac
  (Python 3.13.18, SQLite 3.54.1) and on the server as the service user
  (SQLite 3.55.0). Output: `docs/test_results.txt`.
- **Tests can fail:** deliberately broken copies of the code (no report
  transaction, no `ROLLBACK`, DEFERRED for edit) each made 2–3 tests fail.
- **Fresh clone:** a new clone with a new virtualenv and a database from
  `init_db.py` passed the full suite at that time (60 tests).
- **Query plans:** `EXPLAIN QUERY PLAN` for all 8 report filter
  combinations before and after the indexes (`docs/eqp_before.txt`,
  `docs/eqp_after.txt`), plus the "drop each index" check. The deployed
  database gives identical plans (`docs/deployment/eqp_server.txt`).
- **Locking bug:** `scripts/lock_bug_probe.py` run against the old
  (`before-step3`) and current code.
- **Data preserved:** a hash of every value in all three tables is
  unchanged after the migration; `integrity_check` is `ok` and
  `foreign_key_check` finds nothing.
- **Deployment:** the end-to-end checks in `DEPLOYMENT.md` Section 4
  (HTTPS, Basic Auth, CSRF, a held write lock, restart, and VM reboot).

### Student verification

Performed personally by the student:

- Read and understood every change (`git log -p`), especially
  `database.py`, the edit route, and the report route.
- Ran the test suite and saw all 72 tests pass.
- Ran `explain_report_queries.py` and compared it with
  `docs/eqp_before.txt`.
- Checked the 15 novels in `sqlite3`.
- Used the app in a browser: add, edit, delete, report filters, and
  invalid input.
- Did the lock demo on a demo copy (another connection holds
  `BEGIN IMMEDIATE`; the report still works; a save shows "busy"; it works
  again after `ROLLBACK`).
- Ran `scripts/lock_bug_probe.py` on the old and new code.
- Read the linked SQLite, Python, and Flask documentation, and can explain
  parameter binding, the leftmost prefix rule, DEFERRED vs. IMMEDIATE,
  SERIALIZABLE isolation vs. WAL, and the stale-form limitation.
- Read `DEPLOYMENT.md` and `deploy/`, and can explain
  Nginx → Gunicorn → Flask → SQLite and why Basic Auth is HTTPS-only.
- Opened the deployed site from a different network: no certificate
  warning, password required, add/edit/delete/report work.
- Confirmed that the forms work and that a POST without a CSRF token is
  rejected with 400.

### Deployment maintenance

- **During grading** (until December 23, 2026, 11:59 PM ET): the
  certificate lasts 160 hours and renews automatically. Its expiry date
  and the renewal timer are checked with the commands in `DEPLOYMENT.md`
  Section 5.
- **After grading:** the cleanup in `DEPLOYMENT.md` Section 7 (delete the
  VM and its disk, release the static IP, remove the firewall rule),
  followed by a check in Billing that charges have stopped.

---

## 12. CSRF protection and deployment

### CSRF protection (Flask-WTF)

The deployed site uses HTTP Basic Auth. Browsers send Basic Auth
credentials automatically, even on a request that another website
triggers (for example, a hidden form that posts to `/delete/3`). So a
logged-in browser alone does not prove the user meant to make a change.

- `CSRFProtect(app)` in `app.py` checks **every POST** (add, edit,
  delete). Each request must carry a `csrf_token` that this site put into
  its own form. Another website cannot read that token, so it cannot
  build a valid request. A missing or wrong token returns **400** "Invalid
  or missing form token…", and nothing is changed.
- Each POST form has one hidden field:
  `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`.
  Nothing visible changed. The report form uses GET and changes nothing,
  so it needs no token.
- The token is tied to the session cookie, which is signed with
  `SECRET_KEY`. On the server the key comes from a root-only file
  (`NOVELS_SECRET_KEY_FILE`, passed in by systemd `LoadCredential`). It is
  never in Git. Locally, a random key is generated each time the app
  starts.
- Over HTTPS, Flask-WTF also checks that the `Referer` is the same site.
  Nginx therefore sends `Referrer-Policy: same-origin` (not
  `no-referrer`).
- Cookie: `HttpOnly`, `SameSite=Lax`, and `Secure` on the server
  (`NOVELS_COOKIE_SECURE=1`).

### Deployment (Google Cloud)

| | |
|---|---|
| URL | <https://35.208.69.28/> (Let's Encrypt certificate for the IP address, so browsers trust it) |
| Login | Basic Auth user `cs348`. The password is given to the TA privately. |
| Stack | Nginx (HTTPS, Basic Auth) → Unix socket → Gunicorn (systemd, user `noveltracker`) → Flask → SQLite 3.55.0 in WAL mode |
| Data | A backup-API copy of the 15 novels in `novels.db` (row-for-row identical) |
| Available until | December 23, 2026, 11:59 PM Eastern |

The Stage 3 behavior was re-checked on the server, over HTTPS:

- Report filters use the indexes (same query plans).
- A held write lock still lets reports load (WAL), and a conflicting save
  returns 503 after the 5 s busy timeout.
- Rejected input returns 400.
- Data survives a service restart and a VM reboot.

`DEPLOYMENT.md` has the exact commands, the security decisions, all
verification results, maintenance commands, and the **cleanup procedure**
(delete the VM and its disk, release the static IP, remove the firewall
rule).

---

## 13. Project files

```
app.py                      Flask routes, input parsing, report query builder, error handlers
database.py                 get_db_connection(), transaction() helper, NOVELS_DB setting
schema.sql                  Tables, constraints, indexes, WAL mode, sample data
init_db.py                  Create a NEW database from schema.sql (never overwrites)
migrate_stage3.py           Upgrade an EXISTING database: backup, indexes, WAL, row check
explain_report_queries.py   EXPLAIN QUERY PLAN for all report filter combinations (read-only)
scripts/lock_bug_probe.py   Before/after check of the locking bug (throwaway database; --source to copy one)
scripts/backup_db.py        Consistent backup with the SQLite backup API (daily on the server)
templates/                  Jinja templates (Stage 2 look; hidden CSRF token added to POST forms)
tests/                      unittest test suite (72 tests)
docs/                       Captured query plans and test output
docs/deployment/            Exact server package list, server query plans
deploy/                     systemd units, Nginx configs, SSH hardening used on the server (no secrets)
novels.db                   Application database (15 novels; Stage 3 migrated)
requirements.txt            Flask, Flask-WTF
DEPLOYMENT.md               Google Cloud deployment: commands, security, verification, cleanup
DEMO_GUIDE.md               Script for the Stage 3 demo video
STUDY_GUIDE.md              Concepts and code explained, with TA questions
```

---

## 14. References

**SQLite**
- Isolation: <https://www.sqlite.org/isolation.html>
- Write-Ahead Logging: <https://www.sqlite.org/wal.html> (WAL-reset bug: <https://www.sqlite.org/wal.html#the_wal_reset_bug>)
- BEGIN / transaction types: <https://www.sqlite.org/lang_transaction.html>
- Busy timeout: <https://www.sqlite.org/c3ref/busy_timeout.html>
- PRAGMAs (`foreign_keys`, `journal_mode`, `busy_timeout`): <https://www.sqlite.org/pragma.html>
- Query optimizer (index column rules): <https://www.sqlite.org/optoverview.html#where_clause_analysis>
- Query planning overview: <https://www.sqlite.org/queryplanner.html>
- EXPLAIN QUERY PLAN: <https://www.sqlite.org/eqp.html>
- CREATE INDEX: <https://www.sqlite.org/lang_createindex.html>
- ANALYZE: <https://www.sqlite.org/lang_analyze.html>
- Release history: <https://www.sqlite.org/chronology.html>

**Python**
- `sqlite3` module: <https://docs.python.org/3/library/sqlite3.html>
  - Placeholders: <https://docs.python.org/3/library/sqlite3.html#how-to-use-placeholders-to-bind-values-in-sql-queries>
  - `connect()` (timeout, isolation_level): <https://docs.python.org/3/library/sqlite3.html#sqlite3.connect>
  - Transaction control: <https://docs.python.org/3/library/sqlite3.html#transaction-control-via-the-isolation-level-attribute>
  - Connection context manager: <https://docs.python.org/3/library/sqlite3.html#how-to-use-the-connection-context-manager>
  - `Connection.backup`: <https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup>
- `contextlib.closing`: <https://docs.python.org/3/library/contextlib.html#contextlib.closing>
- `unittest`: <https://docs.python.org/3/library/unittest.html>

**Flask**
- Installation: <https://flask.palletsprojects.com/en/stable/installation/>
- Quickstart / debug mode: <https://flask.palletsprojects.com/en/stable/quickstart/#debug-mode>
- Handling application errors: <https://flask.palletsprojects.com/en/stable/errorhandling/>
- Testing (test client): <https://flask.palletsprojects.com/en/stable/testing/>
- Using SQLite 3 with Flask: <https://flask.palletsprojects.com/en/stable/patterns/sqlite3/>
- Deploying with Gunicorn: <https://flask.palletsprojects.com/en/stable/deploying/gunicorn/>
- Behind Nginx: <https://flask.palletsprojects.com/en/stable/deploying/nginx/>
- Werkzeug `ProxyFix`: <https://werkzeug.palletsprojects.com/en/stable/middleware/proxy_fix/>
- Flask-WTF CSRF protection: <https://flask-wtf.readthedocs.io/en/latest/csrf/>

**Deployment**
- Let's Encrypt: 6-day and IP address certificates generally available: <https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability/>
- Let's Encrypt profiles / rate limits: <https://letsencrypt.org/docs/profiles/>, <https://letsencrypt.org/docs/rate-limits/>
- lego ACME client: <https://go-acme.github.io/lego/>
- Nginx Basic Auth: <https://nginx.org/en/docs/http/ngx_http_auth_basic_module.html>
- HTTP authentication (MDN): <https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Authentication>
- HSTS and IP addresses: <https://www.rfc-editor.org/rfc/rfc6797#section-8.1>
- Miniforge: <https://github.com/conda-forge/miniforge>
- Ubuntu SQLite WAL-reset fix: <https://launchpad.net/bugs/2171337>
- Google Cloud: SSH in browser <https://cloud.google.com/compute/docs/ssh-in-browser>, firewall rules <https://cloud.google.com/firewall/docs/firewalls>, deleting a VM <https://cloud.google.com/compute/docs/instances/deleting-instance>, static IPs <https://cloud.google.com/vpc/docs/reserve-static-external-ip-address>
