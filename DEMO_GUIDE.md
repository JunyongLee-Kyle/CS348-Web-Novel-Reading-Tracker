# Stage 3 Demo Guide (target: about 9 min 15 s; limit 5–10 min)

This guide gives the exact order, timestamps, what to show, commands to run,
the expected output (taken from real runs), and a speaking script.

**Safety rule:** every demonstration uses the demo database
**`demo_novels.db`**, a copy made with SQLite's backup API. Your real
`novels.db` (15 novels) is only read twice: to make the copy before
recording, and for the final check after cleanup.

| Demo step | Database it uses |
|---|---|
| Browser (app), injection demo, WAL lock demo | `demo_novels.db` (`NOVELS_DB=demo_novels.db`, `sqlite3 demo_novels.db`) |
| `explain_report_queries.py` | `demo_novels.db`, opened read-only |
| `scripts/lock_bug_probe.py` (old and new code) | a throwaway temporary copy of `demo_novels.db` (`--source`); the demo file itself is only read |
| `unittest` runs | their own temporary databases built from `schema.sql` |
| Deployed site (optional segment 6) | the server's database, **read only** in the demo (no add/edit/delete on the server) |

**Python to use:** the project's `.venv` (it has Flask-WTF). Your default
`python3` (Miniconda base) does not have Flask-WTF, so `app.py` would not
import there. Run `source .venv/bin/activate` in Terminals 1 and 2. After
that, `python3` means the `.venv` Python.

- If `.venv` is missing, create it once:
  `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

---

## Before you press record (about 5 minutes, not recorded)

### 1. Prepare the terminals

**Terminal 1: the app (runs on the demo copy).**

```bash
cd <your project folder>
git status                                   # should be clean
source .venv/bin/activate
rm -f demo_novels.db demo_novels.db-wal demo_novels.db-shm
sqlite3 novels.db ".backup demo_novels.db"   # safe copy of the real data
NOVELS_DB=demo_novels.db python3 -m flask --app app run --debug --port 5001
```

Expected: `* Running on http://127.0.0.1:5001`.

- Use port **5001**. On this Mac, port 5000 is taken by AirPlay Receiver.

**Terminal 2: commands you run during the demo.**

```bash
cd <your project folder>
source .venv/bin/activate
git worktree add /tmp/before_step3 before-step3   # old code (tag), for the bug demo
clear
```

**Terminal 3: a "second user" connection for the lock demo.**

```bash
cd <your project folder>
sqlite3 demo_novels.db
```

Leave it at the `sqlite>` prompt.

### 2. Prepare the editor and browser

- **Editor tabs**, in this order: `app.py`, `database.py`, `schema.sql`,
  `docs/eqp_before.txt`.
  - Turn on line numbers.
  - Use a font size that is readable on video.
- **Browser:** <http://127.0.0.1:5001>.
- **Second browser tab (for segment 6):** <https://35.208.69.28/>.
  - Log in **before** recording (user `cs348`; the password is on the VM:
    `sudo cat /etc/novel-tracker/basic_auth_password`), so no password
    appears on video.
  - Check that the padlock shows no warning.

### 3. Rehearsal check

- Run `python3 -m unittest discover -s tests` once in Terminal 2.
  Expected: `Ran 72 tests … OK`.
- Then `clear`.

### Line numbers to jump to

| What | Where |
|---|---|
| CSRF setup (`CSRFProtect`, secret key) | `app.py:15–52` |
| `parse_finite_float` | `app.py:55` |
| `parse_optional_filter` | `app.py:67` |
| `parse_novel_form` | `app.py:78` |
| `build_report_query` | `app.py:98` |
| Error handlers | `app.py:139–159` |
| `add_novel` (INSERT) | `app.py:204` |
| `edit_novel` (BEGIN IMMEDIATE) | `app.py:235`, transaction at line 247 |
| `report` (one read transaction) | `app.py:305`, transaction at line 324 |
| `get_db_connection` | `database.py:21` |
| `transaction()` | `database.py:42` |
| Index definitions | `schema.sql`, the "Stage 3 indexes" section |
| WAL setting | `schema.sql`, near the top |

