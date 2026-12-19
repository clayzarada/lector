"""Make a library pack (.lector) from some books of a library, to hand to another Lector.

    LECTOR_DATA=data_ece python tools/make_pack.py out.lector 1 14 15

With no book ids it lists the library's books. The library is only read: a snapshot is taken first (SQLite's
backup), so a library that is busy (a batch still writing analyses) is fine. For Ece's starter library, name the
file Lector-kutuphane.lector and attach it to the GitHub release (gh release upload vX.Y.Z Lector-kutuphane.lector).
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db, pack  # noqa: E402


def main():
    if not db.PATH.exists():
        sys.exit(f"No library at {db.PATH} (set LECTOR_DATA to the data folder).")
    src = sqlite3.connect(db.PATH.resolve().as_uri() + "?mode=ro", uri=True)
    if len(sys.argv) < 3:
        for bid, title, author in src.execute("SELECT id, title, author FROM books ORDER BY id"):
            n_seg, n_an = src.execute(
                "SELECT COUNT(s.id), COUNT(a.seg_id) FROM chapters ch JOIN segs s ON s.chapter_id = ch.id "
                "LEFT JOIN analysis a ON a.seg_id = s.id WHERE ch.book_id=?", (bid,)).fetchone()
            print(f"{bid:4}  {title} / {author}  ({n_an}/{n_seg} lines analysed)")
        sys.exit("\nusage: python tools/make_pack.py OUT.lector BOOK_ID [BOOK_ID ...]")
    out = Path(sys.argv[1])
    if out.suffix.lower() != pack.EXT:
        out = out.with_name(out.name + pack.EXT)
    ids = [int(a) for a in sys.argv[2:]]
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "snapshot.db"
        dst = sqlite3.connect(snap)
        src.backup(dst)
        dst.close()
        src.close()
        pack.export(snap, ids, out)
    print("meta:", pack.read_meta(out))


if __name__ == "__main__":
    main()
