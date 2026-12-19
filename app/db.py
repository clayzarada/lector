"""The library database: books, their chapters and lines, saved word analyses, saved words, settings."""
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path

# The app's folder (static/ lives here). In the Mac app built by PyInstaller that is the bundle's resources folder.
ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("LECTOR_DATA", ROOT / "data"))
PATH = DATA / "library.db"
# Where the API key is kept (the Mac app keeps it next to its data), plus other places to look for one.
ENV = Path(os.environ.get("LECTOR_ENV", ROOT / ".env"))
ENV_FALLBACKS = [Path(p) for p in os.environ.get("LECTOR_ENV_FALLBACK", "").split(os.pathsep) if p]
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
    id INTEGER PRIMARY KEY, title TEXT, author TEXT, lang TEXT, kind TEXT, source TEXT,
    added TEXT DEFAULT CURRENT_TIMESTAMP, opened TEXT, pos_chapter INTEGER DEFAULT 0, pos_seg INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS chapters(
    id INTEGER PRIMARY KEY, book_id INTEGER, idx INTEGER, title TEXT, intro TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS segs(
    id INTEGER PRIMARY KEY, chapter_id INTEGER, idx INTEGER, text TEXT, para INTEGER DEFAULT 0, lineno INTEGER);
CREATE INDEX IF NOT EXISTS segs_ch ON segs(chapter_id, idx);
CREATE INDEX IF NOT EXISTS ch_book ON chapters(book_id, idx);
CREATE TABLE IF NOT EXISTS analysis(seg_id INTEGER PRIMARY KEY, data TEXT, model TEXT,
    created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS vocab(id INTEGER PRIMARY KEY, book_id INTEGER, lang TEXT, word TEXT, lemma TEXT,
    info TEXT, context TEXT, added TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, model TEXT, input INTEGER, output INTEGER, cost REAL,
    at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS marks(id INTEGER PRIMARY KEY, book_id INTEGER, chapter_id INTEGER, kind TEXT,
    sp INTEGER, si INTEGER, ep INTEGER, ei INTEGER, color TEXT, note TEXT DEFAULT '', quote TEXT DEFAULT '',
    created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS marks_book ON marks(book_id, chapter_id);
"""

DEFAULTS = {"quality": "fast", "case_colors": True, "translations": False, "font_size": 21,
            "theme": "paper", "lookahead": 2,
            "language": os.environ.get("LECTOR_LANG", "en")}  # en / tr: menus and explanations



def con():
    c = getattr(_local, "con", None)
    if c is None:
        DATA.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(PATH, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        _local.con = c
    return c


def q(sql, args=()):
    return [dict(r) for r in con().execute(sql, args).fetchall()]


def one(sql, args=()):
    r = con().execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql, args=()):
    c = con()
    cur = c.execute(sql, args)
    c.commit()
    return cur.lastrowid


def get_settings():
    s = dict(DEFAULTS)
    for r in q("SELECT key, value FROM settings"):
        s[r["key"]] = json.loads(r["value"])
    return s


def set_settings(values):
    c = con()
    for k, v in values.items():
        if k in DEFAULTS:
            c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, json.dumps(v)))
    c.commit()


def api_key():
    """The Claude API key: from Lector's own .env, else from a fallback (e.g. Deutsch lernen's on the Mac)."""
    from dotenv import dotenv_values
    for f in [ENV, *ENV_FALLBACKS]:
        try:
            k = (dotenv_values(f).get("ANTHROPIC_API_KEY") or "").strip() if f.exists() else ""
        except OSError:
            k = ""
        if k:
            return k
    return ""


def lang():
    return "tr" if get_settings().get("language") == "tr" else "en"
