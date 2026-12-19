"""Claude reads a passage and parses every word in context: dictionary form, part of speech, the exact form
(case, number, gender / person, tense, mood), its meaning here, its role in the sentence, plus a line translation.

Results are saved per line, so each passage is paid for once. Claude Haiku keeps this cheap (about $8 for the
whole Ilias, half that as a batch); the quality can be changed in Settings.
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import anthropic

from . import db, text as T


# Settings > Analysis quality: (model, effort)
QUALITY = {"fast": ("claude-haiku-5-5", "low"), "careful": ("claude-haiku-5-5", "medium"),
           "best": ("claude-sonnet-5-5", "medium")}
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}
CASES = ["nom", "gen", "dat", "acc", "abl", "voc", "loc", ""]
POS = ["noun", "proper noun", "verb", "auxiliary verb", "participle", "adjective", "adverb", "pronoun",
       "article", "preposition", "conjunction", "particle", "numeral", "interjection", "other"]
LANG_NAME = {"de": "German", "la": "Latin"}

WORD_SCHEMA = {
    "type": "object",
    "properties": {
        "i": {"type": "integer", "description": "the word's number"},
        "lemma": {"type": "string"},
        "pos": {"type": "string", "enum": POS},
        "grammar": {"type": "string"},
        "case": {"type": "string", "enum": CASES},
        "gloss": {"type": "string"},
        "role": {"type": "string"},
        "note": {"type": "string"},
    },
    "required": ["i", "lemma", "pos", "grammar", "case", "gloss", "role", "note"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {
        "type": "object",
        "properties": {"line": {"type": "integer"}, "translation": {"type": "string"},
                       "words": {"type": "array", "items": WORD_SCHEMA}},
        "required": ["line", "translation", "words"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False,
}

SYSTEM = """You are a reading assistant for an English-speaking learner reading {lang} literature in the original. \
For a passage, you parse every numbered word exactly as it is used in this sentence, so the learner can hover over \
any word and understand it without a dictionary or grammar book.

For each numbered word give:
- lemma: the dictionary form. {lemma_rule}
- pos: part of speech.
- grammar: the exact form here, short and readable, e.g. {grammar_examples}. Empty for words that don't inflect.
- case: the case the word is in here ({cases}), or "" if it has none. For prepositions: the case they govern here.
- gloss: its meaning in this context, in English, 1-5 words.
- role: what it does in the sentence, briefly, e.g. "subject of 'erregte'", "object of 'singe'", \
"goes with 'Göttin'", "governs 'den Hunden'". Empty if trivial.
- note: only when useful: archaic or poetic forms with their modern equivalent, idioms, unusual word order, \
who a mythological or historical name refers to, constructions ({constructions}). Otherwise "".

For each line also give "translation": a faithful, fairly literal English translation of that line \
(where a sentence runs over several lines, translate the part on this line so the lines read on naturally).

Analyze only the lines marked as the passage; the context lines are there so you understand the sentences. \
Return every numbered word of every passage line, in order, with the same numbers."""

# Explanations in Turkish (Settings > Language): same task, Turkish output.
SYSTEM_TR = SYSTEM.replace("an English-speaking learner", "a Turkish-speaking learner").replace(
    "in English, 1-5 words", "in Turkish, 1-5 words").replace(
    "a faithful, fairly literal English translation", "a faithful, fairly literal Turkish translation") + """

