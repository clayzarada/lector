"""Publish books to the Turkish Lector copies: each book becomes one .lector pack on the GitHub release tagged
"kutuphane". Every Turkish copy checks that release when it starts (and every few hours) and adds new books, or the
new analyses of a book it already has. Publishing a book again (after preparing more of it) updates it.

    LECTOR_DATA=data_ece python tools/publish_books.py           (lists the books)
    LECTOR_DATA=data_ece python tools/publish_books.py 1 14 15   (publishes them)

Only publish texts that are public domain in the US: the release is public.
"""
import re
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db, pack  # noqa: E402

REPO, TAG = "clayzarada/lector", "kutuphane"


def slug(title):
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-") or "kitap"


def main():
    src = sqlite3.connect(db.PATH.resolve().as_uri() + "?mode=ro", uri=True)
    books = {bid: title for bid, title in src.execute("SELECT id, title FROM books")}
    if len(sys.argv) < 2:
        for bid, title in sorted(books.items()):
            n_seg, n_an = src.execute(
                "SELECT COUNT(s.id), COUNT(a.seg_id) FROM chapters ch JOIN segs s ON s.chapter_id = ch.id "
                "LEFT JOIN analysis a ON a.seg_id = s.id WHERE ch.book_id=?", (bid,)).fetchone()
            print(f"{bid:4}  {title}  ({n_an}/{n_seg} lines prepared)")
        return
    if subprocess.run(["gh", "release", "view", TAG, "-R", REPO], capture_output=True).returncode:
        subprocess.run(["gh", "release", "create", TAG, "-R", REPO, "--prerelease", "--title", "Kütüphane",
                        "--notes", "Books for Lector (one .lector pack each). The app adds them by itself."],
                       check=True)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "snapshot.db"
        dst = sqlite3.connect(snap)
        src.backup(dst)
        dst.close()
        for bid in map(int, sys.argv[1:]):
            out = Path(tmp) / f"{slug(books[bid])}{pack.EXT}"
            pack.export(snap, [bid], out, progress=lambda m: None)
            subprocess.run(["gh", "release", "upload", TAG, str(out), "-R", REPO, "--clobber"], check=True)
            print("published", books[bid], f"({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
