"""Open and attach to helper's Chrome window.

helper uses your installed Google Chrome, launched normally with its own profile folder
(browser_profile/) and a local debugging port. Scripts attach to it with Playwright,
do their work, and detach; the window stays open between steps so you can watch and
step in, and logins persist across runs.

    .venv\\Scripts\\python src\\browser.py start            open the window (no-op if already open)
    .venv\\Scripts\\python src\\browser.py status           is it running? list open tabs
    .venv\\Scripts\\python src\\browser.py open <url>       open a URL in a new tab
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "browser_profile"
PORT = 9333  # not the common 9222, to avoid clashing with other tools
CDP_URL = f"http://127.0.0.1:{PORT}"

CHROME_PATHS = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe",
]


class BrowserError(RuntimeError):
    pass


def find_chrome() -> Path:
    for p in CHROME_PATHS:
        if p.exists():
            return p
    raise BrowserError("Google Chrome not found. Install Chrome, then try again.")


def is_running() -> bool:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def start(url: str | None = None, wait_seconds: float = 20) -> bool:
    """Launch Chrome if it isn't running. Returns True if it was already running."""
    if is_running():
        return True
    PROFILE_DIR.mkdir(exist_ok=True)
    args = [
        str(find_chrome()),
        f"--remote-debugging-port={PORT}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if url:
        args.append(url)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, creationflags=flags, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if is_running():
            return False
        time.sleep(0.5)
    raise BrowserError(
        "Chrome started but its debugging port didn't come up. If a Chrome window using "
        "helper's profile was already open without the port, close it and try again."
    )


@contextmanager
def attach():
    """Attach to the running Chrome (starting it if needed). Yields the browser context.

    Detaching leaves the window and its tabs open.
    """
    from playwright.sync_api import sync_playwright

    start()
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(CDP_URL)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        yield context
    finally:
        pw.stop()  # drops the connection only; Chrome keeps running


def list_tabs() -> list[dict]:
    with urllib.request.urlopen(f"{CDP_URL}/json/list", timeout=5) as r:
        tabs = json.load(r)
    return [{"title": t.get("title", ""), "url": t.get("url", "")} for t in tabs if t.get("type") == "page"]


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    try:
        if cmd == "start":
            already = start()
            print("Chrome was already open." if already else "Chrome opened.")
        elif cmd == "status":
            if not is_running():
                print("Chrome (helper profile) is not running. Start it with: browser.py start")
                return 1
            print("Chrome is running. Open tabs:")
            for t in list_tabs():
                print(f"  - {t['title'][:60]}  {t['url'][:100]}")
        elif cmd == "open" and len(sys.argv) > 2:
            with attach() as ctx:
                page = ctx.new_page()
                page.goto(sys.argv[2], wait_until="domcontentloaded", timeout=60000)
                print(f"Opened: {page.title()}")
        else:
            print(__doc__)
            return 2
    except BrowserError as exc:
        print(f"Error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
