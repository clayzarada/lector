"""The offline dictionaries (German from Deutsch lernen's Wiktionary build): instant, free look-ups.

Shown in the word popup next to Claude's reading, and on their own for passages not analyzed yet.

lookup("Männer") finds "der Mann, die Männer: man, husband" without any AI call. Inflected forms point to their
dictionary form, and unknown compound nouns are split ("Fußballspieler" = Fußball + der Spieler), so they get their
gender and plural from the last part, the way German works.
"""
import functools
import json
import re
import sqlite3
import threading

from .db import ROOT

DICT_DIR = ROOT / "static" / "vendor" / "dict"
PATH = DICT_DIR / "de.sqlite"
ARTICLE = {"m": "der", "f": "die", "n": "das", "pl": "die"}
POS_NAME = {"noun": "noun", "verb": "verb", "adj": "adjective", "adv": "adverb", "prep": "preposition",
            "conj": "conjunction", "pron": "pronoun", "det": "determiner", "article": "article", "num": "number",
            "particle": "particle", "intj": "interjection", "postp": "postposition", "contraction": "contraction"}
_local = threading.local()


_AVAILABLE = False


def available():
    # Checked on every look-up, so remember a yes (the file never goes away while the app runs).
    global _AVAILABLE
    _AVAILABLE = _AVAILABLE or PATH.exists()
    return _AVAILABLE


def _con():
    con = getattr(_local, "con", None)
    if con is None:
        con = sqlite3.connect(f"file:{PATH}?mode=ro", uri=True, check_same_thread=False)
        con.row_factory = sqlite3.Row
        _local.con = con
    return con


def _entry(r, via=None):
    g = (r["gender"] or "").split(",")[0]
    e = {"word": r["word"], "pos": r["pos"], "pos_name": POS_NAME.get(r["pos"], r["pos"]),
         "gender": g, "genders": [x for x in (r["gender"] or "").split(",") if x],
         "article": ARTICLE.get(g, "") if r["pos"] == "noun" else "",
         "plural": r["plural"] or "", "genitive": r["gen"] or "",
         "info": json.loads(r["info"]) if r["info"] else {}, "meanings": json.loads(r["glosses"]),
         "rank": r["rank"]}
    e["short"] = short(e["meanings"])
    if via and via != r["word"]:
        e["form"] = via
    e["forms_text"] = forms_text(e)
    return e


def short(meanings, n=2):
    """The first meanings without Wiktionary's long explanations in brackets, for flashcards and word lists:
    "computer (programmable electronic device that...)" -> "computer"."""
    out = []
    for m in meanings[:n]:
        m = re.sub(r"\s*\([^()]{18,}\)", "", m).strip(" ;,")
        if m and m not in out:
            out.append(m)
    return "; ".join(out)


def forms_text(e):
    i = e["info"]
    if e["pos"] == "verb" and (i.get("praet") or i.get("pp")):
        # Motion verbs often take both (ist gefahren / hat das Auto gefahren): show both, in Wiktionary's order.
        aux = "/".join({"haben": "hat", "sein": "ist"}[a] for a in (i.get("aux") or "haben").split(" / ") if a in ("haben", "sein")) or "hat"
        parts = [p for p in (i.get("pres3") and f"er {i['pres3']}", i.get("praet"), i.get("pp") and f"{aux} {i['pp']}") if p]
        return ", ".join(parts)
    if e["pos"] == "adj" and i.get("comp"):
        return ", ".join(p for p in (i["comp"], i.get("sup")) if p)
    if e["pos"] == "noun" and (e["plural"] or e["genitive"]):
        gen = e["genitive"] and e["gender"] in ("m", "n") and f"des {e['genitive']}"
        return ", ".join(p for p in (gen, e["plural"] and f"die {e['plural']}") if p)
    return ""


def _clean(word):
    return re.sub(r"^[^\wäöüÄÖÜß]+|[^\wäöüÄÖÜß]+$", "", word or "").strip()


def _ranked(w):
    """The dictionary rows for a cleaned word, best match first."""
    rows = _con().execute(
        "SELECT w.*, f.form AS via FROM form f JOIN word w ON w.id = f.word_id WHERE f.form = ? "
        "UNION SELECT w.*, w.word AS via FROM word w WHERE w.word = ? COLLATE NOCASE", (w, w)).fetchall()

    def score(r):
        # Same capitalization first (Haus is the noun, haus a verb form), then the more common word
        # (schönen is far more often schön than the rare verb schönen).
        # A capitalized word that is itself a noun entry wins over a noun it's a form of (Lehrerin, not Lehrer).
        return (r["via"] == w, w[:1].isupper() and r["word"] == w, -(r["rank"] or 10 ** 6))
    return sorted(rows, key=score, reverse=True)


def lookup(word, limit=4):
    """Entries for a word as it appears in a text, best match first. [] if nothing is known."""
    if not available():
        return []
    w = _clean(word)
    if not w:
        return []
    seen, out = set(), []
    for r in _ranked(w):
        if r["id"] not in seen:
            seen.add(r["id"])
            out.append(_entry(r, r["via"]))
    if not out and w[:1].isupper():
        c = compound(w)
        if c:
            out.append(c)
    return out[:limit]


def compound(w):
    """An unknown capitalized word read as a compound noun: its last part decides gender and plural."""
    for i in range(1, len(w) - 3):
        head = w[i:].capitalize()
        # The NOCASE term lets SQLite use the word index (word_i is NOCASE); the plain "=" then keeps the exact
        # match. Without it every try scanned all 78,000 words (about 25 ms each, seconds for one long text).
        r = _con().execute("SELECT * FROM word WHERE word = ? COLLATE NOCASE AND word = ? AND pos = 'noun' "
                           "AND gender != '' ORDER BY rank LIMIT 1", (head, head)).fetchone()
        if r:
            e = _entry(r)
            first = w[:i]
            joint = first.rstrip("s") if first.endswith("s") and len(first) > 3 else first
            e.update(word=w, form=None, compound=[first, head],
                     plural=(w[:i] + e["plural"].lower()) if e["plural"] else "",
                     genitive=(w[:i] + e["genitive"].lower()) if e["genitive"] else "",
                     meanings=[f"compound: {first} + {e['article']} {head} ({e['meanings'][0]})"] + [])
            first_e = lookup(joint, 1) or lookup(first, 1)
            if first_e:
                e["meanings"].append(f"{first}: {first_e[0]['meanings'][0]}")
            e["forms_text"] = forms_text(e)
            return e
    return None