---

## Timeline overview

| Time | Section |
|---|---|
| 0:00–0:40 | 1. Introduction and app overview |
| 0:40–2:20 | 2. SQL injection protection |
| 2:20–4:20 | 3. Indexes |
| 4:20–7:30 | 4. Transactions, concurrency, isolation |
| 7:30–8:30 | 5. Testing and AI usage |
| 8:30–9:00 | 6. Deployment and CSRF (optional; cut it if you are over time) |
| 9:00–9:15 | 7. Closing |

---

## 1. Introduction (0:00–0:40)

**Show:** the browser.

1. Library page.
2. Click **View Reading Report**.
3. Choose Genre = Fantasy and Status = Reading.
4. Click **Generate Report**.

**Expected** (your current data): `Total Novels: 5`, `Average Rating: 9.18`.

> "Hi, I'm Junyong Lee, and this is my CS348 Stage 3 demo. My project is a
> Web Novel Reading Tracker built with Flask and SQLite. It has three
> tables: novels, genres, and reading statuses. In Stage 2, I built add,
> edit, and delete, and a report page that filters by genre, status, and
> rating range. In Stage 3, I kept the same features and UI and added
> protection against SQL injection, indexes for the report, and proper
> transaction and concurrency handling. Right now the app is running on a
> backup copy of my database, so nothing I do in this demo changes my real
> data."

---

## 2. SQL injection protection (0:40–2:20)

### 2a. Parameterized queries (0:40–1:10)

**Show:** `app.py`, `add_novel` (line 161) and the INSERT with seven `?`.

> "Every SQL statement in my app uses question-mark placeholders. Here in
> add_novel, the INSERT has seven placeholders, and the user's values are
> passed separately as a tuple. SQLite compiles the SQL first and then
> receives the values as pure data, so a value can never change the
> structure of the query. Before any SQL runs, parse_novel_form converts
> the number fields with int and float, and rejects NaN and infinity. In
> Stage 2, a rating of 'nan' was silently saved as NULL."

### 2b. Safe dynamic SQL (1:10–1:40)

**Show:** `build_report_query` (line 55).

> "The report query is built at runtime, because every filter is optional.
> But the only things I add to the SQL text are fixed strings written in
> my code, like 'AND n.genre_id = ?'. User values only go into the params
> list. So even dynamic SQL stays parameterized. One of my tests parses
> app.py and fails if any execute call gets an f-string or concatenated
> SQL."

### 2c. Live demo (1:40–2:05)

**In the browser:**

1. Open `http://127.0.0.1:5001/report?genre_id=1 OR 1=1`.
   **Expected:** `Invalid filter: genre, status, and ratings must be numbers.` (HTTP 400)
2. Go to **Add Novel**, enter:
   - Title: `'); DROP TABLE novels; --`
   - Total 10, Current 1
   - Click **Add Novel**.

   **Expected:** you are sent back to the library. The title is shown as
   plain text in the last row, and all other novels are still there.

> "If I put SQL into a report filter, the app rejects it with a 400 because
> it isn't a number. If I add a novel whose title is a DROP TABLE
> statement, it's simply stored as text. The table is still there."

### 2d. Tests (2:05–2:20)

**Terminal 2:**

```bash
python3 -m unittest discover -s tests -p "test_sql_injection.py"
```

**Expected:**

```
Ran 13 tests in 0.0xs
OK
```

> "These 13 tests send injection payloads through every input, on a
> temporary database. One test shows the difference directly: if I glue
> ' OR '1'='1 into the SQL string, the query returns all 15 rows, but with
> a bound parameter it returns zero rows."

---

## 3. Indexes (2:20–4:20)

### 3a. Definitions (2:20–2:45)

**Show:** `schema.sql`, the "Stage 3 indexes" section.

