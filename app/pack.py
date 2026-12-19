"""Library packs: a few prepared books (with their saved analyses) in one file, to hand to another Lector.

A pack is a plain SQLite file with the extension .lector:
  meta(key, value)   format = "lector-pack", version = 1, analysis_lang (en/tr: the language the explanations
                     are written in), app version, created, books
  books, chapters, segs, analysis   the same columns as in the library (ids are the source's own)

export() writes one from a library; import_pack() merges one into the current library with fresh ids, skipping
any book whose title and author are already there. Reading positions, saved words and marks are not included.
"""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

from . import db

FORMAT = "lector-pack"
FORMAT_VERSION = 1
EXT = ".lector"

PACK_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE books(id INTEGER PRIMARY KEY, title TEXT, author TEXT, lang TEXT, kind TEXT, source TEXT, added TEXT);
CREATE TABLE chapters(id INTEGER PRIMARY KEY, book_id INTEGER, idx INTEGER, title TEXT, intro TEXT);
CREATE TABLE segs(id INTEGER PRIMARY KEY, chapter_id INTEGER, idx INTEGER, text TEXT, para INTEGER, lineno INTEGER);
CREATE TABLE analysis(seg_id INTEGER PRIMARY KEY, data TEXT, model TEXT, created TEXT);
"""


def _ro_uri(path):
    """A read-only SQLite URI for a file (works with spaces and Windows drive letters)."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def _version():
    try:
        from .main import VERSION
        return VERSION
    except Exception:
        return ""


def export(src, book_ids, out_path, progress=print):
    """Write the books book_ids of the library src (a library.db path, or None for the current library) to
    out_path. Returns {"books": n, "segs": n, "analyses": n}."""
    src = Path(src) if src else db.PATH
    out = Path(out_path)
    ids = [int(b) for b in book_ids]
    if not ids:
        raise ValueError("No books chosen for the pack.")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    # uri=True also lets ATTACH open the source read-only (a "file:...?mode=ro" name).
    c = sqlite3.connect(tmp.resolve().as_uri(), uri=True)
    try:
        c.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + PACK_SCHEMA)
        c.execute("ATTACH DATABASE ? AS src", (_ro_uri(src),))
        marks = ",".join("?" * len(ids))
        found = [r[0] for r in c.execute(f"SELECT id FROM src.books WHERE id IN ({marks})", ids)]
        missing = sorted(set(ids) - set(found))
        if missing:
            raise ValueError(f"No book with id {', '.join(map(str, missing))} in {src}")
        progress(f"Copying {len(ids)} book(s)")
        c.execute(f"INSERT INTO books SELECT id, title, author, lang, kind, source, added FROM src.books "
                  f"WHERE id IN ({marks})", ids)
        c.execute(f"INSERT INTO chapters SELECT id, book_id, idx, title, intro FROM src.chapters "
                  f"WHERE book_id IN ({marks})", ids)
        c.execute("INSERT INTO segs SELECT s.id, s.chapter_id, s.idx, s.text, s.para, s.lineno FROM src.segs s "
                  "JOIN chapters ch ON ch.id = s.chapter_id")
        c.execute("INSERT INTO analysis SELECT a.seg_id, a.data, a.model, a.created FROM src.analysis a "
                  "JOIN segs s ON s.id = a.seg_id")
        try:
            row = c.execute("SELECT value FROM src.settings WHERE key='language'").fetchone()
            lang = json.loads(row[0]) if row else os.environ.get("LECTOR_LANG", "en")
        except (sqlite3.Error, ValueError):
            lang = "en"
        counts = {"books": len(ids), "segs": c.execute("SELECT COUNT(*) FROM segs").fetchone()[0],
                  "analyses": c.execute("SELECT COUNT(*) FROM analysis").fetchone()[0]}
        meta = {"format": FORMAT, "version": FORMAT_VERSION, "analysis_lang": "tr" if lang == "tr" else "en",
                "app_version": _version(), "created": dt.datetime.now().isoformat(timespec="seconds"),
                "books": json.dumps([r[0] for r in c.execute("SELECT title FROM books ORDER BY id")],
                                    ensure_ascii=False)}
        c.executemany("INSERT INTO meta VALUES(?,?)", [(k, str(v)) for k, v in meta.items()])
        c.commit()
        c.execute("DETACH DATABASE src")
        c.execute("VACUUM")
    finally:
        c.close()
    os.replace(tmp, out)
    progress(f"Wrote {out}: {counts['books']} book(s), {counts['segs']} lines, {counts['analyses']} analysed")
    return counts


def read_meta(path):
    """The pack's meta table as a dict, or ValueError if the file isn't a Lector pack."""
    try:
        c = sqlite3.connect(_ro_uri(path), uri=True)
        try:
            meta = dict(c.execute("SELECT key, value FROM meta").fetchall())
        finally:
            c.close()
    except sqlite3.Error:
        raise ValueError("That file isn't a Lector library pack.")
    if meta.get("format") != FORMAT:
        raise ValueError("That file isn't a Lector library pack.")
    if int(meta.get("version") or 0) > FORMAT_VERSION:
        raise ValueError("This pack was made by a newer Lector. Update the app first.")
    return meta


