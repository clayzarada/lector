"""One-off: the December 2026 reading list (Goethe, Nietzsche, Spengler, Jünger, Marx, Clausewitz; Livy, Vergil,
Tacitus, Seneca, Cicero) into the library. Books already in the library (same title) are skipped.

    python tools/import_set.py            import everything
    python tools/import_set.py --dry      only download and show what would be saved
"""
import re
import sys

sys.path.insert(0, __file__.rsplit("tools", 1)[0])
from app import db, sources as S, text as T  # noqa: E402

KAPITAL = "Philosophie/M/Marx,+Karl/Das+Kapital/I.+Band%3A+Der+Produktionsproze%C3%9F+des+Kapitals"
DRY = "--dry" in sys.argv
LL = "https://www.thelatinlibrary.com/"
ZENO = "http://www.zeno.org/"
say = lambda m: print(m, flush=True)  # noqa: E731


def words(chs):
    return sum(len(T.words(s["text"])) for c in chs for s in c["segs"])


def save(title, author, lang, kind, source, chs):
    chs = [c for c in chs if c["segs"]]
    if db.one("SELECT id FROM books WHERE title=?", (title,)):
        say(f"-- already there: {title}")
        return
    say(f"== {author}: {title} | {kind} | {len(chs)} chapters | {words(chs)} words")
    for c in chs:
        say(f"     {len(T.words(' '.join(s['text'] for s in c['segs']))):6}  {c['title'][:80]}")
    if not DRY:
        T.save_book(title, author, lang, kind, source, chs)


# ---------- Zeno.org ----------

def zeno(path, title, author):
    url = ZENO + path
    _t, _a, kind, chs = S.import_zeno(url, say)
    save(title, author, "de", kind, f"Zeno.org: {url} (gemeinfrei)", chs)


# ---------- Jünger (Project Gutenberg #34099, 3rd ed., Berlin 1922) ----------

def juenger():
    url = "https://www.gutenberg.org/cache/epub/34099/pg34099.txt"
    raw = T.strip_gutenberg(S.fetch(url)[0]).replace("\r\n", "\n")
    toc = raw.split("Inhaltsverzeichnis.", 1)[1]
    names = [l.strip() for l in toc.strip().split("\n\n\n")[0].split("\n") if l.strip()]
    # chapter headings stand alone on a line, with a full stop: "Orainville."
    marks = []
    for n in names:
        m = re.search(r"\n\n" + re.escape(n) + r"\.\n\n", raw)
        if m:
            marks.append((m.start(), m.end(), n))
    marks.sort()
    chs = []
    for i, (_s, e, n) in enumerate(marks):
        body = raw[e:marks[i + 1][0] if i + 1 < len(marks) else len(raw)]
        if n == "Vorwort":
            body = body.split("Inhaltsverzeichnis.", 1)[0]
        paras = [re.sub(r"_(.*?)_", r"\1", p) for p in re.split(r"\n\s*\n", body)]
        chs.append({"title": n, "intro": "", "segs": T.prose_segs(paras)})
    say(f"   (Jünger: {len(marks)} of {len(names)} chapter headings found)")
    save("In Stahlgewittern", "Ernst Jünger", "de", "prose",
         "Project Gutenberg #34099: 3. Auflage, Berlin 1922 (Mittler & Sohn)", chs)


# ---------- Clausewitz (clausewitzstudies.org, Books I and VIII) ----------

def clausewitz():
    chs = []
    for book in (1, 8):
        page = S.fetch(f"https://clausewitzstudies.org/readings/VomKriege1832/Book{book}.htm")[0]
        parts = re.split(r"<h3[^>]*>(.*?)</h3>", page, flags=re.S | re.I)
        for i in range(1, len(parts) - 1, 2):
            title = re.sub(r"\s+", " ", T.html_text(parts[i])).strip()
            body = re.split(r"<h[12][^>]*>", parts[i + 1], flags=re.I)[0]
            paras = [T.html_text(p) for p in re.findall(r"<p\b[^>]*>(.*?)(?=</p>|<p\b|$)", body, re.S | re.I)]
            # numbered section headings ("1. Einleitung") stay as their own short paragraph
            chs.append({"title": f"{'I' if book == 1 else 'VIII'}.{(i + 1) // 2} {title}", "intro": "",
                        "segs": T.prose_segs(paras)})
    save("Vom Kriege (Buch I und VIII)", "Carl von Clausewitz", "de", "prose",
         "clausewitzstudies.org/readings/VomKriege1832 (Text der Erstausgabe 1832, gemeinfrei)", chs)


