
PRAGMA foreign_keys = ON;

-- Stage 3: WAL journal mode lets readers and one writer work at the same
-- time. This setting is stored in the database file (persistent).
PRAGMA journal_mode = WAL;

-- 1. Genres Table
CREATE TABLE genres (
    genre_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

-- 2. Reading Statuses Table
CREATE TABLE reading_statuses (
    status_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

-- 3. Novels Table
CREATE TABLE novels (
    novel_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT,
    total_chapters INTEGER NOT NULL
        CHECK (total_chapters >= 0),
    current_chapter INTEGER NOT NULL DEFAULT 0
        CHECK (current_chapter >= 0),
    rating REAL CHECK (rating BETWEEN 0 AND 10),
    genre_id INTEGER NOT NULL,
    status_id INTEGER NOT NULL,

    FOREIGN KEY (genre_id)
        REFERENCES genres(genre_id),

    FOREIGN KEY (status_id)
        REFERENCES reading_statuses(status_id),

    CHECK (current_chapter <= total_chapters)
);

-- Stage 3 indexes, chosen for the /report filters (see README.md).
-- Keep these in sync with INDEX_STATEMENTS in migrate_stage3.py.

-- Genre filter, genre + status, genre + status + rating range.
-- Equality columns first; the range column (rating) last.
CREATE INDEX IF NOT EXISTS idx_novels_genre_status_rating
    ON novels (genre_id, status_id, rating);

-- Status filter without genre (cannot use the composite index,
-- whose leftmost column is genre_id).
CREATE INDEX IF NOT EXISTS idx_novels_status
    ON novels (status_id);

-- Rating range filter without genre.
CREATE INDEX IF NOT EXISTS idx_novels_rating
    ON novels (rating);

-- 4. Insert Genres
INSERT INTO genres (name) VALUES
('Fantasy'),
('Romance'),
('Martial Arts'),
('Modern Fantasy'),
('Mystery'),
('Sci-Fi');

-- 5. Insert Reading Statuses
INSERT INTO reading_statuses (name) VALUES
('Plan to Read'),
('Reading'),
('Completed'),
('On Hold'),
('Dropped');

-- 6. Insert Sample Novels
INSERT INTO novels
(title, author, total_chapters, current_chapter,
 rating, genre_id, status_id)
VALUES
('Solo Leveling', 'Chugong', 200, 200, 9.5, 4, 3),
('Omniscient Reader', 'singNsong', 551, 320, 9.8, 1, 2),
('Sample Fantasy Novel', 'Sample Author', 150, 0, NULL, 1, 1),
('Sample Romance Novel', 'Sample Author', 100, 45, 8.5, 2, 2),
('Sample Mystery Novel', 'Sample Author', 80, 80, 9.0, 5, 3);


INSERT INTO novels
(title, author, total_chapters, current_chapter, rating, genre_id, status_id)
VALUES
('The Beginning After the End', 'TurtleMe', 500, 320, 9.5, 1, 2),
('Trash of the Counts Family', 'Yoo Ryeo Han', 800, 800, 9.7, 1, 3),
('The Novels Extra', 'Jee Gab Song', 400, 400, 9.2, 1, 3),
('SSS-Class Suicide Hunter', 'Shin Noah', 400, 150, 9.6, 1, 2),
('Second Life Ranker', 'Sadoyeon', 800, 200, 8.8, 1, 4),
('Nano Machine', 'Hanjung Wolya', 500, 280, 9.3, 3, 2),
('Return of the Mount Hua Sect', 'Biga', 700, 350, 9.4, 3, 2),
('A Returners Magic Should Be Special', 'Usonan', 300, 300, 8.9, 1, 3),
('The Legendary Moonlight Sculptor', 'Nam Heesung', 1200, 0, NULL, 1, 1),
('Release That Witch', 'Er Mu', 1500, 600, 9.1, 6, 2);