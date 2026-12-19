"""One-off: start half-price batches for the December 2026 reading list (Kapital: chapters 1, 8, 24 only)."""
import sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0])
from app import analyze as A, db  # noqa: E402

GO = "--go" in sys.argv


def span(book_id, first, last):
    chs = db.q("SELECT id, title FROM chapters WHERE book_id=? ORDER BY idx", (book_id,))
    i = next(n for n, c in enumerate(chs) if first in c["title"])
    j = next(n for n, c in enumerate(chs) if n >= i and last in c["title"])
    return [c["id"] for c in chs[i:j + 1]]


books = {b["title"]: b["id"] for b in db.q("SELECT id, title FROM books")}
plan = []
for title, bid in books.items():
    if title == "Ilias":
        continue
    if title == "Das Kapital, Band I":
        sel = (span(bid, "Die zwei Faktoren der Ware", "Der Fetischcharakter der Ware")
               + span(bid, "Die Grenzen des Arbeitstags", "7. Der Kampf um den Normalarbeitstag")
               + span(bid, "Das Geheimnis der ursprünglichen Akkumulation", "Geschichtliche Tendenz"))
        plan.append((title, bid, sel))
    else:
        plan.append((title, bid, None))

total = 0
for title, bid, sel in plan:
    e = A.estimate(bid, sel)
    total += e["batch_cost"]
    print(f"{e['words']:7} words  {e['chunks']:5} chunks  ${e['batch_cost']:6.2f}  {title}", flush=True)
    if GO and e["chunks"]:
        print("     started", A.start_batch(bid, sel), flush=True)
print(f"total ≈ ${total:.2f}  (model/effort: {A.model_effort()})")