def import_pack(path, progress=print):
    """Merge the pack at path into the current library. Returns {"imported": [new book ids], "skipped": [titles],
    "analysis_lang": ...}. Books already in the library (same title and author) are skipped."""
    meta = read_meta(path)
    db.con()  # makes sure the library and its tables exist
    c = sqlite3.connect(str(db.PATH), timeout=60, isolation_level=None)  # transactions are explicit below
    imported, skipped = [], []
    try:
        c.execute("ATTACH DATABASE ? AS p", (str(Path(path).resolve()),))
        have = {((t or "").strip().casefold(), (a or "").strip().casefold())
                for t, a in c.execute("SELECT title, author FROM main.books")}
        books = c.execute("SELECT id, title, author, lang, kind, source, added FROM p.books ORDER BY id").fetchall()
        for n, (bid, title, author, lang, kind, source, added) in enumerate(books, 1):
            key = ((title or "").strip().casefold(), (author or "").strip().casefold())
            if key in have:
                # Already here: add any analyses this copy is missing (the book may have been prepared further).
                mid = c.execute("SELECT id FROM main.books WHERE lower(trim(title))=? AND lower(trim(author))=?",
                                key).fetchone()
                if mid:
                    c.execute("BEGIN IMMEDIATE")
                    c.execute("INSERT OR IGNORE INTO main.analysis(seg_id, data, model, created) "
                              "SELECT ms.id, a.data, a.model, COALESCE(a.created, CURRENT_TIMESTAMP) "
                              "FROM p.analysis a JOIN p.segs s ON s.id=a.seg_id JOIN p.chapters ch ON ch.id=s.chapter_id "
                              "JOIN main.chapters mc ON mc.book_id=? AND mc.idx=ch.idx "
                              "JOIN main.segs ms ON ms.chapter_id=mc.id AND ms.idx=s.idx AND ms.text=s.text "
                              "WHERE ch.book_id=?", (mid[0], bid))
                    c.execute("COMMIT")
                skipped.append(title)
                continue
            progress(f"Adding {title} ({n}/{len(books)})")
            c.execute("BEGIN IMMEDIATE")
            try:
                new_id = c.execute("INSERT INTO main.books(title, author, lang, kind, source, added) "
                                   "VALUES(?,?,?,?,?,COALESCE(?, CURRENT_TIMESTAMP))",
                                   (title, author, lang, kind, source, added)).lastrowid
                # Fresh ids: shift the pack's ids past the library's highest, which keeps their order.
                ch_min, = c.execute("SELECT MIN(id) FROM p.chapters WHERE book_id=?", (bid,)).fetchone()
                if ch_min is not None:
                    ch_off = c.execute("SELECT COALESCE(MAX(id), 0) FROM main.chapters").fetchone()[0] + 1 - ch_min
                    seg_min, = c.execute("SELECT MIN(s.id) FROM p.segs s JOIN p.chapters ch ON ch.id = s.chapter_id "
                                         "WHERE ch.book_id=?", (bid,)).fetchone()
                    c.execute("INSERT INTO main.chapters(id, book_id, idx, title, intro) "
                              "SELECT id + ?, ?, idx, title, COALESCE(intro, '') FROM p.chapters WHERE book_id=?",
                              (ch_off, new_id, bid))
                    if seg_min is not None:
                        seg_off = c.execute("SELECT COALESCE(MAX(id), 0) FROM main.segs").fetchone()[0] + 1 - seg_min
                        c.execute("INSERT INTO main.segs(id, chapter_id, idx, text, para, lineno) "
                                  "SELECT s.id + ?, s.chapter_id + ?, s.idx, s.text, COALESCE(s.para, 0), s.lineno "
                                  "FROM p.segs s JOIN p.chapters ch ON ch.id = s.chapter_id WHERE ch.book_id=?",
                                  (seg_off, ch_off, bid))
                        c.execute("INSERT OR REPLACE INTO main.analysis(seg_id, data, model, created) "
                                  "SELECT a.seg_id + ?, a.data, a.model, COALESCE(a.created, CURRENT_TIMESTAMP) "
                                  "FROM p.analysis a JOIN p.segs s ON s.id = a.seg_id "
                                  "JOIN p.chapters ch ON ch.id = s.chapter_id WHERE ch.book_id=?", (seg_off, bid))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
            have.add(key)
            imported.append(new_id)
        c.execute("DETACH DATABASE p")
    finally:
        c.close()
    progress(f"Added {len(imported)} book(s)" + (f", {len(skipped)} already in the library" if skipped else ""))
    return {"imported": imported, "skipped": skipped, "analysis_lang": meta.get("analysis_lang", "en")}