> "I added three indexes, designed for the report filters. A composite
> index on genre_id, status_id, and rating; an index on status_id; and an
> index on rating. They're in schema.sql for new databases, and
> migrate_stage3.py adds them to an existing database. That script makes a
> backup first, and checks that every row is unchanged."

### 3b. Before and after (2:45–3:30)

**Terminal 2:**

```bash
grep -A6 "Genre + status + rating" docs/eqp_before.txt
python3 explain_report_queries.py demo_novels.db | grep -E "^== |SEARCH n|SCAN n"
```

**Expected:** before, the novels table is scanned:

```
== Genre + status + rating
   ...
   SCAN n
   USE TEMP B-TREE FOR ORDER BY
```

After (actual output):

```
== No filters              SCAN n
== Genre only              SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=?)
== Status only             SEARCH n USING INDEX idx_novels_status (status_id=?)
== Rating range only       SEARCH n USING INDEX idx_novels_rating (rating>? AND rating<?)
== Genre + status          SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=? AND status_id=?)
== Genre + rating          SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=?)
== Status + rating         SEARCH n USING INDEX idx_novels_status (status_id=?)
== Genre + status + rating SEARCH n USING INDEX idx_novels_genre_status_rating (genre_id=? AND status_id=? AND rating>? AND rating<?)
```

(The real output prints each plan on its own lines. This is the
`grep`-filtered view.)

> "This script runs EXPLAIN QUERY PLAN on the exact SQL that the report
> page uses, including the joins and the ORDER BY, for all eight filter
> combinations. Before the indexes, every query did SCAN n, a full scan of
> the novels table. Now every filtered query does SEARCH using an index.
> With no filters, it still scans, which is correct, because we need every
> row."

### 3c. Leftmost prefix rule (3:30–4:00)

**Point at:** the "Genre + rating" and "Status only" lines.

> "The composite index follows the leftmost prefix rule. It's sorted by
> genre, then status, then rating, like a phone book sorted by last name,
> then first name. Equality columns go first and the range column, rating,
> goes last, so genre plus status plus rating can all be used in one search.
> But status alone can't use this index, because that would skip the first
> column. That's why I have a separate status index. And for genre plus
> rating, only the genre part is used, because status sits in between. You
> can see that in the plan: it only says genre_id equals. I also dropped
> each index one at a time on a copy, and each one was the only index
> avoiding a full scan for at least one filter, so none is redundant."

### 3d. Costs (4:00–4:20)

> "Indexes aren't free. The database file grew from 24 KB to 36 KB, one 4 KB
> page per index. SQLite's bytecode shows every INSERT and DELETE now
> updates three extra B-trees, and my edit route updates every column, so
> it maintains all three indexes on every edit. Every plan still sorts by
> title in a temporary B-tree, because no index is ordered by title. And
> with only 15 rows, I'm not claiming any speed-up from timings. My
> evidence is the change from SCAN to SEARCH."

---

## 4. Transactions, concurrency, isolation (4:20–7:30)

### 4a. The transaction helper (4:20–4:55)

**Show:** `database.py`, `get_db_connection` (line 21) and `transaction()`
(line 42). Then `app.py` `add_novel`, the `with closing(...)` /
`with transaction(conn):` lines.

> "Every connection has a five-second busy timeout and foreign keys turned
> on. isolation_level None means Python never starts transactions behind
> my back, so every BEGIN and COMMIT is visible in my code. My transaction
> helper runs BEGIN, then COMMIT if the block succeeds, or ROLLBACK if
> anything raises. Every route also uses closing, so the connection is
> always closed, even on an error. A test checks that a successful INSERT
> is undone when a later statement in the same transaction fails."

### 4b. BEGIN IMMEDIATE in edit (4:55–5:35)

**Show:** `edit_novel`, line 204.

