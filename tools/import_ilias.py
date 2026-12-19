"""One-off: download the Voss Ilias from Zeno.org into the library."""
import sys, traceback
sys.path.insert(0, __file__.rsplit("tools", 1)[0])
from app import sources, text, db
try:
    t, a, k, chs = sources.import_zeno("http://www.zeno.org/Literatur/M/Homer/Epen/Ilias", lambda m: print(m, flush=True))
    bid = text.save_book("Ilias", "Homer · deutsch von Johann Heinrich Voß", "de", k,
                         "Zeno.org (gemeinfrei): Homer, Ilias / Odyssee, München 1976", chs)
    print("saved", bid, len(chs), sum(len(c["segs"]) for c in chs), sum(1 for c in chs if c["intro"]), flush=True)
except BaseException:
    traceback.print_exc()
    sys.stdout.flush()
