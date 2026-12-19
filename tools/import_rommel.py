"""One-off: Rommel, Infanterie greift an (1937), from the Internet Archive's OCR text of the
DIGAR (Estonian National Library) scan. Cleans the Fraktur OCR mechanically, has Claude Haiku fix
the remaining OCR errors chunk by chunk, splits at the section headings and saves the book.

    python tools/import_rommel.py path/to/rommel_djvu.txt [--dry]
"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import analyze as A, db, text as T  # noqa: E402

MODEL = "claude-haiku-5-5"
JUNK = re.compile(r"Rahvus|DIGAR|digitaal|raamat|taalar|Eesti|Auyse|nßoy|nBoy|DIGA|Dl GA", re.I)
PARTS = ["I", "II", "III", "IV", "V", "VI"]

SYSTEM = """You repair OCR text of a German book printed in Fraktur in 1937 (Erwin Rommel, "Infanterie greift an").
Return the same passage, corrected, and nothing else.

Fix only OCR damage:
- letters misread in Fraktur: "f" for long s (fo→so, fie→sie, find→sind, fein→sein, Unfere→Unsere, ift→ist), "ü"/"ii", "c"/"e", "rn"/"m", "J"/"I" at a word start, "B"/"V", "G"/"S" and similar; digits for letters; broken umlauts.
- words split across line ends: join them ("Welt- krieges" → "Weltkrieges"); keep real hyphens of compounds ("Infanterie-Offizier").
- delete stray junk: page numbers, single stray letters or symbols at line starts, library watermarks, labels from maps and sketches that interrupt the prose.
Keep everything else exactly: the 1937 spelling (daß, muß, Kompanie, Bataillon), Rommel's wording, abbreviations (MG., W. G. B., Komp., Btl.), numbers, dates, place names. Never summarize, shorten, translate or modernize. If a word is too damaged to restore with confidence, keep it as it is.

Layout of your answer:
- one paragraph per block, blocks separated by one blank line; join a paragraph's lines into one line. Paragraphs can be split across page breaks in the input: rejoin them when the sentence clearly continues.
- a part heading (a Roman numeral and a campaign, e.g. "I. Bewegungskrieg 1914 in Belgien und Nordfrankreich") goes on its own line as "# " + heading.
- a section heading (a short title line standing alone, e.g. "Ausmarsch 1914", "Sturm am 29. Januar 1915", "Gefecht bei Bleid") goes on its own line as "## " + heading. "Betrachtungen: ..." paragraphs are not headings: leave them as paragraphs.
- if the passage starts or ends in the middle of a sentence, keep that fragment as it is (it continues in the next chunk)."""


def mechanical(raw):
    lines = raw.replace("\r\n", "\n").split("\n")
    start = next(i for i, l in enumerate(lines) if l.strip() == "Vorwort")
    end = max(i for i, l in enumerate(lines) if "Opfer zu bringen für Deut" in l)
    out = []
    for l in lines[start:end + 1]:
        s = l.replace("ſ", "s").strip()
        if JUNK.search(s):
            continue
        if s and len(re.sub(r"[^A-Za-zÄÖÜäöüß]", "", s)) < 3 and not re.search(r"[.!?:]$", s):
            continue          # page numbers, stray marks
        out.append(s)
    text = "\n".join(out)
    text = re.sub(r"⸗\s*\n\s*", "", text)          # Fraktur hyphen at a line end: one word
    text = re.sub(r"\n{2,}", "\n\n", text)
    return text


def chunks(text, size=1600):
    blocks, cur, n = [], [], 0
    for para in text.split("\n\n"):
        cur.append(para)
        n += len(para.split())
        if n >= size:
            blocks.append("\n\n".join(cur)); cur, n = [], 0
    if cur:
        blocks.append("\n\n".join(cur))
    return blocks


def fix(chunk, tries=3):
    for _ in range(tries):
        r = A.client().messages.create(model=MODEL, max_tokens=16000, system=SYSTEM,
                                       messages=[{"role": "user", "content": chunk}],
                                       output_config={"effort": "low"})
        A.log_usage(MODEL, r.usage)
        out = next(b.text for b in r.content if b.type == "text").strip()
        if r.stop_reason == "end_turn" and len(out.split()) >= 0.85 * len(chunk.split()):
            return out
    raise RuntimeError(f"chunk came back short: {chunk[:80]!r}")


def build(fixed):
    # rejoin paragraphs cut at chunk borders
    paras = []
    for block in fixed:
        ps = [p.strip() for p in block.split("\n\n") if p.strip()]
        if paras and ps and not paras[-1].startswith("#") and not ps[0].startswith("#") \
                and not re.search(r"[.!?:“\"«»)]$", paras[-1]):
            paras[-1] = paras[-1].rstrip("-") + ("" if paras[-1].endswith("-") else " ") + ps.pop(0)
        paras += ps
    chapters, part, cur = [], "", None
    for p in paras:
        if p.startswith("# "):
            m = re.match(r"#\s*([IVX]+)\.?\s*(.*)", p)
            part = m.group(1) if m else ""
            continue
        if p.startswith("## "):
            title = p[3:].strip()
            cur = {"title": f"{part}. {title}" if part else title, "intro": "", "paras": []}
            chapters.append(cur)
            continue
        if cur is None:
            cur = {"title": "Vorwort", "intro": "", "paras": []}
            chapters.append(cur)
        if p.strip() == "Vorwort":
            continue
        cur["paras"].append(p)
    return [{"title": c["title"], "intro": "", "segs": T.prose_segs(c["paras"])} for c in chapters if c["paras"]]


def main():
    src, dry = Path(sys.argv[1]), "--dry" in sys.argv
    text = mechanical(src.read_text(encoding="utf-8", errors="replace"))
    parts = chunks(text)
    print(f"{len(text.split()):,} words in {len(parts)} chunks", flush=True)
    if dry:
        parts = parts[:2]
    with ThreadPoolExecutor(8) as ex:
        fixed = list(ex.map(fix, parts))
    cache = db.DATA / "cache" / "rommel_fixed.txt"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text("\n\n<<<CHUNK>>>\n\n".join(fixed), encoding="utf-8")
    chs = build(fixed)
    for c in chs:
        print(f"  {c['title']}: {sum(len(s['text'].split()) for s in c['segs']):,} words")
    if dry:
        print(fixed[1][:3000])
        return
    if db.one("SELECT id FROM books WHERE title=?", ("Infanterie greift an",)):
        print("already in the library"); return
    bid = T.save_book("Infanterie greift an", "Erwin Rommel", "de", "prose",
                      "Internet Archive 'infanterie-greift-an' (Voggenreiter, Potsdam 1937; DIGAR scan), "
                      "OCR corrected by Claude Haiku", chs)
    print("saved as book", bid)


if __name__ == "__main__":
    main()