Write grammar, gloss, role, note and translation in Turkish (lemma stays in the original language). Use the \
Turkish grammar terms a Turkish learner of German knows, e.g. grammar "belirtme hâli, tekil, eril", "yönelme hâli, \
çoğul", "3. tekil şahıs, Präteritum, bildirme kipi", "2. tekil şahıs emir kipi", "Partizip II", "Konjunktiv II, \
3. tekil", "karşılaştırma derecesi"; German/Latin terms that have no common Turkish name (Konjunktiv, Partizip, \
Präteritum, ablativus absolutus, gerundivum) stay as they are. Role e.g. "'erregte' fiilinin öznesi", \
"'singe' fiilinin nesnesi", "'Göttin' sözcüğüne bağlı", "'den Hunden' öbeğini yönetir"."""

LANG_RULES = {
    "de": dict(
        lemma_rule='Nouns with their article ("der Zorn", "die Göttin"), verbs as the infinitive (separable verbs '
                   'complete: "darstellen"), adjectives in the base form, articles and pronouns as "der"/"er" etc. '
                   'Old spellings: give the modern dictionary form.',
        grammar_examples='"accusative singular masculine", "dative plural", "3rd person singular preterite '
                         'indicative", "2nd person singular imperative", "past participle", "Konjunktiv II, 3rd sg.", '
                         '"comparative"',
        cases="nom, gen, dat, acc; German has only these four, so a word used in direct address is nom",
        constructions="separable verb parts (name the full verb on both parts), Konjunktiv, extended participle "
                      "phrases, genitive objects, dative of interest"),
    "la": dict(
        lemma_rule='Nouns as nominative, genitive and gender ("ira, irae f."), verbs with principal parts '
                   '("cano, canere, cecini, cantum"), adjectives in all genders ("bonus, -a, -um").',
        grammar_examples='"ablative singular feminine", "3rd person plural perfect active indicative", '
                         '"present active participle, nominative singular", "gerundive, accusative singular neuter"',
        cases="nom, gen, dat, acc, abl, voc, loc",
        constructions="ablative absolute, accusative and infinitive, purpose and result clauses, gerund and "
                      "gerundive, uses of the ablative/dative/genitive, elision and poetic word order"),
}

_lock = threading.Lock()
_running = {}   # (chapter_id, start) -> Event
_pool = ThreadPoolExecutor(max_workers=8)


class AIError(Exception):
    pass


def client():
    key = db.api_key()
    if not key:
        raise AIError("No Claude API key yet. Add one under Settings.")
    return anthropic.Anthropic(api_key=key, timeout=600, max_retries=4)


def model_effort():
    return QUALITY.get(db.get_settings().get("quality"), QUALITY["fast"])


def prompt(segs, before, after):
    parts = []
    if before:
        parts.append("Context before (do not analyze):\n" + "\n".join(s["text"] for s in before))
    lines = []
    for n, s in enumerate(segs, 1):
        ws = T.words(s["text"])
        lines.append(f"Line {n}: {s['text']}\nWords: " + " | ".join(f"{i}={w}" for i, w in enumerate(ws)))
    parts.append("Passage:\n" + "\n\n".join(lines))
    if after:
        parts.append("Context after (do not analyze):\n" + "\n".join(s["text"] for s in after))
    return "\n\n".join(parts)


def params(lang, segs, before, after, model, effort):
    rules = LANG_RULES.get(lang, LANG_RULES["de"])
    return dict(model=model, max_tokens=16000, system=(SYSTEM_TR if db.lang() == "tr" else SYSTEM).format(lang=LANG_NAME.get(lang, lang), **rules),
                messages=[{"role": "user", "content": prompt(segs, before, after)}],
                output_config={"format": {"type": "json_schema", "schema": SCHEMA}, "effort": effort})


def log_usage(model, usage, discount=1.0):
    pin, pout = PRICES.get(model, (0, 0))
    cost = (usage.input_tokens * pin + usage.output_tokens * pout) / 1e6 * discount
    db.run("INSERT INTO usage(model, input, output, cost) VALUES(?,?,?,?)",
           (model, usage.input_tokens, usage.output_tokens, cost))


def lines_of(message):
    if message.stop_reason == "refusal":
        raise AIError("Claude declined to analyze this passage.")
    if message.stop_reason == "max_tokens":
        raise AIError("The passage was too long to analyze in one go.")
    return json.loads(next(b.text for b in message.content if b.type == "text"))["lines"]


def call(lang, segs, before, after, model, effort="low"):
    try:
        r = client().messages.create(**params(lang, segs, before, after, model, effort))
    except anthropic.AuthenticationError:
        raise AIError("Claude rejected the API key. Check it under Settings.")
    except anthropic.APIConnectionError:
        raise AIError("Couldn't reach Claude. Check the internet connection.")
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude error {e.status_code}: {getattr(e, 'message', e)}")
    log_usage(model, r.usage)
    return lines_of(r)


LANG_CASES = {"de": {"nom", "gen", "dat", "acc"}}


def fit(seg_text, line, lang="de"):
    """The line's analysis lined up with its words (index = word number); gaps stay None."""
    ws = T.words(seg_text)
    by_i = {}
    allowed = LANG_CASES.get(lang)
    for w in line.get("words", []) if line else []:
        if isinstance(w.get("i"), int) and 0 <= w["i"] < len(ws):
            if allowed and w.get("case") and w["case"] not in allowed:
                w["case"] = "nom" if w["case"] == "voc" else ""
            by_i.setdefault(w["i"], w)
    return {"t": (line or {}).get("translation", ""), "w": [by_i.get(i) for i in range(len(ws))]}


