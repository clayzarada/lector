"""Lector: a reader for German and Latin books where every word explains itself on hover."""
import csv
import io
import json
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analyze, db, dictionary, pack, phone, sources, text as T, update

VERSION = "1.5.1"
app = FastAPI(title="Lector")
STATIC = db.ROOT / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
LANGS = {"de": "German", "la": "Latin"}


@app.middleware("http")
async def no_stale_files(request, call_next):
    # The app's own files change with updates: make the window check for a newer copy every time.
    r = await call_next(request)
    if request.url.path.startswith("/static/") and "/vendor/" not in request.url.path:
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.on_event("startup")
def startup():
    db.con()
    phone.ensure_columns()
    threading.Thread(target=phone_loop, daemon=True).start()
    try:
        analyze.watch_batches()
    except Exception:
        pass
    update.maybe_start_starter()  # a new Turkish library: fetch the starter books in the background


def phone_loop():
    # Keep the phone's saved words, marks and reading places in step (through Cross Device), once a minute.
    import time
    while True:
        try:
            phone.sync()
        except Exception:
            pass
        time.sleep(60)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/version")
def version():
    return {"version": VERSION}


@app.get("/api/update")
def update_status():
    return update.status()


@app.get("/api/starter")
def starter_status():
    return update.starter()


def fail(e):
    raise HTTPException(400, str(e))


# ---------- library ----------

def progress(book_id):
    r = db.one("SELECT COUNT(*) total, COUNT(a.seg_id) done FROM segs s JOIN chapters c ON c.id=s.chapter_id "
               "LEFT JOIN analysis a ON a.seg_id=s.id WHERE c.book_id=?", (book_id,))
    return r["done"], r["total"]


@app.get("/api/books")
def books():
    out = []
    for b in db.q("SELECT * FROM books ORDER BY COALESCE(opened, added) DESC"):
        done, total = progress(b["id"])
        ch = db.one("SELECT COUNT(*) n FROM chapters WHERE book_id=?", (b["id"],))["n"]
        out.append({**b, "analyzed": done, "lines": total, "chapters": ch})
    return out


@app.get("/api/books/{book_id}")
def book(book_id: int):
    b = db.one("SELECT * FROM books WHERE id=?", (book_id,))
    if not b:
        raise HTTPException(404, "No such book")
    chs = db.q("SELECT c.id, c.idx, c.title, c.intro, COUNT(s.id) lines, COUNT(a.seg_id) analyzed "
               "FROM chapters c JOIN segs s ON s.chapter_id=c.id LEFT JOIN analysis a ON a.seg_id=s.id "
               "WHERE c.book_id=? GROUP BY c.id ORDER BY c.idx", (book_id,))
    db.run("UPDATE books SET opened=CURRENT_TIMESTAMP WHERE id=?", (book_id,))
    return {**b, "chapters": chs}


class BookEdit(BaseModel):
    title: str | None = None
    author: str | None = None
    lang: str | None = None


@app.patch("/api/books/{book_id}")
def edit_book(book_id: int, e: BookEdit):
    for k, v in e.model_dump(exclude_none=True).items():
        db.run(f"UPDATE books SET {k}=? WHERE id=?", (v.strip(), book_id))
    return {"ok": True}


@app.delete("/api/books/{book_id}")
def delete_book(book_id: int):
    c = db.con()
    c.execute("DELETE FROM analysis WHERE seg_id IN (SELECT s.id FROM segs s JOIN chapters ch ON ch.id=s.chapter_id "
              "WHERE ch.book_id=?)", (book_id,))
    c.execute("DELETE FROM segs WHERE chapter_id IN (SELECT id FROM chapters WHERE book_id=?)", (book_id,))
    c.execute("DELETE FROM chapters WHERE book_id=?", (book_id,))
    c.execute("DELETE FROM marks WHERE book_id=?", (book_id,))
    c.execute("DELETE FROM books WHERE id=?", (book_id,))
    c.commit()
    return {"ok": True}


class Position(BaseModel):
    chapter: int
    seg: int


@app.post("/api/books/{book_id}/position")
def position(book_id: int, p: Position):
    db.run("UPDATE books SET pos_chapter=?, pos_seg=?, pos_at=? WHERE id=?", (p.chapter, p.seg, phone.now(), book_id))
    return {"ok": True}