> "Editing is a read-then-write: first I check the novel exists, then I
> update it. Here I use BEGIN IMMEDIATE instead of the default DEFERRED.
> With DEFERRED, the transaction reads first and gets a snapshot. If
> another user commits before my UPDATE, SQLite can't upgrade my old
> snapshot to a write. A test in my suite shows it fails with 'database is locked'
> immediately, even with a three-second timeout. BEGIN IMMEDIATE takes the
> write lock up front, so nobody can change the row between my check and my
> update, and a second writer waits instead of failing halfway through."

### 4c. The locking bug, before and after (5:35–6:15)

**Terminal 2:**

```bash
python3 scripts/lock_bug_probe.py /tmp/before_step3 --source demo_novels.db
python3 scripts/lock_bug_probe.py . --source demo_novels.db
```

**Expected** (the first command takes about 5 seconds):

```
Project: /tmp/before_step3
Database: temporary copy of demo_novels.db
1. Invalid write (current 99 > total 10): HTTP 500
2. Write lock right after the failed write: HELD by another connection (database is locked)
3. Next VALID write: HTTP 500 after 5.20s           <- about 5 s; exact value varies
4. Valid row saved: 0

Project: <your project folder>
Database: temporary copy of demo_novels.db
1. Invalid write (current 99 > total 10): HTTP 400
2. Write lock right after the failed write: FREE
3. Next VALID write: HTTP 302 after 0.00s
4. Valid row saved: 1
```

> "While testing, I found a real bug in my Stage 2 code. If a save broke a
> CHECK constraint, like current chapter bigger than total chapters, the
> exception skipped commit and close. The open transaction kept holding
> the write lock, so the next valid save waited five seconds and failed.
> This script runs the same requests on the old code and the new code,
> each on a throwaway copy of my demo database. Now the bad save returns a 400, it's
> rolled back, and the next save works right away."

### 4d. WAL: a reader and a writer at the same time (6:15–7:00)

**Terminal 3** (the `sqlite>` prompt):

```sql
BEGIN IMMEDIATE;
UPDATE novels SET title = 'Uncommitted Title' WHERE novel_id = 1;
```

**Browser:**

1. Open the **Report** page.
   **Expected:** it loads at once and shows "Solo Leveling", not
   "Uncommitted Title".
2. Go to the library, click **Edit** on any novel, and click **Save
   Changes**.
   **Expected:** after about 5 seconds: `The database is busy. Please try
   again in a moment.`

**Terminal 3:**

```sql
ROLLBACK;
```

**Browser:** go back and click **Save Changes** again.
**Expected:** you are sent back to the library.

- If the page shows the old form, press Back once more.

> "My database uses WAL journal mode. Here, a second connection is holding
> the write lock with an uncommitted change. The report still loads
> instantly, because in WAL mode readers don't block the writer and the
> writer doesn't block readers. And it shows the old title, because
> uncommitted changes are never visible to other connections. But WAL
> still allows only one writer, so my save waits for the five-second busy
> timeout and then gets a friendly 503 message, with no database details.
> After I roll back, saving works again."

### 4e. Isolation and the report snapshot (7:00–7:20)

**Show:** `report()`, line 281.

> "It's important to separate three ideas. The isolation level is what a
> transaction can see. SQLite's is always SERIALIZABLE between connections.
> DEFERRED and IMMEDIATE are transaction modes, which decide when the locks
> are taken. WAL is a journal mode, which decides who blocks whom. In WAL,
> each read transaction sees one snapshot. My report runs its three
> SELECTs in one read transaction, so the rows, the statistics, and the
> dropdowns always come from the same moment. I have a test that commits a
> new genre and novel between the report's SELECTs, and the page doesn't
> show them until the next request."

### 4f. The stale-form limitation (7:20–7:30)

> "One limitation: BEGIN IMMEDIATE makes two saves happen one after
> another, but if two people opened the same edit form, the second save
> still overwrites the first. That's an application-level lost update. A
> test documents it. Fixing it would need a version column, which would be
> a new feature."

---

## 5. Testing and AI usage (7:30–8:30)

### 5a. The full test run (7:30–7:50)

**Terminal 2:**

```bash
python3 -m unittest discover -s tests
```

