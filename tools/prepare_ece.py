"""Prepare a whole library in another data folder (e.g. a Turkish one) as batches, then collect until done.

    LECTOR_DATA=data_ece python tools/prepare_ece.py 1 13 14 15
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import analyze, db  # noqa: E402

analyze.watch_batches = lambda: None  # this script collects them itself
analyze._batch_table()
for b in map(int, sys.argv[1:]):
    if not db.q("SELECT 1 FROM batches WHERE book_id=?", (b,)):
        print(b, analyze.estimate(b), flush=True)
        print(b, analyze.start_batch(b), flush=True)
while True:
    pending = db.q("SELECT * FROM batches WHERE status != 'done'")
    if not pending:
        break
    for row in pending:
        try:
            analyze.collect(row)
        except Exception as e:
            print("wait", e, flush=True)
    print(time.strftime("%H:%M"), [(r["book_id"], r["status"], r["saved"], r["count"])
                                   for r in db.q("SELECT * FROM batches")], flush=True)
    time.sleep(120)
print("ALL DONE", db.q("SELECT book_id, saved, errors FROM batches"), flush=True)
