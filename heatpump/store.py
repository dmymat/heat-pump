"""SQLite storage: minute readings, raw frames, events, heartbeat."""
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings(id INTEGER PRIMARY KEY, ts INTEGER, boot TEXT, mono REAL, data TEXT, raw TEXT);
CREATE INDEX IF NOT EXISTS readings_ts ON readings(ts);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, kind TEXT, start INTEGER, end INTEGER, detail TEXT);
CREATE INDEX IF NOT EXISTS events_start ON events(start);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;" + SCHEMA)

    # -- readings -----------------------------------------------------------
    def add(self, ts, boot, mono, data, raw):
        """ts may be None: the clock is not set yet, fix_times() fills it in later."""
        with self.db:
            self.db.execute("INSERT INTO readings(ts,boot,mono,data,raw) VALUES(?,?,?,?,?)",
                            (ts and int(ts), boot, mono, json.dumps(data), json.dumps(raw)))

    def fix_times(self, boot, base):
        with self.db:
            return self.db.execute("UPDATE readings SET ts=CAST(mono+? AS INTEGER) WHERE ts IS NULL AND boot=?",
                                   (base, boot)).rowcount

    def between(self, start, end, raw=False):
        q = self.db.execute("SELECT ts,data,raw FROM readings WHERE ts>=? AND ts<? ORDER BY ts", (int(start), int(end)))
        return [(t, json.loads(d), json.loads(r)) if raw else (t, json.loads(d)) for t, d, r in q]

    def last(self):
        row = self.db.execute("SELECT ts,data FROM readings WHERE ts IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
        return (row[0], json.loads(row[1])) if row else (None, {})

    def first_ts(self):
        return self.db.execute("SELECT MIN(ts) FROM readings").fetchone()[0]

    def prune(self, now, keep_days=180):
        with self.db:
            self.db.execute("DELETE FROM readings WHERE ts<?", (now - keep_days * 86400,))

    # -- events -------------------------------------------------------------
    def event(self, kind, start, end=None, detail=""):
        with self.db:
            self.db.execute("INSERT INTO events(kind,start,end,detail) VALUES(?,?,?,?)",
                            (kind, int(start), end and int(end), detail))

    def open_event(self, kind):
        return self.db.execute("SELECT id,start,detail FROM events WHERE kind=? AND end IS NULL "
                               "ORDER BY id DESC LIMIT 1", (kind,)).fetchone()

    def close_event(self, kind, end):
        with self.db:
            self.db.execute("UPDATE events SET end=? WHERE kind=? AND end IS NULL", (int(end), kind))

    def events(self, start=0, end=2**40, limit=500):
        q = self.db.execute("SELECT kind,start,end,detail FROM events WHERE start<? AND COALESCE(end,?)>=? "
                            "ORDER BY start DESC LIMIT ?", (int(end), 2**40, int(start), limit))
        return [dict(zip(("kind", "start", "end", "detail"), r)) for r in q]

    # -- small values -------------------------------------------------------
    def get(self, k, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, k, v):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (k, json.dumps(v)))
