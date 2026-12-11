# Stage 3 Study Guide

Read this before recording. Each section covers one idea: what it means,
where it is in the code, how a test proves it, and short answers to the
questions a TA might ask. All numbers come from real runs (see
`README.md` and `docs/`).

| # | Topic | Main files |
|---|---|---|
| 1 | Parameterized queries | `app.py` |
| 2 | Safe dynamic SQL | `app.py` → `build_report_query()` |
| 3 | Composite indexes and the leftmost prefix rule | `schema.sql`, `migrate_stage3.py` |
| 4 | EXPLAIN QUERY PLAN | `explain_report_queries.py`, `docs/eqp_*.txt` |
| 5 | Index storage and write overhead | (measured; README §6) |
| 6 | Atomicity, commit, and rollback | `database.py` → `transaction()` |
| 7 | BEGIN DEFERRED vs. BEGIN IMMEDIATE | `app.py` → `edit_novel()` |
| 8 | Serializable isolation and WAL snapshots | `app.py` → `report()`, `schema.sql` |
| 9 | Concurrent readers and writers | `database.py`, error handlers in `app.py` |
| 10 | Stale forms and lost updates | `tests/test_transactions.py` |
| 11 | How the tests verify all of this | `tests/` |
| 12 | CSRF protection and the deployment | `app.py` (top), `DEPLOYMENT.md`, `deploy/` |

---

## 1. Parameterized queries

**Idea:** the SQL text has `?` placeholders. The values are sent
**separately**. SQLite compiles the statement first, then binds the
values as plain data. A value can never change what the statement does.

```python
# app.py, add_novel()
conn.execute("""
    INSERT INTO novels
    (title, author, total_chapters,
     current_chapter, rating, genre_id, status_id)
    VALUES (?, ?, ?, ?, ?, ?, ?)
""", values)
```

**The unsafe version, for comparison (never used in the app):**

```python
"SELECT * FROM novels WHERE title = '" + payload + "'"
# payload = ' OR '1'='1   ->   WHERE title = '' OR '1'='1'   -> always true
```

On the test database, this returned **all 15 rows**. The same payload with
`WHERE title = ?` returned **0 rows**
(`ParameterBindingDemo` in `tests/test_sql_injection.py`).

**Validation happens first.** `parse_novel_form()` converts the numbers
(`int`, and `parse_finite_float` for the rating). Bad input gets a 400
before any SQL runs. This is extra safety; it is **not** what stops
injection. Binding is what stops injection.

**TA questions**

- *Why not escape quotes yourself?* Escaping tries to make a value safe
  *inside* the SQL text, which is easy to get wrong. Binding never puts the
  value in the SQL text at all.
- *Can `?` be used for a table or column name?* No, only for values. User
  input never chooses a table or column in this app.
- *What about the title `'); DROP TABLE novels; --`?* It is stored as
  ordinary text. Tested: all tables still exist, and only that one row was
  added.

---

## 2. Safe dynamic SQL

**Idea:** the report needs a different `WHERE` clause depending on which
filters are used. Only **constant strings written in the code** are added
to the SQL. User values only go into `params`.

```python
# app.py, build_report_query()
query = """
    SELECT n.*, g.name AS genre, s.name AS status
    FROM novels n
    JOIN genres g ON n.genre_id = g.genre_id
    JOIN reading_statuses s ON n.status_id = s.status_id
    WHERE 1 = 1
"""
params = []
if genre_id is not None:
    query += " AND n.genre_id = ?"     # constant text
    params.append(genre_id)            # user value -> bound
...
query += " ORDER BY n.title"
return query, params
```

- `WHERE 1 = 1` is always true. It just lets every filter start with
  `AND`.
- Filters are parsed by `parse_optional_filter()`. Blank means no filter;
  anything that is not a number (for example `1 OR 1=1`) gets a 400.

**Test:** `StaticAuditTests` reads `app.py` as Python code (with the `ast`
module). It fails if any `execute()` call receives an f-string or SQL built
with `+`, `%`, or `.format()`, or if `query +=` adds anything that is not a
constant string.