**Expected:**

```
........................................................................
----------------------------------------------------------------------
Ran 72 tests in 1.6s
OK
```

> "Here's the full suite: 72 tests, covering CRUD, report statistics,
> dropdowns, injection, index usage, rollback, snapshots, concurrent
> writers, and CSRF protection. Every test uses a temporary database built from schema.sql, and
> the concurrency tests use separate connections with events and barriers
> instead of sleeps. I also broke the code on purpose, for example by
> removing the report transaction, to make sure the right tests fail."

### 5b. AI usage (7:50–8:30)

> "I used two AI tools, and the README has an AI Usage section. ChatGPT
> helped me with planning and database design in Stage 2, with SQL and
> Flask guidance, with analyzing the Stage 3 requirements, with discussing
> index and transaction design, and with reviewing Claude Code's plans and
> results. Claude Code worked in my project folder for Stage 3. It
> inspected my code, audited every query, implemented the indexes, the
> migration, the transaction handling, and WAL mode, wrote the tests, and
> drafted the documentation. It also helped me deploy the app to a Google
> Cloud VM and add CSRF protection. I approved every step before it went
> to the next one. For example, I chose to add the status index. I reviewed each
> change as a git commit, and I ran the tests and the demos myself."

**Note:** only say the last sentence if it's true by the time you record.
Update it to match exactly what you verified (see "Student verification" in README
Section 11).

---

## 6. Deployment and CSRF (8:30–9:00, optional)

**Show:** the browser tab at <https://35.208.69.28/> (already logged in),
then Terminal 2.

1. Click the padlock: the certificate is valid for the IP address.
2. Open **View Reading Report** on the deployed site (read only; don't
   add, edit, or delete on the server during the demo).
3. In Terminal 2, against the **local** demo app (no password involved):

```bash
curl -s -X POST http://127.0.0.1:5001/delete/999999
```

**Expected:** `Invalid or missing form token. Please reload the page and try again.`

- Novel 999999 does not exist, so nothing could be deleted even if the
  check failed.

> "The app is also deployed on a Google Cloud VM. Nginx serves it over
> HTTPS with a Let's Encrypt certificate for the IP address and asks for a
> password. Behind it, Gunicorn runs the same code with SQLite 3.55.0,
> which includes the WAL-reset fix. Because browsers send that password
> automatically, I added CSRF protection: every form has a hidden token,
> and a POST without it is rejected, like this curl request."

---

## 7. Closing (9:00–9:15)

> "To summarize: all queries are parameterized, the report filters are
> backed by indexes verified with EXPLAIN QUERY PLAN, every write runs in a
> transaction that commits or rolls back and always closes its connection,
> and WAL mode lets readers keep working while one writer saves. Thank you."

---

## After recording (cleanup)

Stop the app (Ctrl+C in Terminal 1) and quit sqlite3 (`.quit`) first.
Run `deactivate` to leave the `.venv` when you are done.

```bash
git worktree remove /tmp/before_step3
rm -f demo_novels.db demo_novels.db-wal demo_novels.db-shm
git status                                     # should be clean
sqlite3 novels.db "SELECT COUNT(*) FROM novels; PRAGMA integrity_check;"   # 15, ok
```

---

## If something goes wrong during recording

| Problem | Fix |
|---|---|
| `Address already in use` | Use another port, e.g. `--port 5002`, and the same port in the browser |
| Browser shows "AirTunes" / 403 | You opened port 5000; use 5001 |
| `fatal: '/tmp/before_step3' already exists` | `git worktree remove --force /tmp/before_step3`, then add it again |
| The edit save doesn't wait | Make sure Terminal 3 ran `BEGIN IMMEDIATE;` and the app was started with `NOVELS_DB=demo_novels.db` |
| Every save says "busy" | Terminal 3 still has an open transaction: type `ROLLBACK;` |
| The injection novel is still in the library | That's fine. It's only in `demo_novels.db`, which is deleted after recording. |

---

## Possible TA questions and answers

