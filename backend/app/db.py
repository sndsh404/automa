import json
import sqlite3
import time
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,            -- source:native_id
    source TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    locations TEXT DEFAULT '[]',
    terms TEXT DEFAULT '[]',
    category TEXT DEFAULT '',
    sponsorship TEXT DEFAULT '',
    description TEXT DEFAULT '',
    deadline TEXT DEFAULT '',
    date_posted INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    score REAL DEFAULT 0,
    reasons TEXT DEFAULT '[]',
    features TEXT DEFAULT '{}',
    swipe TEXT DEFAULT '',          -- '', right, left, super
    first_seen INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_score ON jobs(score DESC);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,           -- queued, tailoring, filling, needs_input, needs_review, submitted, manual, interview, rejected, offer, failed
    resume_path TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    screenshot TEXT DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Personal answer memory: every question you answer once is reused forever.
CREATE TABLE IF NOT EXISTS answers (
    key TEXT PRIMARY KEY,           -- canonical key or normalized question text
    question TEXT NOT NULL,
    answer TEXT,
    sensitive INTEGER DEFAULT 0,
    updated_at INTEGER NOT NULL
);

-- Things waiting on you: questions, approvals, manual steps.
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,             -- question, review_draft, manual_step
    job_id TEXT DEFAULT '',
    answer_key TEXT DEFAULT '',
    title TEXT NOT NULL,
    body TEXT DEFAULT '',
    options TEXT DEFAULT '[]',
    payload TEXT DEFAULT '{}',
    resolved INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (token TEXT PRIMARY KEY, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Recruiting emails matched to an application (Gmail sync).
CREATE TABLE IF NOT EXISTS emails (
    msg_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    kind TEXT NOT NULL,             -- submitted, interview, rejected, offer
    subject TEXT DEFAULT '',
    sender TEXT DEFAULT '',
    snippet TEXT DEFAULT '',
    received_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS emails_job ON emails(job_id);
CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, created_at INTEGER NOT NULL);
-- postings you flagged (closed / not a real posting / not eligible / not related): remembered so they never return
CREATE TABLE IF NOT EXISTS flags (job_id TEXT PRIMARY KEY, reason TEXT NOT NULL, comment TEXT DEFAULT '',
    company TEXT NOT NULL, title TEXT NOT NULL, url TEXT DEFAULT '', created_at INTEGER NOT NULL);
-- people to network with: your LinkedIn connections (degree 1, from LinkedIn's export) and people found publicly
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,            -- li:<profile slug>
    name TEXT NOT NULL, headline TEXT DEFAULT '', company TEXT DEFAULT '', position TEXT DEFAULT '',
    location TEXT DEFAULT '', education TEXT DEFAULT '', url TEXT DEFAULT '',
    degree INTEGER DEFAULT 0,       -- 1 = your connection
    source TEXT DEFAULT '', query TEXT DEFAULT '', snippet TEXT DEFAULT '', connected_on TEXT DEFAULT '',
    score REAL DEFAULT 0, tags TEXT DEFAULT '[]', reasons TEXT DEFAULT '[]', target TEXT DEFAULT '',
    status TEXT DEFAULT '',         -- '', saved, contacted, replied, referred, hidden
    contacted_at INTEGER, notes TEXT DEFAULT '', first_seen INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS people_score ON people(score DESC);
"""


def now() -> int:
    return int(time.time())


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def update_draft(job_id: str, change, statuses: tuple = ("needs_review", "failed")) -> bool:
    """Read, change(draft) and write one application's draft in a single transaction, so background essays and your
    edits from the phone never overwrite each other. False: no such application, or it is no longer in review."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT status, draft FROM applications WHERE job_id=?", (job_id,)).fetchone()
        if not r or r["status"] not in statuses:
            return False
        draft = json.loads(r["draft"] or "{}")
        change(draft)
        c.execute("UPDATE applications SET draft=? WHERE job_id=?", (json.dumps(draft), job_id))
    return True


def init():
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")  # the phone's reads and swipes never wait behind a long rescore
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(applications)")}
        if "draft" not in cols:  # the reviewed draft: every field, value and source
            c.execute("ALTER TABLE applications ADD COLUMN draft TEXT DEFAULT '{}'")
        if "desc_fetched" not in {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}:
            c.execute("ALTER TABLE jobs ADD COLUMN desc_fetched INTEGER DEFAULT 0")  # deep-score tried this posting
        if "submitted_at" not in cols:  # when it was actually sent: the "applied today" counter
            c.execute("ALTER TABLE applications ADD COLUMN submitted_at INTEGER")
            c.execute("UPDATE applications SET submitted_at=updated_at WHERE status IN "
                      "('submitted','interview','rejected','offer')")
        # every path that marks an application submitted (approve, in-app browser, Gmail) stamps it here
        c.execute("CREATE TRIGGER IF NOT EXISTS stamp_submitted AFTER UPDATE OF status ON applications "
                  "WHEN NEW.status='submitted' AND NEW.submitted_at IS NULL BEGIN "
                  "UPDATE applications SET submitted_at=CAST(strftime('%s','now') AS INTEGER) WHERE id=NEW.id; END")


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in ("locations", "terms", "reasons", "features", "options", "payload", "tags"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    return d


def kv_get(key: str, default=None):
    with conn() as c:
        r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def kv_set(key: str, value) -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
