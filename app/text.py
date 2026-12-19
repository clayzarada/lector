"""Turning texts into books: words, lines and paragraphs, chapters, and the reading-sized chunks Claude analyzes.

A book is stored as chapters of segments. In poetry a segment is one verse line (para=1 starts a new verse
paragraph). In prose a segment is a paragraph, or a piece of a long one (para=0 continues the paragraph).
"""
import html
import re
import zipfile
from pathlib import Path

from . import db

WORD = re.compile(r"[^\W\d_]+(?:[’'\-][^\W\d_]+)*")
SENTENCE_END = re.compile(r"(?<=[.!?;:])[»«\"”“’)]*\s+")
ABBREV = re.compile(r"(?:^|\s)(?:[A-Z][a-z]{0,2}|[IVXLCM]+|[a-z]|usw|bzw|vgl|etc)\.$")
MAX_PROSE_SEG = 60       # words: longer paragraphs are split at sentence ends (or clause ends)
CHUNK_WORDS = 55         # words per analysis call (prose)
CHUNK_LINES = (4, 7)     # verse lines per analysis call: at least, at most


def tokens(text):
    """[[piece, word_number or -1], ...]: the whole text, with words numbered from 0."""
    out, pos, n = [], 0, 0
    for m in WORD.finditer(text):
        if m.start() > pos:
            out.append([text[pos:m.start()], -1])
        out.append([m.group(), n])
        n += 1
        pos = m.end()
    if pos < len(text):
        out.append([text[pos:], -1])
    return out


def words(text):
    return WORD.findall(text)


def chunks(segs, kind):
    """Split a chapter's segments into analysis chunks: [(first idx, last idx), ...] (positions in segs)."""
    out, start, count = [], 0, 0
    for i, s in enumerate(segs):
        if kind == "verse":
            count += 1
            end_of_sentence = re.search(r"[.!?;:][»«\"”“’)]*\s*$", s["text"])
            nxt_para = i + 1 < len(segs) and segs[i + 1]["para"]
            if count >= CHUNK_LINES[1] or (count >= CHUNK_LINES[0] and (end_of_sentence or nxt_para)):
                out.append((start, i))
                start, count = i + 1, 0
        else:
            count += len(words(s["text"]))
            if count >= CHUNK_WORDS:
                out.append((start, i))
                start, count = i + 1, 0
    if start < len(segs):
        if out and kind == "verse" and len(segs) - start < 3:
            out[-1] = (out[-1][0], len(segs) - 1)
        else:
            out.append((start, len(segs) - 1))
    return out


# ---------- building book structures ----------

def split_long(paragraph):
    """A prose paragraph as pieces of at most ~MAX_PROSE_SEG words, cut at sentence ends."""
    if len(words(paragraph)) <= MAX_PROSE_SEG:
        return [paragraph]
    pieces, cur = [], ""
    sents = []
    for sent in SENTENCE_END.split(paragraph):
        # "Cn. Pompeio", "M. Messala", "z. B.", "XII." are abbreviations or numbers, not sentence ends
        if sents and ABBREV.search(sents[-1]):
            sents[-1] += " " + sent
        else:
            sents.append(sent)
    for sent in sents:
        if cur and len(words(cur + " " + sent)) > MAX_PROSE_SEG:
            pieces.append(cur.strip())
            cur = sent
        else:
            cur = f"{cur} {sent}" if cur else sent
    if cur.strip():
        pieces.append(cur.strip())
    return pieces


def prose_segs(paragraphs):
    segs = []
    for p in paragraphs:
        p = re.sub(r"\s+", " ", p).strip()
        if p:
            for i, piece in enumerate(split_long(p)):
                segs.append({"text": piece, "para": 1 if i == 0 else 0})
    return segs


def looks_like_verse(lines):
    """Poetry: most lines short, ending without hyphenation, many starting with a capital letter."""
    body = [l for l in lines if l.strip()]
    if len(body) < 8:
        return False
    short = sum(1 for l in body if len(l.strip()) < 75) / len(body)
    caps = sum(1 for l in body if l.strip()[:1].isupper()) / len(body)
    return short > 0.85 and caps > 0.6