def store(part, lines, model, lang="de"):
    by_n = {l.get("line"): l for l in lines}
    c = db.con()
    for n, s in enumerate(part, 1):
        line = by_n.get(n) or (lines[n - 1] if n - 1 < len(lines) else None)
        c.execute("INSERT OR REPLACE INTO analysis(seg_id, data, model) VALUES(?,?,?)",
                  (s["id"], json.dumps(fit(s["text"], line, lang), ensure_ascii=False), model))
    c.commit()


def chapter_segs(chapter_id):
    return db.q("SELECT id, idx, text, para FROM segs WHERE chapter_id=? ORDER BY idx", (chapter_id,))


def book_of_chapter(chapter_id):
    return db.one("SELECT b.* FROM chapters c JOIN books b ON b.id=c.book_id WHERE c.id=?", (chapter_id,))


def analyze_chunk(chapter_id, start, end, segs=None, lang=None):
    """Analyze segments start..end (positions) of a chapter, unless already done. Returns {seg_id: analysis}."""
    key = (chapter_id, start)
    with _lock:
        ev = _running.get(key)
        mine = ev is None
        if mine:
            ev = _running[key] = threading.Event()
    if not mine:
        ev.wait(300)
        return saved(chapter_id, start, end)
    try:
        segs = segs or chapter_segs(chapter_id)
        part = segs[start:end + 1]
        if len(saved_ids([s["id"] for s in part])) == len(part):
            return saved(chapter_id, start, end)
        lang = lang or book_of_chapter(chapter_id)["lang"]
        model, effort = model_effort()
        try:
            lines = call(lang, part, segs[max(0, start - 3):start], segs[end + 1:end + 3], model, effort)
        except AIError as e:
            if "too long" not in str(e) or end <= start:
                raise
            # The answer ran out of room (Turkish answers are longer): do the passage in two halves.
            mid = (start + end) // 2
            for a, b in ((start, mid), (mid + 1, end)):
                sub = segs[a:b + 1]
                if len(saved_ids([s["id"] for s in sub])) < len(sub):
                    store(sub, call(lang, sub, segs[max(0, a - 3):a], segs[b + 1:b + 3], model, effort), model, lang)
            return saved(chapter_id, start, end)
        store(part, lines, model, lang)
        return saved(chapter_id, start, end)
    finally:
        with _lock:
            _running.pop(key, None)
        ev.set()


def saved_ids(ids):
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    return {r["seg_id"] for r in db.q(f"SELECT seg_id FROM analysis WHERE seg_id IN ({marks})", ids)}


def saved(chapter_id, start=0, end=10 ** 9):
    rows = db.q("SELECT s.id, a.data FROM segs s JOIN analysis a ON a.seg_id=s.id "
                "WHERE s.chapter_id=? AND s.idx BETWEEN ? AND ?", (chapter_id, start, end))
    return {r["id"]: json.loads(r["data"]) for r in rows}


# ---------- a whole book (or chapter) at once ----------

def todo_chunks(book_id, chapter_id=None):
    book = db.one("SELECT * FROM books WHERE id=?", (book_id,))
    chs = db.q("SELECT id FROM chapters WHERE book_id=? ORDER BY idx", (book_id,))
    if chapter_id:  # one chapter id, or a list of them (excerpts)
        want = set(chapter_id) if isinstance(chapter_id, (list, tuple, set)) else {chapter_id}
        chs = [c for c in chs if c["id"] in want]
    todo = []
    for ch in chs:
        segs = chapter_segs(ch["id"])
        have = saved_ids([s["id"] for s in segs])
        for a, b in T.chunks(segs, book["kind"]):
            if not all(s["id"] in have for s in segs[a:b + 1]):
                todo.append((ch["id"], a, b, segs))
    return book, todo


def estimate(book_id, chapter_id=None):
    """Words left to analyze and the rough cost now and as a batch (half price)."""
    _book, todo = todo_chunks(book_id, chapter_id)
    n_words = sum(len(T.words(s["text"])) for _c, a, b, segs in todo for s in segs[a:b + 1])
    model, effort = model_effort()
    pin, pout = PRICES.get(model, (0, 0))
    # measured on the Ilias: output tokens per word (thinking included) at each effort; input ~43 per word
    per_word = {"low": 122, "medium": 230}.get(effort, 160)
    cost = (n_words * per_word * pout + n_words * 43 * pin) / 1e6
    return {"chunks": len(todo), "words": n_words, "cost": round(cost, 2), "batch_cost": round(cost / 2, 2)}


jobs = {}   # book_id -> live job {"done", "total", "errors", "stop", "running", "last_error"}