**TA question:** *"Isn't `+=` on SQL dangerous?"* Only if user text is
added. Here only constants are added, and a test checks this.

---

## 3. Composite indexes and the leftmost prefix rule

```sql
-- schema.sql
CREATE INDEX IF NOT EXISTS idx_novels_genre_status_rating
    ON novels (genre_id, status_id, rating);
CREATE INDEX IF NOT EXISTS idx_novels_status ON novels (status_id);
CREATE INDEX IF NOT EXISTS idx_novels_rating ON novels (rating);
```

**Picture the composite index as a sorted list** of
`(genre_id, status_id, rating, rowid)`:

```
(1, 1, NULL, 15)
(1, 2, 8.1, 16)  (1, 2, 9.0, 3)  (1, 2, 9.5, 7)  (1, 2, 9.5, 10)  (1, 2, 9.8, 2)
(1, 3, 8.7, 8)   (1, 3, 8.9, 14) (1, 3, 9.2, 9)
...
```

- **Genre = 1** is one continuous block, so the index can be used.
- **Genre = 1 AND status = 2** is a smaller continuous block inside it.
- **Genre = 1 AND status = 2 AND rating 8–10** is one slice inside that
  block, found with a single search.
- **Status = 2 alone** is spread across every genre block, not continuous.
  The composite index can't be used, so `idx_novels_status` is needed.
- **Genre = 1 AND rating 8–10** uses only the genre block. Inside that
  block, rows are ordered by status first, so the rating range is not one
  slice.