HEADING = re.compile(
    r"^(?:(?:[IVXLC]+|\d+)\.?\s*)?(?:kapitel|chapter|buch|book|liber|gesang|canto|teil|part|capitulum|caput|"
    r"akt|aufzug|szene|scene|abschnitt|brief|epistula|carmen|elegia|satura|ode)\b.{0,50}$"
    r"|^(?:erstes|zweites|drittes|viertes|fünftes|sechstes|siebentes|siebtes|achtes|neuntes|zehntes|elftes|"
    r"zwölftes|[a-zäöü]+zehntes|[a-zäöü]+zigstes)\s+(?:kapitel|buch|gesang)\b.{0,40}$"
    r"|^(?:[IVXLC]+|\d+)\.?$", re.I)


def from_plain(text, kind="auto"):
    """Chapters from plain text: headings on their own line split chapters; otherwise parts of ~2500 words."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text) if kind != "verse" else text
    lines = text.split("\n")
    if kind == "auto":
        kind = "verse" if looks_like_verse(lines) else "prose"
    # headings: short lines matching HEADING with a blank line before them
    chapters, cur = [], {"title": "", "lines": []}
    for i, line in enumerate(lines):
        s = line.strip()
        prev_blank = i == 0 or not lines[i - 1].strip()
        if s and prev_blank and len(s) < 70 and HEADING.match(s):
            if any(l.strip() for l in cur["lines"]):
                chapters.append(cur)
            elif cur["title"]:
                s = f"{cur['title']} · {s}"
            cur = {"title": s, "lines": []}
        else:
            cur["lines"].append(line)
    if any(l.strip() for l in cur["lines"]):
        chapters.append(cur)
    out = []
    for ch in chapters:
        if kind == "verse":
            segs, new_para = [], True
            for l in ch["lines"]:
                if not l.strip():
                    new_para = True
                    continue
                segs.append({"text": l.strip(), "para": 1 if new_para else 0})
                new_para = False
        else:
            paragraphs = re.split(r"\n\s*\n", "\n".join(ch["lines"]))
            segs = prose_segs(paragraphs)
        if segs:
            out.append({"title": ch["title"], "intro": "", "segs": segs})
    if len(out) == 1 and kind == "prose":  # no headings: parts of ~2500 words
        segs, parts, cur, n = out[0]["segs"], [], [], 0
        for s in segs:
            cur.append(s)
            n += len(words(s["text"]))
            if n > 2500 and s is not segs[-1]:
                parts.append(cur)
                cur, n = [], 0
        parts.append(cur)
        if len(parts) > 1:
            out = [{"title": f"Teil {i}", "intro": "", "segs": p} for i, p in enumerate(parts, 1)]
    for i, ch in enumerate(out, 1):
        ch["title"] = ch["title"] or (f"Teil {i}" if len(out) > 1 else "Text")
    return out, kind


def strip_gutenberg(text):
    m = re.search(r"\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG.*?\*\*\*", text, re.I)
    if m:
        text = text[m.end():]
    m = re.search(r"\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG", text, re.I)
    if m:
        text = text[:m.start()]
    return text


def from_pdf(path, kind="auto"):
    import pymupdf
    doc = pymupdf.open(path)
    pages = []
    for page in doc:
        t = page.get_text("text")
        lines = [l for l in t.split("\n") if not re.fullmatch(r"\s*\d{1,4}\s*", l)]  # page numbers
        pages.append("\n".join(lines))
    toc = [(lvl, title, pg) for lvl, title, pg in doc.get_toc() if lvl == 1 and pg >= 1]
    meta = doc.metadata or {}
    if kind == "auto":
        kind = "verse" if looks_like_verse("\n".join(pages).split("\n")) else "prose"

    def body(t):
        if kind == "verse":
            return t
        # PDF lines are layout lines: a paragraph ends at a blank line or a line ending a sentence that is
        # clearly shorter than the others.
        t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)
        lines = t.split("\n")
        width = max((len(l) for l in lines), default=0)
        out = []
        for l in lines:
            out.append(l)
            if l.strip() and len(l.strip()) < width * 0.7 and re.search(r"[.!?:»«\"”]\s*$", l):
                out.append("")
        return "\n".join(out)

    if len(toc) >= 2:
        chapters = []
        for i, (_l, title, pg) in enumerate(toc):
            end = toc[i + 1][2] - 1 if i + 1 < len(toc) else len(pages)
            text = body("\n".join(pages[pg - 1:end]))
            chs, _k = from_plain(text, kind)
            segs = [s for c in chs for s in c["segs"]]
            if segs:
                chapters.append({"title": title.strip(), "intro": "", "segs": segs})
    else:
        chapters, kind = from_plain(body("\n\n".join(pages)), kind)
    return chapters, kind, meta.get("title") or "", meta.get("author") or ""


def html_text(fragment):
    fragment = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", fragment, flags=re.S | re.I)
    fragment = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    fragment = re.sub(r"<[^>]+>", "", fragment)
    return html.unescape(fragment)


def from_epub(path, kind="auto"):
    z = zipfile.ZipFile(path)
    container = z.read("META-INF/container.xml").decode("utf-8", "replace")
    opf_path = re.search(r'full-path="([^"]+)"', container).group(1)
    opf = z.read(opf_path).decode("utf-8", "replace")
    base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
    items = dict(re.findall(r'<item\b[^>]*?id="([^"]+)"[^>]*?href="([^"]+)"', opf))
    items.update({i: h for h, i in re.findall(r'<item\b[^>]*?href="([^"]+)"[^>]*?id="([^"]+)"', opf)})
    spine = re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf)
    title = html.unescape((re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S) or [None, ""])[1]).strip()
    author = html.unescape((re.search(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S) or [None, ""])[1]).strip()
    chapters = []
    for idref in spine:
        href = items.get(idref)
        if not href:
            continue
        try:
            doc = z.read(base + href.split("#")[0]).decode("utf-8", "replace")
        except KeyError:
            continue
        head = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", doc, re.S | re.I)
        ch_title = re.sub(r"\s+", " ", html_text(head.group(1))).strip() if head else ""
        blocks = re.findall(r"<(p|div|h[4-6])\b[^>]*>(.*?)</\1>", doc, re.S | re.I)
        paragraphs = [html_text(b[1]) for b in blocks] or [html_text(doc)]
        if kind == "verse":
            segs = []
            for p in paragraphs:
                for j, l in enumerate(x.strip() for x in p.split("\n") if x.strip()):
                    segs.append({"text": l, "para": 1 if j == 0 else 0})
        else:
            segs = prose_segs(paragraphs)
        if sum(len(words(s["text"])) for s in segs) >= 40:
            chapters.append({"title": ch_title or f"Teil {len(chapters) + 1}", "intro": "", "segs": segs})
    return chapters, (kind if kind != "auto" else "prose"), title, author


# ---------- saving ----------

def save_book(title, author, lang, kind, source, chapters):
    c = db.con()
    cur = c.execute("INSERT INTO books(title, author, lang, kind, source) VALUES(?,?,?,?,?)",
                    (title, author, lang, kind, source))
    book_id = cur.lastrowid
    for ci, ch in enumerate(chapters):
        ch_id = c.execute("INSERT INTO chapters(book_id, idx, title, intro) VALUES(?,?,?,?)",
                          (book_id, ci, ch["title"], ch.get("intro", ""))).lastrowid
        line = 0
        rows = []
        for si, s in enumerate(ch["segs"]):
            line += 1
            rows.append((ch_id, si, s["text"], s.get("para", 0), line))
        c.executemany("INSERT INTO segs(chapter_id, idx, text, para, lineno) VALUES(?,?,?,?,?)", rows)
    c.commit()
    return book_id


def import_file(path, lang, kind="auto", title="", author=""):
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        chapters, kind, t, a = from_pdf(p, kind)
    elif ext == ".epub":
        chapters, kind, t, a = from_epub(p, kind)
    else:
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
        text = strip_gutenberg(text)
        chapters, kind = from_plain(text, kind)
        t, a = "", ""
    if not chapters:
        raise ValueError("No text found in that file. (Scanned PDFs without a text layer can't be read.)")
    return save_book(title or t or p.stem, author or a, lang, kind, p.name, chapters)