# ---------- The Latin Library ----------

def ll(path, title, kind="prose"):
    ch = S.latin_chapter(S.fetch(LL + path, cache=True)[0], kind)
    segs = ch["segs"]
    while segs and segs[0]["text"].upper() == segs[0]["text"]:  # "TITI LIVI AB VRBE CONDITA LIBER I"
        segs.pop(0)
    if segs:
        segs[0]["para"] = 1
    ch["title"] = title
    return ch


def latin():
    save("Ab urbe condita (Liber I, XXI)", "Titus Livius", "la", "prose", "The Latin Library: livy/liv.1, liv.21",
         [ll("livy/liv.1.shtml", "Liber I: Die Königszeit"), ll("livy/liv.21.shtml", "Liber XXI: Hannibal")])
    _t, _a, kind, chs = S.import_latinlibrary(LL + "vergil/aen1.shtml", "verse", say)
    roman = "I II III IV V VI VII VIII IX X XI XII".split()
    for i, c in enumerate(chs):
        c["title"] = f"Liber {roman[i]}"
        while c["segs"] and c["segs"][0]["text"].upper() == c["segs"][0]["text"]:
            c["segs"].pop(0)
    save("Aeneis", "Publius Vergilius Maro", "la", "verse", "The Latin Library: vergil/aen1–12", chs)
    save("Germania", "Publius Cornelius Tacitus", "la", "prose", "The Latin Library: tacitus/tac.ger",
         [ll("tacitus/tac.ger.shtml", "De origine et situ Germanorum")])
    save("Historiae (Liber I)", "Publius Cornelius Tacitus", "la", "prose", "The Latin Library: tacitus/tac.hist1",
         [ll("tacitus/tac.hist1.shtml", "Liber I: Das Vierkaiserjahr")])
    save("De brevitate vitae · Epistulae I", "Lucius Annaeus Seneca", "la", "prose",
         "The Latin Library: sen/sen.brevita, sen/seneca.ep1",
         [ll("sen/sen.brevita.shtml", "De brevitate vitae"), ll("sen/seneca.ep1.shtml", "Epistulae morales, Liber I")])
    save("In Catilinam I · Somnium Scipionis · De officiis I", "Marcus Tullius Cicero", "la", "prose",
         "The Latin Library: cicero/cat1, repub6, off1",
         [ll("cicero/cat1.shtml", "In Catilinam I"), ll("cicero/repub6.shtml", "De re publica VI: Somnium Scipionis"),
          ll("cicero/off1.shtml", "De officiis, Liber I")])


if __name__ == "__main__":
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    steps = {
        "latin": latin, "clausewitz": clausewitz, "juenger": juenger,
        "werther": lambda: zeno("Literatur/M/Goethe,+Johann+Wolfgang/Romane/Die+Leiden+des+jungen+Werther",
                                "Die Leiden des jungen Werther", "Johann Wolfgang von Goethe"),
        "faust": lambda: zeno("Literatur/M/Goethe,+Johann+Wolfgang/Dramen/Faust.+Eine+Trag%C3%B6die",
                              "Faust. Eine Tragödie", "Johann Wolfgang von Goethe"),
        "zarathustra": lambda: zeno("Philosophie/M/Nietzsche,+Friedrich/Also+sprach+Zarathustra",
                                    "Also sprach Zarathustra", "Friedrich Nietzsche"),
        "geburt": lambda: zeno("Philosophie/M/Nietzsche,+Friedrich/Die+Geburt+der+Trag%C3%B6die",
                               "Die Geburt der Tragödie", "Friedrich Nietzsche"),
        "spengler": lambda: zeno("Philosophie/M/Spengler,+Oswald/Jahre+der+Entscheidung",
                                 "Jahre der Entscheidung", "Oswald Spengler"),
        "kapital": lambda: zeno(KAPITAL, "Das Kapital, Band I", "Karl Marx"),
    }
    for name, fn in steps.items():
        if not only or name in only:
            fn()
