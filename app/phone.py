"""Lector on the phone: the library copy it reads, and the two-way sync of your own data.

The phone app (android/) keeps everything in the phone's Documents/Lector folder, which Windows shows here
through Cross Device (the same way Reckon's backups appear):

  content.db  the library as the phone reads it: books, chapters, lines (pre-split into words) and the saved
              analyses. Written by export(); the phone never changes it.
  phone.json  what you did on the phone: saved words, highlights/notes/bookmarks, reading positions.
  pc.json     the same from this PC.

sync() merges phone.json into this library and writes pc.json; the phone merges pc.json into its own data.
Every saved word and mark has a uid and an 'updated' time; the newer edit wins and deletions are kept as
tombstones (deleted=1), so a word removed on one side disappears on the other instead of coming back.
"""
import json
import os
import shutil
import sqlite3
import stat
import time
import uuid
from pathlib import Path

from . import analyze, db, text as T

LOCAL = db.DATA / "phone"
CROSS = Path(os.environ.get("LECTOR_PHONE_DIR", Path.home() / "CrossDevice"))


def phone_dir():
    """Documents/Lector on the phone, if Cross Device shows a phone with that folder (or Documents)."""
    if (CROSS / "storage").exists():
        roots = [CROSS]
    else:
        roots = [p for p in CROSS.glob("*") if (p / "storage").exists()] if CROSS.exists() else []
    for r in roots:
        docs = r / "storage" / "Documents"
        if docs.exists():
            return docs / "Lector"
    return None


def writable(p):
    """Cross Device marks files read-only for the PC once they exist; clear that before writing or removing."""
    if p.exists():
        os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
    return p


def remove(p):
    try:
        writable(p).unlink()
    except OSError:
        pass


def now():
    return int(time.time() * 1000)


# ---------- the library copy ----------

