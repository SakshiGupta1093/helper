"""Open and attach to helper's Chrome window.

helper uses your installed Google Chrome, launched normally with its own profile folder
(browser_profile/) and a local debugging port. Scripts attach to it with Playwright,
do their work, and detach; the window stays open between steps so you can watch and
step in, and logins persist across runs.

    .venv\\Scripts\\python src\\browser.py start            open the window (no-op if already open)
    .venv\\Scripts\\python src\\browser.py status           is it running? list open tabs
    .venv\\Scripts\\python src\\browser.py open <url>       open a URL in a new tab
    .venv\\Scripts\\python src\\browser.py close <text>     close tabs whose URL contains <text>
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
        context = _connect(pw)
        # Chrome's Memory Saver discards background tabs, and a connection doesn't see a
        # discarded tab even after it is shown again. Show those tabs, then reconnect.
        seen = {p.url for p in context.pages}
        if wake_tabs(lambda url: url not in seen):
            pw.stop()
            time.sleep(2)
            pw = sync_playwright().start()
            context = _connect(pw)
        yield context
    finally:
        pw.stop()  # drops the connection only; Chrome keeps running


def _connect(pw):
    browser = pw.chromium.connect_over_cdp(CDP_URL)
    return browser.contexts[0] if browser.contexts else browser.new_context()


def _pages() -> list[dict]:
    with urllib.request.urlopen(f"{CDP_URL}/json/list", timeout=5) as r:
        return [t for t in json.load(r) if t.get("type") == "page"]


def list_tabs() -> list[dict]:
    return [{"title": t.get("title", ""), "url": t.get("url", "")} for t in _pages()]


def wake_tabs(matches) -> int:
    """Chrome's Memory Saver discards background tabs, and an attached script can't see a
    discarded tab until it is shown again. Show (activate) every tab whose URL passes
    `matches(url)`; returns how many."""
    n = 0
    for t in _pages():
        if matches(t.get("url", "")):
            urllib.request.urlopen(f"{CDP_URL}/json/activate/{t['id']}", timeout=5).close()
            n += 1
    return n


def close_page(page) -> bool:
    """Close a finished application's tab, so the tabs left open are the ones that need the
    user. The last tab is blanked instead, because closing it would quit Chrome."""
    if len(page.context.pages) > 1:
        page.close()
        return True
    page.goto("about:blank")
    return False


def close_tabs(match: str) -> list[str]:
    """Close every tab whose URL contains `match`, keeping at least one tab open."""
    tabs = _pages()
    hits = [t for t in tabs if match in t.get("url", "")]
    if len(hits) == len(tabs):
        hits = hits[1:]
    for t in hits:
        urllib.request.urlopen(f"{CDP_URL}/json/close/{t['id']}", timeout=5).close()
    return [t.get("url", "") for t in hits]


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
        elif cmd == "close" and len(sys.argv) > 2:
            if not is_running():
                print("Chrome (helper profile) is not running.")
                return 1
            closed = close_tabs(sys.argv[2])
            print(f"Closed {len(closed)} tab(s)." + "".join(f"\n  - {u[:100]}" for u in closed))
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