def start_live(book_id, chapter_id=None):
    """Analyze what's left right away, several passages at a time (full price)."""
    j = jobs.get(book_id)
    if j and j["running"]:
        return j
    book, todo = todo_chunks(book_id, chapter_id)
    j = jobs[book_id] = {"done": 0, "total": len(todo), "errors": 0, "stop": False, "running": True,
                         "last_error": ""}

    def work(item):
        if j["stop"]:
            return
        ch_id, a, b, segs = item
        try:
            analyze_chunk(ch_id, a, b, segs, book["lang"])
        except Exception as e:  # keep going; failed passages are retried when read or on the next run
            j["errors"] += 1
            j["last_error"] = str(e)
            if isinstance(e, AIError) and ("API key" in str(e) or "internet" in str(e)):
                j["stop"] = True
        j["done"] += 1

    def run_all():
        list(_pool.map(work, todo))
        j["running"] = False
    threading.Thread(target=run_all, daemon=True).start()
    return j


# Batches: half price, usually done within an hour (at most 24 h). Tracked in the batches table, so they are
# collected even if the app was closed in between.
def _batch_table():
    db.con().execute("CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, book_id INTEGER, model TEXT, "
                     "count INTEGER, status TEXT, saved INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, "
                     "created TEXT DEFAULT CURRENT_TIMESTAMP)")


def start_batch(book_id, chapter_id=None):
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    _batch_table()
    book, todo = todo_chunks(book_id, chapter_id)
    if not todo:
        return []
    model, effort = model_effort()
    reqs = [Request(custom_id=f"{ch}-{a}-{b}",
                    params=MessageCreateParamsNonStreaming(**params(book["lang"], segs[a:b + 1],
                                                                    segs[max(0, a - 3):a], segs[b + 1:b + 3],
                                                                    model, effort)))
            for ch, a, b, segs in todo]
    ids = []
    for i in range(0, len(reqs), 1000):  # smaller uploads: one huge request can time out
        try:
            mb = client().messages.batches.create(requests=reqs[i:i + 1000])
        except anthropic.APIError as e:
            raise AIError(f"Couldn't start the batch: {getattr(e, 'message', e)}")
        db.run("INSERT INTO batches(id, book_id, model, count, status) VALUES(?,?,?,?,?)",
               (mb.id, book_id, model, len(reqs[i:i + 1000]), mb.processing_status))
        ids.append(mb.id)
    watch_batches()
    return ids


def batch_status(book_id):
    _batch_table()
    return db.q("SELECT * FROM batches WHERE book_id=? ORDER BY created DESC", (book_id,))


def collect(batch_row):
    """Check one batch; when it has ended, save its results. Returns True when it's finished."""
    c = client()
    mb = c.messages.batches.retrieve(batch_row["id"])
    rc = mb.request_counts
    if mb.processing_status != "ended":
        db.run("UPDATE batches SET status=?, saved=? WHERE id=?",
               (mb.processing_status, rc.succeeded + rc.errored, batch_row["id"]))
        return False
    seg_cache, n_ok, n_err = {}, 0, 0
    for res in c.messages.batches.results(batch_row["id"]):
        if res.result.type != "succeeded":
            n_err += 1
            continue
        ch, a, b = map(int, res.custom_id.split("-"))
        segs = seg_cache.get(ch) or seg_cache.setdefault(ch, chapter_segs(ch))
        try:
            log_usage(batch_row["model"], res.result.message.usage, discount=0.5)
            lang = book_of_chapter(ch)["lang"]
            store(segs[a:b + 1], lines_of(res.result.message), batch_row["model"], lang)
            n_ok += 1
        except (AIError, ValueError, KeyError, StopIteration):
            n_err += 1
    db.run("UPDATE batches SET status='done', saved=?, errors=? WHERE id=?", (n_ok, n_err, batch_row["id"]))
    return True


_watching = threading.Event()


def watch_batches():
    """Check unfinished batches every minute in the background until all are collected."""
    _batch_table()
    if _watching.is_set() or not db.q("SELECT 1 FROM batches WHERE status != 'done' LIMIT 1"):
        return
    _watching.set()

    def loop():
        try:
            while True:
                pending = db.q("SELECT * FROM batches WHERE status != 'done'")
                if not pending:
                    return
                for row in pending:
                    try:
                        collect(row)
                    except Exception as e:  # offline for a moment: try again next round
                        db.run("UPDATE batches SET status=? WHERE id=?", (f"waiting: {e}"[:200], row["id"]))
                time.sleep(60)
        finally:
            _watching.clear()
    threading.Thread(target=loop, daemon=True).start()
