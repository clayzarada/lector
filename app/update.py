"""Talking to GitHub: is there a newer Lector, and the starter library for a new Turkish install.

Update check: at most once a day the app asks GitHub for the newest release of clayzarada/lector (one small
request that gives up after a few seconds) and keeps the answer in the settings table. Offline or any error:
nothing is shown, nothing breaks. A newer version is downloaded from the website (DOWNLOAD_PAGE).

Shared library: a Turkish copy adds the books published on the "kutuphane" release (see sync_feed and
tools/publish_books.py). Its progress is at GET /api/starter.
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
# LECTOR_UPDATE_API / LECTOR_FEED_API let a test point the app elsewhere; normal use never sets them.
API = os.environ.get("LECTOR_UPDATE_API") or f"https://api.github.com/repos/{REPO}/releases/latest"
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


# ---------- the shared library (books published for this app) ----------
# Books are published as one .lector pack each on the GitHub release tagged "kutuphane" (tools/publish_books.py).
# A Turkish copy checks it when it starts and every few hours, and adds new books, or new analyses for books it
# already has. Packs it has seen (name + upload time) are remembered, so a book the reader removed comes back
# only if it is published again.
FEED = os.environ.get("LECTOR_FEED_API") or f"https://api.github.com/repos/{REPO}/releases/tags/kutuphane"
FEED_EVERY = 6 * 3600
SEEN = db.DATA / "feed.json"
STARTER = {"status": "", "done": True, "error": "", "running": False, "books": 0}
_lock = threading.Lock()


def starter():
    return dict(STARTER)


def _seen():
    try:
        return json.loads(SEEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def maybe_start_starter():
    """Check the shared library now and then every few hours (Turkish copies only). Safe to call any time."""
    with _lock:
        if STARTER["running"] or getattr(maybe_start_starter, "started", False):
            return
        maybe_start_starter.started = True

    def loop():
        import time
        while True:
            try:
                if db.lang() == "tr":
                    sync_feed()
            except Exception as e:
                print("library check failed:", repr(e))
            time.sleep(FEED_EVERY)
    threading.Thread(target=loop, daemon=True).start()


def sync_feed():
    with _lock:
        if STARTER["running"]:
            return
        STARTER.update(status="", done=False, error="", running=True, books=0)
    added = 0
    try:
        with _get(FEED, timeout=10) as r:
            assets = [a for a in json.load(r).get("assets", []) if a.get("name", "").endswith(".lector")]
        seen = _seen()
        new = [a for a in assets if seen.get(a["name"]) != a.get("updated_at")]
        for n, a in enumerate(new, 1):
            tmp = Path(tempfile.mkdtemp()) / a["name"]
            try:
                label = f"Yeni kitap indiriliyor ({n}/{len(new)})…"
                STARTER["status"] = label
                with _get(a["browser_download_url"], timeout=30, accept="application/octet-stream") as r, \
                        open(tmp, "wb") as f:
                    total, got = int(r.headers.get("Content-Length") or 0), 0
                    while chunk := r.read(1 << 16):
                        f.write(chunk)
                        got += len(chunk)
                        if total:
                            STARTER["status"] = f"{label} %{round(100 * got / total)}"
                STARTER["status"] = "Kitaplar ekleniyor…"
                res = pack.import_pack(tmp, progress=lambda m: None)
                added += len(res["imported"])
                seen[a["name"]] = a.get("updated_at")
                SEEN.parent.mkdir(parents=True, exist_ok=True)
                SEEN.write_text(json.dumps(seen), encoding="utf-8")
            finally:
                try:
                    tmp.unlink()
                    tmp.parent.rmdir()
                except OSError:
                    pass
        STARTER.update(status=f"{added} kitap eklendi." if added else ("Kitaplar güncellendi." if new else ""),
                       books=added)
    except Exception as e:  # offline, GitHub slow: nothing breaks, the next check tries again
        print("shared library not loaded:", repr(e))
        if not db.one("SELECT 1 AS x FROM books LIMIT 1"):
            STARTER["error"] = ("Kütüphane indirilemedi. İnternet bağlantını kontrol et; uygulama bir sonraki "
                                "açılışta yeniden dener.")
    finally:
        STARTER.update(done=True, running=False)
