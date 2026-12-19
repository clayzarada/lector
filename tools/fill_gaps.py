"""Analyze, right away, the passages of some books that are still missing (e.g. after a batch had a few errors).

    LECTOR_DATA=data_ece python tools/fill_gaps.py 13 14 15
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import analyze  # noqa: E402

for b in map(int, sys.argv[1:]):
    j = analyze.start_live(b)
    while j["running"]:
        time.sleep(5)
    print(b, j["done"], "passages,", j["errors"], "errors", j["last_error"][:200], flush=True)