**Q1. Why does parameter binding prevent SQL injection, but escaping
quotes yourself doesn't?**
With binding, the SQL is compiled before the value is seen, and the value
is passed as data, so it can never become SQL syntax. Manual escaping tries
to make a string safe inside the SQL text, which is easy to get wrong.
The Python docs say to always use placeholders.

**Q2. Your report builds SQL with `+=`. Isn't that dynamic SQL?**
Yes, but only constant strings from my code are appended. User values only
go into `params`. A test parses `app.py` and checks that every `query +=`
adds a constant string.

**Q3. Can you use a placeholder for a table or column name?**
No. Placeholders are only for values. My code never takes table or column
names from the user. In `migrate_stage3.py`, table names come from a fixed
dictionary in the code.

**Q4. Why is rating the last column of the composite index?**
Equality columns must come first. A range can only be used on the
right-most column that the search uses. With `(genre, status, rating)`,
genre + status + rating can all be used. If rating were first, a rating
range would stop genre and status from being used in the search.

**Q5. Why not one index per column?**
SQLite normally uses one index per table in a query like this. The
composite index lets one index handle genre, status, and rating together.
The single-column status and rating indexes cover filters that don't
include genre.

**Q6. Is `idx_novels_status` redundant with the composite index?**
No. The composite index starts with genre_id, so "status only" can't use
it (leftmost prefix rule). When I dropped the status index, "Status only"
went back to `SCAN n`.

**Q7. Did the indexes make the app faster?**
I didn't measure a speed-up, and with 15 rows it wouldn't be meaningful.
The evidence is the query plan changing from SCAN to SEARCH. On a large
table, a SEARCH reads far fewer rows. The costs I did measure: 3 extra
pages of storage, and 3 extra B-tree updates per insert/delete.

**Q8. Why is there still a temp B-tree for ORDER BY?**
The index order is genre/status/rating, not title, so SQLite sorts the
matching rows. An index on title could avoid the sort, but SQLite would
then have to choose between filtering and ordering with an index. Sorting
a small result is cheap.

**Q9. What isolation level does your app use?**
SQLite's: SERIALIZABLE between connections. SQLite doesn't have a setting
like `SET TRANSACTION ISOLATION LEVEL READ COMMITTED`. With WAL, each read
transaction sees a consistent snapshot, and writes are serialized because
there is only one writer at a time.

**Q10. What's the difference between BEGIN IMMEDIATE and isolation levels?**
BEGIN DEFERRED/IMMEDIATE/EXCLUSIVE are transaction modes: they decide when
locks are taken. They don't change what a transaction can see. IMMEDIATE
just takes the write lock at BEGIN. In WAL mode, EXCLUSIVE is the same as
IMMEDIATE.

**Q11. Why use BEGIN IMMEDIATE for edit but DEFERRED for add?**
Add is a single INSERT. There's no earlier read that could become out of
date, so DEFERRED is fine. Edit reads and then writes. With DEFERRED, the
write fails immediately if someone else committed after my read. A test
in `test_transactions.py` shows this. IMMEDIATE avoids that failure.

**Q12. Does BEGIN IMMEDIATE prevent lost updates?**
It prevents lost updates *inside* a transaction, like my concurrent
increment test (2 × 50 = 100). It doesn't prevent the stale-form problem,
because the form was read in an earlier request. That would need a version
column. I documented it as a limitation.

**Q13. What does WAL change compared with the default mode?**
In rollback-journal mode, a writer committing blocks readers. In WAL, the
writer appends to the `-wal` file, so readers keep reading their snapshot
and the writer isn't blocked by readers. There's still only one writer at
a time, and WAL requires all processes to be on the same computer.

**Q14. What happens if two users save at the same time?**
The second one waits for the write lock, up to the 5-second busy timeout.
Usually the first save finishes in milliseconds and the second then
succeeds. If the lock is held longer, the second gets a 503 "database is
busy" message.

