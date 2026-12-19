"""Importing books from the web: Zeno.org works (one page per chapter), Project Gutenberg plain text, and any
other page (The Latin Library, Wikisource...) as its main text."""
import hashlib
import re
import time
from urllib.parse import urljoin, urlparse, unquote

import httpx

from . import db, text as T

UA = {"User-Agent": "Lector/1.0 (personal reading app)"}


CACHE = db.DATA / "cache"


def fetch(url, tries=5, cache=False):
    """(text, content type). With cache=True, pages are kept in data/cache so an interrupted import resumes
    without downloading everything again."""
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if cache and f.exists():
        return f.read_text(encoding="utf-8"), "text/html"
    for attempt in range(tries):
        try:
            r = httpx.get(url, headers=UA, follow_redirects=True, timeout=30)
            r.raise_for_status()
            break
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            status = getattr(getattr(e, "response", None), "status_code", 0)
            if attempt == tries - 1 or (400 <= status < 500 and status != 429):
                raise
            time.sleep(5 * (attempt + 1))
    ctype = r.headers.get("content-type", "")
    m = re.search(r"charset=([\w-]+)", ctype) or re.search(rb'charset="?([\w-]+)', r.content[:2000])
    enc = m.group(1) if m else "utf-8"
    enc = enc.decode() if isinstance(enc, bytes) else enc
    try:
        out = r.content.decode(enc, "replace")
    except LookupError:
        out = r.content.decode("utf-8", "replace")
    if cache:
        CACHE.mkdir(parents=True, exist_ok=True)
        f.write_text(out, encoding="utf-8")
    return out, ctype


# ---------- Zeno.org ----------

def zeno_main(page):
    m = re.search(r'<div class="zenoCOMain">(.*?)<div class="zenoCOFooter">', page, re.S)
    if not m:
        return ""
    # page-number links of the printed edition ("[21]") are not part of the text
    return re.sub(r'<a [^>]*class="zenoTXKonk"[^>]*>.*?</a>', "", m.group(1), flags=re.S)


def zeno_chapter(page):
    """{title, intro, segs, kind} from one Zeno text page, or None if it has no text of its own."""
    main = zeno_main(page)
    if not main:
        return None
    head = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", main, re.S)
    title = re.sub(r"\s+", " ", T.html_text(head.group(1))).strip().rstrip(".") if head else ""
    intro = ""
    m = re.search(r'<p>\s*<span class="zenoTXFontsize80"><i>(.*?)</i>', main, re.S)
    if m:
        intro = re.sub(r"\s+", " ", T.html_text(m.group(1))).strip()
    # verse lines are <p class="zenoPLm0n4"> etc.; prose paragraphs are plain <p>; zenoPR/zenoPC are
    # right-aligned/centred lines (dates, signatures). Other classes (recommendation boxes) are not text.
    paras = [(c or "m0", t) for c, t in
             re.findall(r'<p(?: class="zeno(?:PL(m\d+n\d+)|PR|PC)")?>(.*?)</p>', main, re.S)
             if not t.lstrip().startswith('<span class="zenoTXFontsize80">')]
    if not paras:
        return None
    lines = [(cls, re.sub(r"\s+", " ", T.html_text(t)).strip()) for cls, t in paras]
    lines = [(c, t) for c, t in lines if t]
    # Verse lines have a hanging indent (n4/n8) and are short; prose paragraphs are long.
    verse = sum(1 for _c, t in lines if len(t) < 90) > 0.85 * len(lines)
    if verse:
        segs = [{"text": t, "para": 1 if (i == 0 or not c.startswith("m0")) else 0} for i, (c, t) in enumerate(lines)]
    else:
        segs = T.prose_segs([t for _c, t in lines])
    return {"title": title, "intro": intro, "segs": segs, "kind": "verse" if verse else "prose"}


