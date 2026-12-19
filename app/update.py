"""Talking to GitHub: is there a newer Lector, and the starter library for a new Turkish install.

Update check: at most once a day the app asks GitHub for the newest release of clayzarada/lector (one small
request that gives up after a few seconds) and keeps the answer in the settings table. Offline or any error:
nothing is shown, nothing breaks. A newer version is downloaded from the website (DOWNLOAD_PAGE).

Starter library: when the library is empty and the app runs in Turkish, the release's Lector-kutuphane.lector
pack is downloaded in the background and imported (see pack.py). Its progress is at GET /api/starter.
"""
import datetime as dt
import json
import os
import re
import tempfile
import threading
import urllib.request
from pathlib import Path

from . import db, pack

REPO = "clayzarada/lector"
# LECTOR_UPDATE_API / LECTOR_STARTER_URL let a test point the app elsewhere; normal use never sets them.
API = os.environ.get("LECTOR_UPDATE_API") or f"https://api.github.com/repos/{REPO}/releases/latest"
STARTER_URL = os.environ.get("LECTOR_STARTER_URL") or \
    f"https://github.com/{REPO}/releases/latest/download/Lector-kutuphane.lector"
DOWNLOAD_PAGE = "https://deutschlernenapp.com/lector/"
CHECK_EVERY = dt.timedelta(hours=24)
TIMEOUT_S = 4
CACHE = db.DATA / "update.json"  # the last answer (a file, so it never shows up among the settings)


def _parse(v):
    """'v1.5.10' -> (1, 5, 10), so 1.5.10 counts as newer than 1.5.9."""
    nums = [int(x) for x in re.findall(r"\d+", v or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def _get(url, timeout=TIMEOUT_S, accept="application/vnd.github+json"):
    from .main import VERSION
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"lector/{VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout)


def _cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def status(force=False):
    """{current, latest, newer, url}. latest is None (and newer False) when GitHub couldn't be asked."""
    from .main import VERSION
    cached = _cache()
    now = dt.datetime.now()
    fresh = False
    if cached:
        try:
            fresh = now - dt.datetime.fromisoformat(cached["checked_at"]) < CHECK_EVERY
        except (KeyError, ValueError):
            pass
    if force or not fresh:
        try:
            with _get(API) as r:
                tag = json.load(r).get("tag_name", "")
            cached = {"tag": tag, "checked_at": now.isoformat(timespec="seconds")}
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(cached), encoding="utf-8")
        except Exception as e:  # offline, no release yet, GitHub slow or down: try again next time
            print("update check failed:", e)
    latest = ((cached or {}).get("tag") or "").lstrip("v") or None
    return {"current": VERSION, "latest": latest, "newer": bool(latest) and _parse(latest) > _parse(VERSION),
            "url": DOWNLOAD_PAGE}


# ---------- the starter library ----------
STARTER = {"status": "", "done": True, "error": "", "running": False, "books": 0}
_lock = threading.Lock()
DONE_FLAG = db.DATA / "starter.done"  # once loaded, never again (even if the learner later empties the library)


def starter():
    return dict(STARTER)


def maybe_start_starter():
    """Start downloading the starter library if this is a new, empty Turkish library. Safe to call any time."""
    with _lock:
        if STARTER["running"]:
            return
        try:
            if DONE_FLAG.exists() or db.lang() != "tr" or db.one("SELECT 1 AS x FROM books LIMIT 1"):
                return
        except Exception:
            return
        STARTER.update(status="Kütüphane indiriliyor…", done=False, error="", running=True, books=0)
    threading.Thread(target=_fetch_starter, daemon=True).start()


def _fetch_starter():
    tmp = Path(tempfile.mkdtemp()) / "Lector-kutuphane.lector"
    try:
        with _get(STARTER_URL, timeout=30, accept="application/octet-stream") as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while chunk := r.read(1 << 16):
                f.write(chunk)
                got += len(chunk)
                if total:
                    STARTER["status"] = f"Kütüphane indiriliyor… %{round(100 * got / total)}"
        STARTER["status"] = "Kitaplar ekleniyor…"
        res = pack.import_pack(tmp, progress=lambda m: None)
        STARTER.update(status=f"{len(res['imported'])} kitap eklendi.", books=len(res["imported"]))
        DONE_FLAG.write_text(dt.datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    except Exception as e:  # offline, no release yet: nothing breaks, the library just stays empty
        print("starter library not loaded:", repr(e))
        STARTER.update(status="", error="Başlangıç kütüphanesi indirilemedi. İnternet bağlantınızı kontrol edin; "
                                         "uygulama bir sonraki açılışta yeniden dener.")
    finally:
        STARTER.update(done=True, running=False)
        try:
            tmp.unlink()
            tmp.parent.rmdir()
        except OSError:
            pass