@app.get("/api/chapters/{chapter_id}")
def chapter(chapter_id: int):
    ch = db.one("SELECT * FROM chapters WHERE id=?", (chapter_id,))
    if not ch:
        raise HTTPException(404, "No such chapter")
    b = db.one("SELECT kind, lang FROM books WHERE id=?", (ch["book_id"],))
    segs = analyze.chapter_segs(chapter_id)
    return {**ch, "kind": b["kind"], "lang": b["lang"],
            "segs": [{"id": s["id"], "idx": s["idx"], "para": s["para"], "tokens": T.tokens(s["text"])} for s in segs],
            "chunks": T.chunks(segs, b["kind"]), "analysis": analyze.saved(chapter_id)}


@app.post("/api/chapters/{chapter_id}/chunks/{n}")
def analyze_chunk(chapter_id: int, n: int):
    segs = analyze.chapter_segs(chapter_id)
    b = analyze.book_of_chapter(chapter_id)
    chunks = T.chunks(segs, b["kind"])
    if not 0 <= n < len(chunks):
        raise HTTPException(404, "No such passage")
    a, z = chunks[n]
    try:
        return analyze.analyze_chunk(chapter_id, a, z, segs, b["lang"])
    except analyze.AIError as e:
        fail(e)


@app.get("/api/lookup")
def lookup(w: str, lang: str = "de"):
    if lang == "de":
        return dictionary.lookup(w, 3)
    return []


class Ask(BaseModel):
    seg_id: int
    word: str = ""
    question: str


@app.post("/api/ask")
def ask(a: Ask):
    """A free question about a word or line ("why dative here?"), answered in context."""
    s = db.one("SELECT s.*, c.book_id FROM segs s JOIN chapters c ON c.id=s.chapter_id WHERE s.id=?", (a.seg_id,))
    if not s:
        raise HTTPException(404, "No such line")
    b = db.one("SELECT * FROM books WHERE id=?", (s["book_id"],))
    around = db.q("SELECT text FROM segs WHERE chapter_id=? AND idx BETWEEN ? AND ? ORDER BY idx",
                  (s["chapter_id"], s["idx"] - 4, s["idx"] + 4))
    model, _effort = analyze.model_effort()
    prompt = (f"I'm reading {b['title']} ({LANGS.get(b['lang'], b['lang'])}). The passage:\n\n"
              + "\n".join(r["text"] for r in around) + f"\n\nThe line I'm on: {s['text']}\n"
              + (f"The word I'm asking about: {a.word}\n" if a.word else "") + f"\nMy question: {a.question}")
    try:
        r = analyze.client().messages.create(
            model=model, max_tokens=4000, output_config={"effort": "low"},
            system=("You help a Turkish-speaking learner read literature in the original language. Answer in "
                    "Turkish." if db.lang() == "tr" else "You help an English-speaking learner read literature in "
                    "the original language.") + " Answer the question about this passage directly and briefly "
                   "(a few sentences), explaining the grammar in plain words. No preamble.",
            messages=[{"role": "user", "content": prompt}])
    except analyze.AIError as e:
        fail(e)
    except Exception as e:
        fail(f"Claude error: {e}")
    analyze.log_usage(model, r.usage)
    return {"answer": "".join(blk.text for blk in r.content if blk.type == "text")}


# ---------- importing ----------
jobs = {}