**Q15. Why `isolation_level=None`?**
In Python's default mode, it silently starts transactions before
INSERT/UPDATE/DELETE. With None, nothing is implicit, and every
BEGIN/COMMIT/ROLLBACK is in my code. The name is confusing: it's not
SQLite's isolation level.

**Q16. Why do you need both `closing()` and `transaction()`?**
`transaction()` decides commit or rollback. `closing()` guarantees the
connection is closed, even if an exception happens. Python's `with conn:`
does not close the connection. Either one alone would have fixed the lock
bug, because closing a connection also rolls back an open transaction.
But both together make the intent explicit.

**Q17. How do you know your existing data wasn't changed?**
Before Stage 3, a hash was saved of every value in all three tables. The
migration compares every row before committing. After all migrations, the
hash still matches. The tests use only temporary databases.

**Q18. Is your SQLite version affected by the WAL-reset bug?**
The SQLite docs say versions 3.7.0 through 3.51.2 may have it. It needs
two connections writing or checkpointing at the same instant, and it's
rare.
- **Deployed server:** not affected. It runs Python from a Miniforge
  environment with SQLite 3.55.0, which was checked with
  `sqlite3.sqlite_version` in the Python that actually serves requests.
- **My Mac:** the default Python still has 3.51.1, which is affected. My
  project's `.venv` has 3.54.1.

**Q19. How did you use AI, and how do you know the code is right?**
ChatGPT for planning, design discussions, and explanations. Claude Code to
implement Stage 3 step by step, with my approval at each step. I reviewed
each git commit, ran the tests and the demos myself, and checked the
claims against the SQLite, Python, and Flask docs linked in the README.
(Say only what you have actually done.)

**Q20. Why did you add CSRF protection, and how does it work?**
The deployed site uses HTTP Basic Auth, and browsers attach those
credentials to every request to the site, even one that another website
triggers. Flask-WTF puts a random token in each of my POST forms, tied to
my session cookie. Every POST must send it back. Another site can't read
the token, so a forged request gets 400 and changes nothing. GET requests,
like the report, don't change data, so they don't need it.

**Q21. How is the deployment secured?**
- The password is only ever requested over HTTPS. Port 80 just redirects.
- The certificate is a trusted Let's Encrypt certificate for the IP
  address, and it renews automatically.
- The app runs as a non-login user that cannot modify its own code.
- Gunicorn listens on a Unix socket that only Nginx can open.
- SSH accepts keys only, never root and never passwords.
- Only ports 80, 443, and 22 are open.
- Details are in `DEPLOYMENT.md`.

---

## Brightspace submission comment (template)

Fill in the bracketed parts. Check the timestamps against your final
video.

```
CS348 Stage 3 – Web Novel Reading Tracker (Junyong Lee)

GitHub: [repository URL]
Video: [video link]
Deployed app: https://35.208.69.28/  (login: cs348 / [password, shared privately]; available until Dec 23, 2026, 11:59 PM ET)

Video timestamps:
0:00 Introduction and application overview
0:40 SQL injection protection – parameterized queries, safe dynamic report SQL, live demo, tests
2:20 Indexes – definitions, EXPLAIN QUERY PLAN before/after, leftmost prefix rule, costs
4:20 Transactions – transaction() helper, BEGIN IMMEDIATE in edit, locking-bug fix (before/after)
6:15 Concurrency and isolation – WAL reader/writer demo, SERIALIZABLE isolation, report snapshot
7:20 Limitation – stale form (last write wins)
7:30 Testing (72 automated tests) and AI usage
8:30 Deployment (HTTPS, Google Cloud) and CSRF protection
9:00 Summary

Files to look at: app.py, database.py, schema.sql, migrate_stage3.py, tests/,
README.md (Sections 5–8 for the Stage 3 requirements, Section 11 for AI usage,
Section 12 for CSRF and deployment), DEPLOYMENT.md.
Run: pip install -r requirements.txt; python3 -m flask --app app run --port 5001;
tests: python3 -m unittest discover -s tests -v
```
