import sqlite3
import sys
from contextlib import closing
from pathlib import Path

def create(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE clubs (
                club_id INTEGER PRIMARY KEY,
                club_name TEXT NOT NULL,
                competition TEXT NOT NULL
            );
            CREATE TABLE roster (
                player_id INTEGER PRIMARY KEY,
                player TEXT NOT NULL,
                club_id INTEGER REFERENCES clubs(club_id),
                position TEXT NOT NULL,
                age INTEGER CHECK(age>0),
                minutes INTEGER NOT NULL,
                goals INTEGER,
                status TEXT
            );
            CREATE INDEX roster_club_idx ON roster(club_id);
            CREATE TABLE transfers (
                transfer_id INTEGER PRIMARY KEY,
                player_id INTEGER NOT NULL REFERENCES roster(player_id),
                agreement TEXT NOT NULL,
                season TEXT NOT NULL
            );
            CREATE VIEW active_roster AS
                SELECT r.player, c.club_name, r.position, r.minutes, r.goals
                FROM roster r LEFT JOIN clubs c USING (club_id)
                WHERE r.status='Active';
        """)
        db.executemany("INSERT INTO clubs VALUES (?, ?, ?)", [
            (1, "Harbor Athletic", "Coastal League"),
            (2, "Northfield Town", "Metro League"),
            (3, "Summit Rovers", "Coastal League"),
            (4, "East Gate United", "Metro League"),
        ])
        db.executemany("INSERT INTO roster VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (101, "Avery Cole", 1, "Midfielder", 22, 1872, 8, "Active"),
            (102, "Leonie Fischer", 2, "Forward", 20, 1654, 13, "Active"),
            (103, "Milan Reyes", 3, "Defender", 21, 1905, 2, "Active"),
            (104, "Tess Laurent", 1, "Goalkeeper", 23, 2160, 0, "Active"),
            (105, "Jamie Park", 4, "Midfielder", 24, 1523, 5, "Active"),
            (106, "Noor Haddad", 2, "Defender", 19, 1287, 1, "Academy"),
            (107, "Ivo Mensah", 3, "Forward", 21, 1401, 9, "Active"),
            (108, "Eva Navarro", 1, "Defender", 20, 1112, 0, "Academy"),
            (109, "Arlo Kovač", 4, "Forward", 22, 1764, 11, "Active"),
            (110, "Sofia Ito", 3, "Midfielder", 20, 981, 3, "Academy"),
            (111, "Jules Okafor", 2, "Goalkeeper", 23, 1646, 0, "Active"),
            (112, "Nina Santos", 4, "Forward", None, 589, None, "Trial"),
            (113, "Emil Russo", 1, "Midfielder", 24, 1594, 6, "Active"),
            (114, "Alex Dubois", 3, "Defender", 19, 497, 0, None),
        ])
        db.executemany("INSERT INTO transfers VALUES (?, ?, ?, ?)", [
            (1, 101, "Signed", "2026/27"), (2, 107, "Loan", "2026/27"),
            (3, 109, "Signed", "2025/26"), (4, 112, "Trial", "2026/27"),
        ])

if __name__ == "__main__":
    create(Path(sys.argv[1]))
