"""Mac app entry point: Lector.app is built from this file (see .github/workflows/release.yml).

Everything the reader creates (library, saved words, marks, settings) and the API key live in
~/Library/Application Support/Lector, so replacing the app with a newer one never touches them. If Lector has no
key of its own, it uses the one Deutsch lernen keeps (~/Library/Application Support/Deutsch lernen/.env).
The app runs its local server and shows it in a native window; closing the window quits the app.

    Lector --serve-only [--port N]   just the server, no window (the release build's smoke test uses this)
"""
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOME = Path.home()
SUPPORT = HOME / "Library" / "Application Support" / "Lector"
SUPPORT.mkdir(parents=True, exist_ok=True)
# These must be set before the app is imported (app/db.py reads them once).
os.environ.setdefault("LECTOR_DATA", str(SUPPORT / "data"))
os.environ.setdefault("LECTOR_ENV", str(SUPPORT / ".env"))
os.environ.setdefault("LECTOR_ENV_FALLBACK", str(HOME / "Library" / "Application Support" / "Deutsch lernen" / ".env"))
os.environ.setdefault("LECTOR_LANG", "tr")  # this Mac build is for a Turkish reader; Settings can change it
SERVE_ONLY = "--serve-only" in sys.argv or os.environ.get("LECTOR_SERVE_ONLY") == "1"
# A window-only app has no console, so keep a log for troubleshooting.
if getattr(sys, "frozen", False) and not SERVE_ONLY:
    sys.stdout = sys.stderr = open(SUPPORT / "app.log", "a", buffering=1, encoding="utf-8")

# Creating this file makes the app open in the default browser instead of its own window
# (a fallback if the built-in window ever misbehaves).
USE_BROWSER = SUPPORT / "use-browser"


def free_port(start=8781):
    """8781 normally; the same port every time keeps the window's saved data (localStorage) in place."""
    for port in range(start, start + 40):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("No free local port for the app.")


def arg_port():
    if "--port" in sys.argv:
        i = sys.argv.index("--port")
        if i + 1 < len(sys.argv):
            return int(sys.argv[i + 1])
    return None


class MacBridge:
    """Called from the page as window.pywebview.api.open_url (see static/update.js): the Mac window ignores
    window.open, so links the page opens itself go to the default browser here."""

    def open_url(self, url):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)


def system_is_dark():
    """macOS set to Dark appearance: the window starts dark too, so it doesn't flash white before the page draws."""
    try:
        r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True, timeout=2)
        return r.stdout.strip() == "Dark"
    except (OSError, subprocess.SubprocessError):
        return False


def main():
    print(f"--- starting {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
    import uvicorn
    from app.main import app

    port = arg_port() or free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    if SERVE_ONLY:
        print(f"serving on http://127.0.0.1:{port}", flush=True)
        server.run()
        return

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(150):
        if server.started:
            break
        time.sleep(0.1)
    url = f"http://127.0.0.1:{port}"

    webview = None
    if not USE_BROWSER.exists():
        try:
            import webview
        except ImportError:
            print("pywebview is missing, opening the browser instead")
    if webview:
        webview.settings["ALLOW_DOWNLOADS"] = True  # vocabulary CSV
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True  # sources and the download page open in Safari
        webview.create_window("Lector", url, width=1360, height=900, min_size=(820, 560), js_api=MacBridge(),
                              text_select=True,  # pywebview blocks selecting text unless told otherwise
                              background_color="#1b1916" if system_is_dark() else "#f6f1e7")  # --bg in style.css
        webview.start(private_mode=False, storage_path=str(SUPPORT / "window"))
        server.should_exit = True
        thread.join(timeout=3)
    else:
        webbrowser.open(url)
        thread.join()  # keeps running until the app is quit from the Dock


if __name__ == "__main__":
    main()
