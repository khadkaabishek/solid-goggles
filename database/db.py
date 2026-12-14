import fcntl
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict


@contextmanager
def open_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another monitor is using this database.") from None
        connection = sqlite3.connect(path)
        try:
            yield Database(connection)
        finally:
            connection.close()


class Database:
    def __init__(self, connection):
        self.connection = connection
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS movies (
                movie TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT NOT NULL,
                first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS discord_delivery (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                resume_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY, movie TEXT, show_id TEXT, kind TEXT,
                generation INTEGER, payload TEXT NOT NULL, detection_time TEXT,
                state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, sent_at TEXT, message_id TEXT,
                UNIQUE (movie, show_id, kind, generation)
            );
        """)

    def record(self, key, movie, now):
        timestamp = now.isoformat()
        db = self.connection
        with db:
            db.execute("""
                INSERT INTO movies VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(movie) DO UPDATE SET title=excluded.title, url=excluded.url,
                    last_seen=excluded.last_seen
            """, (key, movie.title, movie.url, timestamp, timestamp))
            self.enqueue(key, "", "now_showing", 0, asdict(movie), timestamp)

    def enqueue(self, key, show_id, kind, generation, payload, timestamp):
        self.connection.execute("""
            INSERT OR IGNORE INTO notifications
            (movie, show_id, kind, generation, payload, detection_time) VALUES (?, ?, ?, ?, ?, ?)
        """, (key, show_id, kind, generation, json.dumps(payload), timestamp))

    def pending(self, now, movie):
        return self.connection.execute("""
            SELECT * FROM notifications WHERE state='pending' AND kind='now_showing'
                AND next_attempt<=? AND movie=?
            ORDER BY id
            LIMIT 25
        """, (now.timestamp(), movie)).fetchall()

    def cooldown(self, now):
        row = self.connection.execute("SELECT resume_at FROM discord_delivery").fetchone()
        return max(0, row["resume_at"] - now.timestamp()) if row else 0

    def still_pending(self, event_id):
        return self.connection.execute(
            "SELECT 1 FROM notifications WHERE id=? AND state='pending'", (event_id,)
        ).fetchone() is not None

    def update(self, row, state, now, delay=0, message_id=None, cooldown=False):
        with self.connection:
            if cooldown:
                self.connection.execute("""
                    INSERT INTO discord_delivery VALUES (1, ?)
                    ON CONFLICT(singleton) DO UPDATE SET resume_at=excluded.resume_at
                """, (now.timestamp() + delay,))
            self.connection.execute("""
                UPDATE notifications SET state=?, attempts=attempts+1, next_attempt=?,
                    sent_at=?, message_id=? WHERE id=?
            """, (state, now.timestamp() + delay, now.isoformat() if state == "sent" else None,
                  message_id, row["id"]))

