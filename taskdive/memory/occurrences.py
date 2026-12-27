"""Local occurrence journal shared by the two SQLite schedule stores."""

import time
from uuid import uuid4


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS occurrences (
        id TEXT PRIMARY KEY, schedule_id INTEGER NOT NULL, due REAL NOT NULL,
        task TEXT NOT NULL, launch INTEGER NOT NULL, recurrence TEXT,
        status TEXT NOT NULL, occurred REAL NOT NULL, run_id TEXT
    )""")


def record(db, job, status, run_id=None):
    key = uuid4().hex
    db.execute(
        "INSERT INTO occurrences VALUES (?,?,?,?,?,?,?,?,?)",
        (key, *job, status, time.time(), run_id),
    )
    return key
