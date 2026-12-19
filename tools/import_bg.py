"""One-off: Caesar's De Bello Gallico (all eight books) from The Latin Library into the library."""
import sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0])
from app import sources, text
t, a, kind, chs = sources.import_latinlibrary("https://www.thelatinlibrary.com/caesar/gall1.shtml", "prose",
                                              lambda m: print(m, flush=True))
if len(chs) == 8:
    chs[7]["intro"] = ("Book VIII was not written by Caesar: Aulus Hirtius, one of his officers, added it after "
                       "Caesar's death to bridge the gap to the Civil War. It opens with Hirtius's letter to Balbus.")
bid = text.save_book("De Bello Gallico", "Gaius Iulius Caesar", "la", kind,
                     "The Latin Library: thelatinlibrary.com/caesar/gall1.shtml (public domain)", chs)
print("saved", bid, t, "|", a, kind, len(chs), [c["title"] for c in chs])