def run_job(fn):
    jid = uuid.uuid4().hex[:10]
    jobs[jid] = {"status": "Starting", "done": False, "error": "", "book_id": None}

    def go():
        try:
            jobs[jid]["book_id"] = fn(lambda m: jobs[jid].update(status=m))
        except Exception as e:
            jobs[jid]["error"] = str(e) or e.__class__.__name__
        jobs[jid]["done"] = True
    threading.Thread(target=go, daemon=True).start()
    return {"job": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    return jobs.get(jid) or {"done": True, "error": "Unknown job"}


@app.post("/api/import/file")
def import_file(file: UploadFile = File(...), lang: str = Form("de"), kind: str = Form("auto"),
                title: str = Form(""), author: str = Form("")):
    suffix = Path(file.filename or "book.txt").suffix.lower() or ".txt"
    if suffix == pack.EXT:  # a library pack: several prepared books at once
        tmp = Path(tempfile.mkdtemp()) / ("pack" + suffix)
        tmp.write_bytes(file.file.read())

        def add_pack(progress):
            res = pack.import_pack(tmp, progress)
            if not res["imported"]:
                raise ValueError("The books in this pack are already in your library.")
            return res["imported"][0]
        return run_job(add_pack)
    if suffix not in (".txt", ".pdf", ".epub", ".md", ".text"):
        fail("Lector reads .txt, .pdf and .epub files.")
    tmp = Path(tempfile.mkdtemp()) / (Path(file.filename).stem[:80] + suffix)
    tmp.write_bytes(file.file.read())

    def work(progress):
        progress("Reading the file")
        return T.import_file(tmp, lang, kind, title.strip(), author.strip())
    return run_job(work)


class UrlImport(BaseModel):
    url: str
    lang: str = "de"
    kind: str = "auto"
    title: str = ""
    author: str = ""


@app.post("/api/import/url")
def import_url(u: UrlImport):
    url = u.url.strip()
    if not re.match(r"https?://", url):
        fail("That doesn't look like a web address.")

    def work(progress):
        t, a, kind, chapters = sources.import_url(url, u.kind, progress)
        if not chapters:
            raise ValueError("No text found at that address.")
        return T.save_book(u.title.strip() or t or "Untitled", u.author.strip() or a, u.lang, kind, url, chapters)
    return run_job(work)


class PasteImport(BaseModel):
    text: str
    title: str = ""
    author: str = ""
    lang: str = "de"
    kind: str = "auto"


@app.post("/api/import/paste")
def import_paste(p: PasteImport):
    chapters, kind = T.from_plain(p.text, p.kind)
    if not chapters:
        fail("There's no text to import.")
    bid = T.save_book(p.title.strip() or "Pasted text", p.author.strip(), p.lang, kind, "pasted", chapters)
    return {"book_id": bid}


# ---------- preparing a whole book ahead of time ----------

@app.get("/api/books/{book_id}/prepare")
def prepare_status(book_id: int, chapter: int | None = None):
    j = analyze.jobs.get(book_id)
    done, total = progress(book_id)
    return {"estimate": analyze.estimate(book_id, chapter), "live": j, "batches": analyze.batch_status(book_id),
            "analyzed": done, "lines": total, "quality": analyze.model_effort()}


class Prepare(BaseModel):
    mode: str = "batch"
    chapter: int | None = None


@app.post("/api/books/{book_id}/prepare")
def prepare(book_id: int, p: Prepare):
    try:
        if p.mode == "batch":
            return {"batches": analyze.start_batch(book_id, p.chapter)}
        return {"live": analyze.start_live(book_id, p.chapter)}
    except analyze.AIError as e:
        fail(e)


@app.post("/api/books/{book_id}/prepare/stop")
def prepare_stop(book_id: int):
    j = analyze.jobs.get(book_id)
    if j:
        j["stop"] = True
    return {"ok": True}


# ---------- saved words ----------

class Word(BaseModel):
    book_id: int
    lang: str
    word: str
    lemma: str = ""
    info: dict = {}
    context: str = ""


@app.get("/api/vocab")
def vocab():
    return [{**r, "info": json.loads(r["info"] or "{}")} for r in
            db.q("SELECT v.*, b.title book FROM vocab v LEFT JOIN books b ON b.id=v.book_id WHERE NOT v.deleted "
                 "ORDER BY v.added DESC, v.id DESC")]


@app.post("/api/vocab")
def add_word(w: Word):
    old = db.one("SELECT id, deleted FROM vocab WHERE lemma=? AND lang=? AND book_id=?", (w.lemma or w.word, w.lang, w.book_id))
    if old and not old["deleted"]:
        return {"id": old["id"], "existing": True}
    if old:
        db.run("UPDATE vocab SET deleted=0, updated=?, word=?, info=?, context=? WHERE id=?",
               (phone.now(), w.word, json.dumps(w.info, ensure_ascii=False), w.context, old["id"]))
        return {"id": old["id"]}
    vid = db.run("INSERT INTO vocab(book_id, lang, word, lemma, info, context, uid, updated) VALUES(?,?,?,?,?,?,?,?)",
                 (w.book_id, w.lang, w.word, w.lemma or w.word, json.dumps(w.info, ensure_ascii=False), w.context,
                  uuid.uuid4().hex[:16], phone.now()))
    return {"id": vid}


@app.delete("/api/vocab/{vid}")
def delete_word(vid: int):
    db.run("UPDATE vocab SET deleted=1, updated=? WHERE id=?", (phone.now(), vid))
    return {"ok": True}


@app.get("/api/vocab.csv")
def vocab_csv(lang: str = ""):
    """Front: the word as met, its dictionary form; back: meaning, grammar, the line it came from.
    Imports into Anki or Deutsch lernen's flashcards."""
    out = io.StringIO()
    w = csv.writer(out)
    for v in vocab():
        if lang and v["lang"] != lang:
            continue
        i = v["info"]
        front = v["lemma"] if v["lemma"] == v["word"] else f"{v['lemma']} ({v['word']})"
        back = "; ".join(x for x in (i.get("gloss"), i.get("grammar"), i.get("dict")) if x)
        w.writerow([front, back, v["context"]])
    return Response(out.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="lector-words.csv"'})


# ---------- marks: highlights, notes, bookmarks ----------

class Mark(BaseModel):
    book_id: int
    chapter_id: int
    kind: str = "highlight"          # highlight (may carry a note) or bookmark
    sp: int                          # first word: line position and word index in the chapter
    si: int = -1
    ep: int | None = None            # last word
    ei: int = -1
    color: str | None = None
    note: str = ""
    quote: str = ""


class MarkEdit(BaseModel):
    color: str | None = None
    note: str | None = None


@app.get("/api/books/{book_id}/marks")
def marks(book_id: int):
    return db.q("SELECT m.*, c.idx ch_idx, c.title ch_title FROM marks m JOIN chapters c ON c.id=m.chapter_id "
                "WHERE m.book_id=? AND NOT m.deleted ORDER BY c.idx, m.sp, m.si", (book_id,))


@app.post("/api/marks")
def add_mark(m: Mark):
    if m.kind not in ("highlight", "bookmark"):
        fail("Unknown kind of mark")
    if m.kind == "bookmark":
        old = db.one("SELECT id FROM marks WHERE kind='bookmark' AND chapter_id=? AND sp=? AND NOT deleted", (m.chapter_id, m.sp))
        if old:
            return db.one("SELECT * FROM marks WHERE id=?", (old["id"],))
    mid = db.run("INSERT INTO marks(book_id, chapter_id, kind, sp, si, ep, ei, color, note, quote, uid, updated) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (m.book_id, m.chapter_id, m.kind, m.sp, m.si, m.sp if m.ep is None else m.ep, m.ei,
                  m.color, m.note.strip(), m.quote.strip()[:600], uuid.uuid4().hex[:16], phone.now()))
    return db.one("SELECT * FROM marks WHERE id=?", (mid,))


@app.patch("/api/marks/{mid}")
def edit_mark(mid: int, e: MarkEdit):
    if e.color is not None:
        db.run("UPDATE marks SET color=?, updated=? WHERE id=?", (e.color, phone.now(), mid))
    if e.note is not None:
        db.run("UPDATE marks SET note=?, updated=? WHERE id=?", (e.note.strip(), phone.now(), mid))
    return db.one("SELECT * FROM marks WHERE id=?", (mid,))


@app.delete("/api/marks/{mid}")
def delete_mark(mid: int):
    db.run("UPDATE marks SET deleted=1, updated=? WHERE id=?", (phone.now(), mid))
    return {"ok": True}


# ---------- phone ----------

@app.get("/api/phone")
def phone_status():
    d = phone.phone_dir()
    return {"found": bool(d), "path": str(d) if d else "", "sent": phone.sent_at()}


@app.post("/api/phone/sync")
def phone_sync():
    return phone.sync()


@app.post("/api/phone/send")
def phone_send():
    if not phone.phone_dir():
        fail("Lector can't see your phone. Open Windows Settings > Bluetooth & devices > Mobile devices and "
             "turn on access to the phone's files (Cross Device).")

    def work(progress):
        progress("Building the phone's copy of the library…")
        phone.export(progress)
        phone.sync()
        return None
    return run_job(work)


# ---------- settings ----------

def key_status():
    k = db.api_key()
    return {"has_key": bool(k), "key_hint": f"…{k[-4:]}" if k else ""}


@app.get("/api/settings")
def settings():
    spent = db.one("SELECT COALESCE(SUM(cost),0) total, COALESCE(SUM(CASE WHEN at >= date('now','start of month') "
                   "THEN cost END),0) month FROM usage")
    return {**db.get_settings(), **key_status(), "spent": spent, "version": VERSION,
            "platform": __import__("sys").platform}


@app.post("/api/settings")
def save_settings(values: dict):
    key = (values.pop("api_key", "") or "").strip()
    if key:
        env = db.ENV
        env.parent.mkdir(parents=True, exist_ok=True)
        lines = [l for l in (env.read_text(encoding="utf-8").splitlines() if env.exists() else [])
                 if not l.startswith("ANTHROPIC_API_KEY=")]
        env.write_text("\n".join(lines + [f"ANTHROPIC_API_KEY={key}"]) + "\n", encoding="utf-8")
        os.environ["ANTHROPIC_API_KEY"] = key
    db.set_settings(values)
    return settings()