def export(progress=print, dest=None, copy=True):
    """Build content.db (and copy it to the phone if it's reachable). Returns its local path."""
    LOCAL.mkdir(parents=True, exist_ok=True)
    tmp = LOCAL / "content.tmp"
    if tmp.exists():
        tmp.unlink()
    out = sqlite3.connect(tmp)
    out.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE books(id INTEGER PRIMARY KEY, title TEXT, author TEXT, lang TEXT, kind TEXT, source TEXT,
            added TEXT, lines INTEGER, analyzed INTEGER, chapters INTEGER);
        CREATE TABLE chapters(id INTEGER PRIMARY KEY, book_id INTEGER, idx INTEGER, title TEXT, intro TEXT,
            lines INTEGER, analyzed INTEGER, chunks TEXT);
        CREATE TABLE segs(id INTEGER PRIMARY KEY, chapter_id INTEGER, idx INTEGER, para INTEGER, tok TEXT);
        CREATE TABLE analysis(seg_id INTEGER PRIMARY KEY, data TEXT);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
    """)
    src = db.con()
    for b in db.q("SELECT * FROM books"):
        chs = db.q("SELECT * FROM chapters WHERE book_id=? ORDER BY idx", (b["id"],))
        progress(f"   {b['title']}")
        tl = ta = 0
        for ch in chs:
            segs = analyze.chapter_segs(ch["id"])
            done = {r[0] for r in src.execute(
                "SELECT a.seg_id FROM analysis a JOIN segs s ON s.id=a.seg_id WHERE s.chapter_id=?", (ch["id"],))}
            out.executemany("INSERT INTO segs VALUES(?,?,?,?,?)",
                            [(s["id"], ch["id"], s["idx"], s["para"],
                              json.dumps(T.tokens(s["text"]), ensure_ascii=False, separators=(",", ":")))
                             for s in segs])
            chunks = json.dumps(T.chunks(segs, b["kind"]), separators=(",", ":"))
            out.execute("INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?)",
                        (ch["id"], b["id"], ch["idx"], ch["title"], ch["intro"], len(segs), len(done), chunks))
            tl += len(segs)
            ta += len(done)
        out.execute("INSERT INTO books VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (b["id"], b["title"], b["author"], b["lang"], b["kind"], b["source"], b["added"], tl, ta, len(chs)))
    progress("   analyses")
    cur = src.execute("SELECT seg_id, data FROM analysis")
    while True:
        rows = cur.fetchmany(5000)
        if not rows:
            break
        out.executemany("INSERT INTO analysis VALUES(?,?)", rows)
    out.execute("CREATE INDEX segs_ch ON segs(chapter_id, idx)")
    out.execute("CREATE INDEX ch_book ON chapters(book_id, idx)")
    out.execute("INSERT INTO meta VALUES('exported', ?)", (str(now()),))
    out.commit()
    out.execute("VACUUM")
    out.close()
    path = LOCAL / "content.db"
    os.replace(tmp, path)
    target = (dest or phone_dir()) if copy else None
    if target:
        progress(f"   copying to the phone ({path.stat().st_size / 1e6:.0f} MB)…")
        target.mkdir(parents=True, exist_ok=True)
        # always a new name: Cross Device passes new files to the phone, but not overwrites or deletions
        # from this side. The phone opens the newest content-*.db and deletes the older ones itself.
        stamp = now()
        shutil.copyfile(path, target / f"content-{stamp}.db")
        (LOCAL / "sent.txt").write_text(str(stamp))
    return path


def sent_at():
    f = LOCAL / "sent.txt"
    return int(f.read_text()) if f.exists() else 0


# ---------- your own data, both ways ----------

def ensure_columns():
    c = db.con()
    for table in ("vocab", "marks"):
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if "uid" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN uid TEXT")
        if "updated" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN updated INTEGER DEFAULT 0")
        if "deleted" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN deleted INTEGER DEFAULT 0")
        for (rid,) in c.execute(f"SELECT id FROM {table} WHERE uid IS NULL").fetchall():
            c.execute(f"UPDATE {table} SET uid=?, updated=? WHERE id=?", (uuid.uuid4().hex[:16], now(), rid))
    cols = {r[1] for r in c.execute("PRAGMA table_info(books)")}
    if "pos_at" not in cols:
        c.execute("ALTER TABLE books ADD COLUMN pos_at INTEGER DEFAULT 0")
    c.commit()


VOCAB_COLS = ["uid", "book_id", "lang", "word", "lemma", "info", "context", "added", "updated", "deleted"]
MARK_COLS = ["uid", "book_id", "chapter_id", "kind", "sp", "si", "ep", "ei", "color", "note", "quote", "created",
             "updated", "deleted"]


def snapshot():
    return {
        "app": "lector", "schema": 1, "from": "pc", "at": now(),
        "vocab": db.q(f"SELECT {', '.join(VOCAB_COLS)} FROM vocab"),
        "marks": db.q(f"SELECT {', '.join(MARK_COLS)} FROM marks"),
        "positions": db.q("SELECT id book_id, pos_chapter chapter, pos_seg seg, pos_at at FROM books WHERE pos_at > 0"),
    }


def merge(data):
    """Take the other side's rows where they are newer. Returns how many rows changed here."""
    c = db.con()
    changed = 0
    for table, cols in (("vocab", VOCAB_COLS), ("marks", MARK_COLS)):
        for r in data.get(table, []):
            if not r.get("uid"):
                continue
            mine = c.execute(f"SELECT id, updated FROM {table} WHERE uid=?", (r["uid"],)).fetchone()
            if mine and (mine[1] or 0) >= (r.get("updated") or 0):
                continue
            vals = [r.get(k) for k in cols]
            if mine:
                c.execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in cols)} WHERE id=?", vals + [mine[0]])
            else:
                c.execute(f"INSERT INTO {table}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", vals)
            changed += 1
    for p in data.get("positions", []):
        n = c.execute("UPDATE books SET pos_chapter=?, pos_seg=?, pos_at=? WHERE id=? AND COALESCE(pos_at,0) < ?",
                      (p["chapter"], p["seg"], p["at"], p["book_id"], p["at"])).rowcount
        changed += n
    c.commit()
    return changed


def sync():
    """Merge the phone's changes in and publish ours. Quietly does nothing without a phone."""
    d = phone_dir()
    if not d or not d.exists():
        return {"phone": False}
    ensure_columns()
    got = 0
    f = d / "phone.json"
    if f.exists():
        try:
            got = merge(json.loads(f.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            pass
    snap = snapshot()
    body = {k: snap[k] for k in ("vocab", "marks", "positions")}
    last = LOCAL / "pc-last.json"
    LOCAL.mkdir(parents=True, exist_ok=True)
    old = json.loads(last.read_text(encoding="utf-8")) if last.exists() else None
    if old != body:
        # a new file each time (see export): the phone merges the newest pc-*.json and removes the rest
        (d / f"pc-{snap['at']}.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        last.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return {"phone": True, "merged": got, "sent": old != body}