def zeno_children(page, url):
    path = urlparse(url).path.rstrip("/")
    main = zeno_main(page) or page
    out = []
    for href in re.findall(r'href="([^"#?]+)"', main):
        full = urljoin(url, href)
        p = urlparse(full).path
        if p.startswith(path + "/") and p.count("/") == path.count("/") + 1 and full not in out:
            out.append(full)
    return out


def zeno_meta(page):
    og = re.search(r'property="og:title" content="([^"]*)"', page)
    parts = [p.strip() for p in (og.group(1) if og else "").split(",")]
    author = parts[0] if parts else ""
    title = parts[-1] if parts else ""
    return title, author


def zeno_page(url):
    """A Zeno page, pausing after real downloads so Zeno doesn't throttle us."""
    cached = (CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")).exists()
    page, _ = fetch(url, cache=True)
    if not cached:
        time.sleep(1)
    return page


def zeno_collect(url, page, progress, chapters, depth=0):
    """Text pages under a Zeno page, in order, however deeply volumes/parts/acts nest them."""
    own = zeno_chapter(page)
    kids = zeno_children(page, url)
    if own and not kids:
        # a numbered section ("2. Verwertungsprozeß", "a) Schatzbildung") gets its chapter's name in front
        parent = unquote(url.rstrip("/").rsplit("/", 2)[-2]).replace("+", " ") if depth >= 2 else ""
        if parent and re.match(r"(\d+|[a-zA-Z]|[IVX]+)[.)]\s", own["title"]):
            own["title"] = f"{parent} › {own['title']}"
        chapters.append(own)
        return
    if depth > 5:
        return
    start = len(chapters)
    for i, k in enumerate(kids):
        progress(f"Downloading {unquote(k.rsplit('/', 1)[-1]).replace('+', ' ')} ({len(chapters)} chapters so far)")
        zeno_collect(k, zeno_page(k), progress, chapters, depth + 1)
    # Zeno cuts long sections into pages named "1", "11", "21" (sections 1-10, 11-20, ...): name them after
    # their section, "Von alten und neuen Tafeln 1–10"
    mine = chapters[start:]
    if mine and all(c["title"].isdigit() for c in mine):
        name = unquote(url.rstrip("/").rsplit("/", 1)[-1]).replace("+", " ")
        if name.isdigit() or len(mine) == len(chapters):  # the whole work: no section name to give
            name = "Abschnitte"
        for j, c in enumerate(mine):
            end = f"–{int(mine[j + 1]['title']) - 1}" if j + 1 < len(mine) else "ff."
            c["title"] = f"{name} {c['title']}{end}"


def import_zeno(url, progress):
    page = zeno_page(url)
    title, author = zeno_meta(page)
    chapters = []
    zeno_collect(url, page, progress, chapters)
    if not chapters:
        raise ValueError("No text found on that Zeno.org page.")
    kinds = [c["kind"] for c in chapters]
    kind = max(set(kinds), key=kinds.count)
    return title, author, kind, chapters


# ---------- The Latin Library ----------

ROMAN = {"PRIMVS": "I", "SECVNDVS": "II", "TERTIVS": "III", "QVARTVS": "IV", "QVINTVS": "V", "SEXTVS": "VI",
         "SEPTIMVS": "VII", "OCTAVVS": "VIII", "NONVS": "IX", "DECIMVS": "X", "VNDECIMVS": "XI",
         "DVODECIMVS": "XII"}


def latin_chapter(page, kind="auto"):
    """{title, intro, segs, kind} from one Latin Library page. Chapter numbers ("[12]") stay at the start of
    their paragraph (the reader shows them in the margin); the small section numbers are dropped."""
    body = re.search(r'<div class="page_wrapper">(.*?)(?:<div class="footer">|</body>)', page, re.S | re.I)
    body = body.group(1) if body else page
    head = re.search(r"<h1>(.*?)</h1>", body, re.S | re.I)
    title = re.sub(r"\s+", " ", T.html_text(head.group(1))).strip() if head else page_title(page)
    m = re.search(r"\bLIBER\s+(\w+)", title.upper())
    if m and m.group(1) in ROMAN:
        title = f"Liber {ROMAN[m.group(1)]}"
    body = re.sub(r'<p class="internal_navigation">.*?</p>', "", body, flags=re.S | re.I)
    body = re.sub(r"<font size=\"?2\"?>\s*\d+\s*</font>", "", body, flags=re.I)  # section numbers
    body = re.sub(r"<h1>.*?</h1>", "", body, flags=re.S | re.I)
    blocks = [T.html_text(b) for b in re.findall(r"<p\b[^>]*>(.*?)</p>", body, re.S | re.I)]
    blocks = [b.strip() for b in blocks if b.strip()]
    lines = [l.strip() for b in blocks for l in b.split("\n") if l.strip()]
    if kind == "auto":
        kind = "verse" if T.looks_like_verse(lines) else "prose"
    if kind == "verse":
        segs = []
        for b in blocks:
            for j, l in enumerate(x.strip() for x in b.split("\n") if x.strip()):
                segs.append({"text": l, "para": 1 if j == 0 else 0})
    else:
        segs = T.prose_segs([re.sub(r"\[\s*(\d+)\s*\]\s*", r"[\1] ", b) for b in blocks])
    return {"title": title, "intro": "", "segs": segs, "kind": kind}


def import_latinlibrary(url, kind, progress):
    """One page, or a whole work when given its first book (gall1.shtml, aen1.shtml): later books are found by
    counting up until a page is missing."""
    m = re.match(r"(.*?/)([a-z]+)1\.s?html$", url, re.I)
    urls = [url]
    if m:
        n = 2
        while True:
            nxt = f"{m.group(1)}{m.group(2)}{n}.shtml"
            try:
                r = httpx.head(nxt, headers=UA, follow_redirects=True, timeout=20)
            except httpx.TransportError:
                break
            if r.status_code != 200:
                break
            urls.append(nxt)
            n += 1
    chapters = []
    for i, u in enumerate(urls):
        progress(f"Downloading book {i + 1} of {len(urls)}")
        ch = latin_chapter(fetch(u, cache=True)[0], kind)
        if ch["segs"]:
            chapters.append(ch)
        time.sleep(0.5)
    if not chapters:
        raise ValueError("No text found on that page.")
    first = fetch(urls[0], cache=True)[0]
    t = page_title(first)
    author, _, title = t.partition(":")
    title = re.sub(r"\s+[IVXLC]+$", "", title.strip()) if len(chapters) > 1 else title.strip()
    kinds = [c["kind"] for c in chapters]
    return title or t, author.strip(), max(set(kinds), key=kinds.count), chapters


# ---------- anything else ----------

def page_title(page):
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    return re.sub(r"\s+", " ", T.html_text(m.group(1))).strip() if m else ""


def import_url(url, kind="auto", progress=lambda m: None):
    """(title, author, kind, chapters) for a URL."""
    host = urlparse(url).netloc.lower()
    if "zeno.org" in host:
        return import_zeno(url, progress)
    if "thelatinlibrary.com" in host:
        return import_latinlibrary(url, kind, progress)
    progress("Downloading")
    page, ctype = fetch(url)
    if "text/plain" in ctype or url.endswith(".txt") or ".txt." in url:
        chapters, kind = T.from_plain(T.strip_gutenberg(page), kind)
        return "", "", kind, chapters
    title = page_title(page)
    body = re.search(r"<body[^>]*>(.*)</body>", page, re.S | re.I)
    body = body.group(1) if body else page
    body = re.sub(r"<(nav|header|footer|table)\b.*?</\1>", "", body, flags=re.S | re.I)
    body = re.sub(r"</?(p|div|h[1-6]|li|blockquote)\b[^>]*>", "\n\n", body, flags=re.I)
    chapters, kind = T.from_plain(T.html_text(body), kind)
    return title, "", kind, chapters