**The rule** ([SQLite optimizer docs](https://www.sqlite.org/optoverview.html#where_clause_analysis)):
*"The initial columns of the index must be used with the = or IN or IS
operators. The right-most column that is used can employ inequalities."*

This is why the **equality columns (genre, status) come first and the
range column (rating) comes last.**

**Why each index is needed:** dropping any one of them made one filter go
back to a full scan (`SCAN n`): genre only, status only, or rating range
only. An index on `genre_id` alone would be redundant, because the
composite index already starts with genre.

---

## 4. EXPLAIN QUERY PLAN

```bash
python3 explain_report_queries.py            # or: ... demo_novels.db
```

The script calls `build_report_query()`, so it explains the **exact** SQL
the report runs, joins and ORDER BY included, for all 8 filter
combinations. It opens the database **read-only**.

| Plan line | Meaning |
|---|---|
| `SCAN n` | Read every row of `novels` |
| `SEARCH n USING INDEX idx (genre_id=? AND status_id=?)` | Jump into the index using those columns |
| `SEARCH g USING INTEGER PRIMARY KEY (rowid=?)` | Look up one genre by its primary key (for the JOIN) |
| `USE TEMP B-TREE FOR ORDER BY` | Sort the result in a temporary structure |

Before the indexes, all 8 combinations used `SCAN n`. After:

- No filter: `SCAN n`. This is correct, because every row is needed.
- Genre, genre + status, genre + rating, and all three: the composite index.
- Status, status + rating: `idx_novels_status`.
- Rating range: `idx_novels_rating`.

Two things to point out:

- **Range display:** SQLite prints the range as `rating>? AND rating<?`
  even though the SQL says `>=` and `<=`. A test confirms the results are
  identical with and without the indexes.
- **Sorting:** `USE TEMP B-TREE FOR ORDER BY` stays, because no index is
  ordered by `title`.

**TA question:** *"Why did the planner pick the status index for
status + rating?"* It can normally use only one index for `novels` here,
and without `ANALYZE` statistics it relies on built-in estimates that favor
an equality match. With statistics on real data, the choice could differ.

---

## 5. Index storage and write overhead

What was measured:

- **Storage:** the file grew from 24,576 bytes to 36,864 bytes, which is
  3 × 4 KiB pages, one per index.
- **Writes:** counted from the index-maintenance steps in SQLite's bytecode
  (`EXPLAIN <statement>`):

  | Statement | Extra index work |
  |---|---|
  | INSERT (add) | 3 index inserts |
  | DELETE | 3 index deletes |
  | UPDATE (edit sets all columns) | 3 deletes + 3 inserts |
  | UPDATE of title only | none |

**Trade-off:** indexes make filtering faster for large tables, but every
write must also update every index, and each index takes space.

**No speed claim:** with 15 rows, timing would be noise. The evidence is
`SCAN` → `SEARCH` in the query plans.

---

## 6. Atomicity, commit, and rollback

**Atomicity:** all statements in a transaction take effect together, or
none of them do.

```python
# database.py
@contextmanager
def transaction(conn, mode="DEFERRED"):
    if mode not in TRANSACTION_MODES:            # only DEFERRED / IMMEDIATE
        raise ValueError(f"unsupported transaction mode: {mode}")
    conn.execute(f"BEGIN {mode}")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
```

```python
# every route
with closing(get_db_connection()) as conn:   # always closes the connection
    with transaction(conn):                  # COMMIT or ROLLBACK
        ...
```

- **`isolation_level=None`** in `get_db_connection()`: Python does **not**
  start transactions automatically, so every BEGIN, COMMIT, and ROLLBACK is
  in our code. (The name is misleading: it is not SQLite's isolation level.)
- **`closing()`**: Python's `with conn:` commits or rolls back, but does
  **not** close the connection. `closing()` does.

**Test:** `test_first_statement_undone_when_second_fails`.

1. INSERT a novel. It succeeds and is visible inside the transaction.
2. UPDATE another novel so that `current_chapter > total_chapters`. The
   CHECK constraint fails.
3. ROLLBACK runs. The inserted novel is gone, and the table is identical
   to before.

**The bug this fixed:**

- In Stage 2, a CHECK failure raised an exception *before* `commit()` and
  `close()`. The connection stayed open and kept its write lock.
- Old code: the next valid save got 500 after about 5 s.
- New code: 400, the lock is free, and the next save works at once
  (`scripts/lock_bug_probe.py`).

**Errors shown to the user** (`app.py`):

- `sqlite3.IntegrityError` → 400 "Invalid data…"
- `database is locked` → 503 "The database is busy…"
- SQLite's details only go to the server log.

---

## 7. BEGIN DEFERRED vs. BEGIN IMMEDIATE

| | DEFERRED (default) | IMMEDIATE |
|---|---|---|
| When is the write lock taken? | At the first write statement | At `BEGIN` |
| Used in | add, delete, all reads | edit (read-then-write) |

```python
# app.py, edit_novel() POST
with closing(get_db_connection()) as conn:
    with transaction(conn, "IMMEDIATE"):
        exists = conn.execute(
            "SELECT 1 FROM novels WHERE novel_id = ?", (novel_id,)
        ).fetchone()
        if exists is not None:
            conn.execute("UPDATE novels SET ... WHERE novel_id = ?",
                         values + (novel_id,))
if exists is None:
    return "Novel not found", 404
```

**Why IMMEDIATE for edit.** With DEFERRED:

1. My transaction reads first and gets a snapshot.
2. Another user commits a change.
3. My UPDATE must upgrade to a write, but my snapshot is out of date.
4. SQLite returns `database is locked` (SQLITE_BUSY) **immediately**.
   Measured: 0.000 s even with a 3 s timeout, because waiting can't refresh
   an old snapshot.

With IMMEDIATE, I hold the write lock before reading. Nobody can change
the row between my check and my UPDATE, and another writer **waits**
instead.

**Why not IMMEDIATE everywhere?**

- Add and delete are single statements, with no earlier read that could
  become out of date.
- Reads don't need the write lock at all, and taking it would block other
  writers for no reason.

**Test:** `test_deferred_read_then_write_fails_if_another_writer_committed`
shows the DEFERRED failure and the IMMEDIATE success.
`test_edit_uses_begin_immediate_for_read_then_write` checks the edit
route's exact statements.

---

## 8. Serializable isolation and WAL snapshots

**Keep three ideas separate:**

| | What it decides | Here |
|---|---|---|
| Isolation level | What a transaction can see of others' changes | SQLite: always **SERIALIZABLE** between connections |
| Transaction mode | When locks are taken | DEFERRED / IMMEDIATE (EXCLUSIVE is the same as IMMEDIATE in WAL) |
| Journal mode | How changes reach the file, and who blocks whom | **WAL** (`PRAGMA journal_mode = WAL`; stored in the file) |

**SERIALIZABLE:** the result is as if transactions ran one at a time. There
are no dirty reads, no non-repeatable reads, and no phantoms between
connections. SQLite has no "READ COMMITTED" setting to choose.

**WAL snapshot:**

- A read transaction sees the database as it was when its first read began.
- That view stays the same until COMMIT, even if others commit meanwhile.
- New changes go to `novels.db-wal`, so readers keep reading the old
  version.

```python
# app.py, report()
with transaction(conn):                          # BEGIN DEFERRED
    novels = conn.execute(query, params).fetchall()   # snapshot starts here
    genres, statuses = load_dropdown_options(conn)    # same snapshot
```

So the rows, the statistics computed from them, and the dropdowns always
match.

**Test:** `test_report_uses_one_snapshot_while_another_user_commits`.

1. Another connection commits a new genre and novel **between** the
   report's SELECTs.
2. The page doesn't show them.
3. The next request does.

When I removed the transaction on purpose, this test failed.

---

## 9. Concurrent readers and writers

| Situation | What happens | Shown by |
|---|---|---|
| Many readers | All run in parallel | WAL |
| Readers while one user writes | Readers continue (0.00 s) and see only committed data | `test_reads_continue_while_writer_holds_lock_and_writes_get_503`, live demo |
| Two writers | Only one at a time. The second waits up to the busy timeout (5 s) | `test_waiting_edit_runs_after_other_writer_commits` |
| A writer waits more than 5 s | 503 "The database is busy" (real HTTP: 5.23 s) | same test, live demo |
| Two threads × 50 increments under IMMEDIATE | Final value 100, no lost updates | `test_concurrent_read_modify_write_with_begin_immediate_loses_nothing` |

- **Busy timeout:** `sqlite3.connect(..., timeout=5.0)` makes SQLite retry
  for up to 5 s instead of failing at once.
- **Separate connections:** each request opens its own connection, so the
  Flask dev server's threads never share one.
- **Limits:** WAL needs all users on the same machine (it does not work
  over a network filesystem), and allows only one writer at a time.

---

## 10. Stale forms and lost updates

**The scenario:**

1. Users A and B both open `/edit/1`. Their forms contain the same values.
2. A changes the rating and saves.
3. B, still using the old form, changes only the title and saves.
4. B's form still holds the old rating, so **A's change is lost**.

**Why BEGIN IMMEDIATE doesn't stop this:** the two saves are separate,
correctly serialized transactions. The problem is that B's values were read
in an *earlier request*, outside any transaction. The database can't know
they are out of date.

**How it could be fixed (not implemented, because it would be a new
feature):** add a `version` column. The form sends the version it loaded,
and the save runs
`UPDATE ... SET ..., version = version + 1 WHERE novel_id = ? AND version = ?`.
If 0 rows change, tell the user that someone else edited the novel. This is
called optimistic concurrency control.

**Test:** `test_stale_form_last_write_wins_documented_limitation` shows
the current behavior: the final title is B's, and A's rating is lost.

---

## 11. How the automated tests verify this

```bash
source .venv/bin/activate                      # the .venv has Flask-WTF
python3 -m unittest discover -s tests -v       # 72 tests, OK
```

- **Never the real database:** `tests/helpers.py` builds a fresh temporary
  database from `schema.sql` for every test, and points
  `database.DATABASE` at it.
- **App tests vs. SQLite demonstrations:** in `test_transactions.py`,
  `App…Tests` go through the real Flask routes. `SQLite…Demo` classes use
  raw connections to show SQLite's own behavior.
- **Recording connection:** `RecordingConnection` wraps the app's
  connection and records every statement. Tests then check exact sequences
  such as `BEGIN IMMEDIATE, SELECT, UPDATE, COMMIT, CLOSE`. It can also run
  code at an exact moment inside a request, which is how the snapshot test
  commits *between* two SELECTs.
- **Deterministic concurrency:** tests run steps in an explicit order on
  separate connections, or use `threading.Event` / `threading.Barrier`.
  No test uses `sleep()` for ordering.
- **Tests that can fail:** in a scratch copy, I removed the report
  transaction, removed ROLLBACK, and changed edit to DEFERRED. Each change
  made 2–3 tests fail.

| File | Tests | Verifies |
|---|---|---|
| `test_app.py` | 13 | CRUD, report statistics vs. SQL, ORDER BY, dropdowns, `NOVELS_DB` |
| `test_sql_injection.py` | 13 | Payloads, validation, binding demo, static audit |
| `test_indexes.py` | 11 | Index columns, plan per filter, each index needed, same results, migration, `init_db` |
| `test_transactions.py` | 23 | Transaction boundaries, rollback, lock-bug regression, snapshots, writer waits and 503, stale forms, integrity |
| `test_csrf.py` | 10 | Token in POST forms, missing/wrong/foreign token → 400 with no change, valid token works, cookie flags, secret-key loading |
| `test_backup.py` | 2 | Backup includes WAL-only changes; retention |

---

## 12. CSRF protection and the deployment

**CSRF (cross-site request forgery):**
- *The risk:* another website makes your browser send a POST to this app,
  for example to `/delete/3`. With HTTP Basic Auth, the browser adds the
  password automatically, so the server cannot tell the request was
  forged.
- *The defense* (Flask-WTF `CSRFProtect`, `app.py`): each POST form has a
  hidden random `csrf_token`. The token is tied to the user's signed
  session cookie. A POST without the right token gets **400**, before the
  route runs, so the database is never touched.
- *Why another site can't get the token:* the same-origin policy stops
  other sites from reading this site's pages.
- *What needs a token:* POST only (add, edit, delete). GET requests,
  including the report, never change data.

**The deployment (`DEPLOYMENT.md`):**

```
Browser ─HTTPS─▶ Nginx (TLS, Basic Auth) ─Unix socket─▶ Gunicorn ─▶ Flask ─▶ SQLite 3.55.0 (WAL)
```

- **Why Gunicorn and not `flask run`:** the built-in server is for
  development only. Gunicorn runs 2 worker processes, so several requests
  can be handled at once.
- **Why WAL still matters on the server:** each worker opens its own
  connection, which is exactly the multi-connection case from topics 8–9.
  The live test on the server gave the same results as locally: reads
  during a held write lock return 200 in 0.13 s, and the save returns 503
  after 5 s.
- **Why SQLite 3.55.0:** WAL with several connections is exactly the case
  where the WAL-reset bug (versions up to 3.51.2) can happen. The server
  uses a separate Miniforge Python so it gets a fixed SQLite without
  touching Ubuntu's own Python.
- **Why the password is safe:** Basic Auth is only configured on port 443
  (HTTPS). Port 80 only redirects, so the password never travels
  unencrypted.

**TA question: "What happens if the certificate expires?"**
- It lasts 6 days, and a systemd timer renews it automatically about
  halfway through. A forced renewal was tested during deployment: Nginx
  reloaded and served the new certificate (`DEPLOYMENT.md`).
- If renewal kept failing, browsers would show a warning after expiry.
  The renewal log is in `journalctl -u lego-renew`.

---

## Quick self-check

Answer these out loud, without notes:

1. Why does `?` prevent injection, even in the dynamic report query?
2. Why is `rating` the *last* column of the composite index?
3. Why can't "status only" use the composite index?
4. What do `SCAN n` and `USE TEMP B-TREE FOR ORDER BY` mean?
5. What does an extra index cost on INSERT, DELETE, and UPDATE?
6. What exactly gets rolled back when the second statement fails?
7. Why does edit use IMMEDIATE but add uses DEFERRED?
8. Isolation level vs. transaction mode vs. journal mode: what is each?
9. What does a reader see while another user's change is uncommitted?
   And after the commit?
10. Why doesn't BEGIN IMMEDIATE prevent the stale-form lost update?
11. Why does Basic Auth make CSRF protection necessary, and why can't
    another site get the token?
