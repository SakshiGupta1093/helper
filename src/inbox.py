"""Read a verification code or link from Gmail, read-only.

    .venv\\Scripts\\python src\\inbox.py check
    .venv\\Scripts\\python src\\inbox.py code --sender greenhouse [--since-minutes 15] [--wait 120]
    .venv\\Scripts\\python src\\inbox.py link --sender myworkday [--contains verify] [--since-minutes 15] [--wait 120]

Opens INBOX read-only (nothing is marked read, moved, or deleted), looks only at recent
mail whose From contains --sender, and prints only the code or link as JSON. It never
prints anything else from your mail. The app password comes from Windows Credential
Manager. --wait keeps checking every 10 seconds until a match arrives.
"""

from __future__ import annotations

import argparse
import email
import html
import imaplib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.policy import default as default_policy
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from creds import get_secret  # noqa: E402

# Nouns that introduce a code; "one-time password" is SuccessFactors' wording on some tenants (Bombardier).
CODE_PATTERNS = [
    # Codes may carry a hyphenated prefix ("V0431-123456", IBMid); the page then shows the prefix.
    re.compile(r"(?:code|passcode|pin|one[- ]time password|otp)\b[^\n:]{0,80}:\s*([A-Za-z0-9]{4,10}(?:-[A-Za-z0-9]{4,10})?)\b", re.I),  # "...code ...: Ab12Cd34"
    re.compile(r"(?:code|passcode|pin|one[- ]time password|otp) is\s*:?\s*([A-Za-z0-9]{4,10}(?:-[A-Za-z0-9]{4,10})?)\b", re.I),       # "your code is 123456"
    # "Passcode for account verification is 123456" (SuccessFactors): words between the noun and "is"
    re.compile(r"(?:code|passcode|pin|one[- ]time password|otp)\b[^\n]{0,60}?\bis\s*:?\s*([A-Za-z0-9]{4,10}(?:-[A-Za-z0-9]{4,10})?)\b", re.I),
]
LONE_TOKEN = re.compile(r"(?m)^\s*([A-Za-z0-9]{6,10})\s*$")
URL = re.compile(r"https?://[^\s\"'<>)\]]+")
LINK_WORDS = "verify|verification|confirm|activate|validate|token"
SKIP_LINKS = re.compile(r"unsubscribe|privacy|preferences|support|help|terms", re.I)
MAX_MESSAGES = 15


class InboxError(RuntimeError):
    pass


def connect() -> imaplib.IMAP4_SSL:
    answers = yaml.safe_load((ROOT / "profile" / "answers.yaml").read_text(encoding="utf-8"))
    address = answers["personal"]["email"]
    pw = get_secret("gmail_app_password")
    if not pw:
        raise InboxError("no gmail_app_password saved; run: .venv\\Scripts\\python src\\creds.py set gmail_app_password")
    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
    try:
        imap.login(address, pw)
    except imaplib.IMAP4.error:
        raise InboxError("Gmail rejected the login; the app password may have been revoked") from None
    status, _ = imap.select("INBOX", readonly=True)
    if status != "OK":
        raise InboxError("couldn't open INBOX")
    return imap


def body_text(msg) -> str:
    parts, htmls = [], []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        ctype = part.get_content_type()
        try:
            content = part.get_content()
        except Exception:  # noqa: BLE001
            continue
        if ctype == "text/plain":
            parts.append(content)
        elif ctype == "text/html":
            htmls.append(content)
    if parts:
        return "\n".join(parts)
    text = "\n".join(htmls)
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    # Table layouts leave long runs of spaces and blank lines that can push the code past the
    # search window after the word "code" (ADP: ~570 characters), so squeeze them.
    text = re.sub(r"[ \t\r\f\v\xa0\u2007\u200b-\u200d\u202f\ufeff]+", " ", text)
    return re.sub(r"\n(?: ?\n)+", "\n", text)


def recent_messages(imap, sender: str, since_minutes: int):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=since_minutes)
    day = (cutoff - timedelta(days=1)).strftime("%d-%b-%Y")
    status, data = imap.search(None, f'(SINCE "{day}" FROM "{sender}")')
    if status != "OK":
        return
    for num in reversed(data[0].split()[-MAX_MESSAGES:]):
        status, fetched = imap.fetch(num, "(INTERNALDATE BODY.PEEK[])")
        if status != "OK" or not fetched or not isinstance(fetched[0], tuple):
            continue
        received = imaplib.Internaldate2tuple(fetched[0][0])
        when = datetime.fromtimestamp(time.mktime(received), tz=timezone.utc) if received else None
        if when and when < cutoff:
            continue
        yield when, email.message_from_bytes(fetched[0][1], policy=default_policy)


def looks_like_code(tok: str) -> bool:
    """Digits, mixed case past the first letter, or 6+ capitals. Words ("below", "Welcome") aren't codes."""
    return bool(re.search(r"\d", tok) or (re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok[1:]))
                or (tok.isupper() and len(tok) >= 6))


def find_code(text: str) -> str | None:
    for pat in CODE_PATTERNS:
        for m in pat.finditer(text):
            if looks_like_code(m.group(1)):
                return m.group(1)
    for m in re.finditer(r"code|one[- ]time password", text, re.I):
        for tok in LONE_TOKEN.findall(text[m.start():m.start() + 400]):
            if looks_like_code(tok):
                return tok
    return None


def find_link(msg, text: str, contains: str) -> str | None:
    raw = text
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            try:
                raw += "\n" + part.get_content()
            except Exception:  # noqa: BLE001
                pass
    want = re.compile(contains, re.I)
    for url in URL.findall(html.unescape(raw)):
        if want.search(url) and not SKIP_LINKS.search(url):
            return url.rstrip(".,;")
    return None


def search(kind: str, sender: str, since_minutes: int, wait: int, contains: str) -> dict:
    deadline = time.time() + wait
    while True:
        imap = connect()
        seen = 0
        try:
            for when, msg in recent_messages(imap, sender, since_minutes):
                seen += 1
                text = body_text(msg)
                found = find_code(text) if kind == "code" else find_link(msg, text, contains)
                if found:
                    return {kind: found, "received_at": when.astimezone().isoformat(timespec="seconds") if when else None}
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001
                pass
        if time.time() >= deadline:
            if seen:
                return {"error": f"{seen} message(s) from '{sender}' in the last {since_minutes} min of INBOX, "
                                 f"but no {kind} was recognized in them (the wording may be new; ask the user)"}
            return {"error": f"no {kind} from '{sender}' in the last {since_minutes} min of INBOX "
                             f"(it may be in Spam, or not sent yet)"}
        time.sleep(10)


def main() -> int:
    p = argparse.ArgumentParser(description="Read a verification code or link from Gmail (read-only).")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("code", "link"):
        s = sub.add_parser(name)
        s.add_argument("--sender", required=True, help="text in the From address, e.g. greenhouse")
        s.add_argument("--since-minutes", type=int, default=15)
        s.add_argument("--wait", type=int, default=120, help="seconds to keep checking")
        if name == "link":
            s.add_argument("--contains", default=LINK_WORDS, help="regex the link must match")
    a = p.parse_args()
    try:
        if a.cmd == "check":
            connect().logout()
            print("Gmail OK: signed in and opened INBOX read-only.")
            return 0
        result = search(a.cmd, a.sender, a.since_minutes, a.wait, getattr(a, "contains", LINK_WORDS))
    except (InboxError, OSError, imaplib.IMAP4.error) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(result))
    return 0 if a.cmd in result else 1


if __name__ == "__main__":
    sys.exit(main())
