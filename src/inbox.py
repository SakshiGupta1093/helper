"""Read Gmail, read-only: verification codes and links, and job-application mail for /status.

    .venv\\Scripts\\python src\\inbox.py check
    .venv\\Scripts\\python src\\inbox.py code --sender greenhouse [--since-minutes 15] [--wait 120]
    .venv\\Scripts\\python src\\inbox.py link --sender myworkday [--contains verify] [--since-minutes 15] [--wait 120]
    .venv\\Scripts\\python src\\inbox.py scan [--since YYYY-MM-DD [--until YYYY-MM-DD]] [--max 150] [--signals-only]
    .venv\\Scripts\\python src\\inbox.py show <uid>
    .venv\\Scripts\\python src\\inbox.py done --uid <uid>

Opens INBOX read-only (nothing is marked read, moved, or deleted). The app password comes
from Windows Credential Manager.
code/link look only at recent mail whose From contains --sender and print only the code or
link as JSON. --wait keeps checking every 10 seconds until a match arrives.
scan (for /status) lists the job-application mail that arrived since the last `done`
(tracker/inbox_state.json), or since --since (default: 3 days back when there is no state):
mail from application and assessment sites, from companies in the tracker, or with
application words in the subject. Job alerts, newsletters, and sign-in codes are left out.
Each message comes with its sender, subject, date, and text (links shown as [link]): mail
with news-like wording (unfortunately, interview, assessment, offer, schedule, ...) gets its
first lines plus those sentences, other mail only its first 200 characters (--signals-only
leaves that mail out, for catch-up runs over many days). show prints one message's full text. done records that everything up to a UID
was handled, so the next scan starts after it. Sorting the mail into OA / interview /
rejection is Claude's job in /status; nothing here decides it.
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


# ---------------------------------------------------------------- scan (for /status)

STATE = ROOT / "tracker" / "inbox_state.json"
CSV_FILE = ROOT / "tracker" / "applications.csv"
# Senders that only write about applications: applicant tracking systems, assessment and
# scheduling sites, job boards' application updates.
JOB_SENDER = re.compile(
    r"greenhouse|workday|icims|lever\.co|ashbyhq|smartrecruiters|successfactors|jobvite|jazzhr|applytojob|"
    r"ultipro|ukg|oraclecloud|taleo|workable|adp\.com|paylocity|avature|eightfold|dayforce|ceridian|phenom|"
    r"brassring|recruitee|bamboohr|pinpointhq|teamtailor|rippling|paradox|beamery|yello|gem\.com|goodtime|"
    r"hackerrank|codesignal|codility|hirevue|karat|coderbyte|testgorilla|mettl|pymetrics|harver|sparkhire|"
    r"modernhire|shl\.com|criteria|talview|imocha|glider|vervoe|calendly|linkedin|indeed|handshake|dice\.com|"
    r"wellfound|talent|recruit|careers?@|jobs?@|hr@|hiring", re.I)
JOB_SUBJECT = re.compile(
    r"applica|applying|applied|interview|assessment|candida|position|\brole\b|intern|opportunit|recruit|talent|"
    r"career|hiring|offer|next step|your interest|update|status|thank you for|challenge|coding|test invit|"
    r"schedul|availability|decision", re.I)
# Digests, alerts, and sign-in mail: never a status change.
NOISE = re.compile(
    r"jobalerts?-noreply|alert@indeed|jobs-listings|newsletter|digest|messages-noreply@linkedin|"
    r"notifications-noreply@linkedin|invitations@linkedin|groups-noreply|editors-noreply|"
    r"job alert|jobs? for you|new jobs|recommended|is hiring|you appeared|weekly|webinar|"
    r"verify your|verification|passcode|one[- ]time|security code|activate your|reset your password|"
    r"confirm your email|sign[- ]in|log[- ]in code", re.I)
# Wording that can carry news (rejection, assessment, interview, offer, a request). Mail without
# it (confirmations, "we received your application") is listed with only its first lines.
SIGNAL = re.compile(
    r"unfortunately|regret|not (?:to )?(?:move|moving|proceed|be moving|selected)|other (?:candidates|applicants)|"
    r"decided to|will not be|no longer (?:under|being|consider)|(?:has|have) been filled|"
    r"position (?:has been )?(?:closed|cancel)|interview|assessment|hackerrank|codesignal|codility|hirevue|karat|"
    r"coderbyte|online test|coding (?:challenge|test|exercise)|take[- ]home|offer|congratulat|schedul|availability|"
    r"phone screen|next round|move forward|moving forward|additional information|action required|"
    r"deadline|within \d+ (?:days|hours)", re.I)
EXCERPT = 700
SHORT = 200
SHOW_MAX = 8000
GENERIC_WORDS = {"the", "inc", "llc", "ltd", "corp", "corporation", "company", "group", "global", "international",
                 "american", "national", "united", "university", "health", "systems", "technologies", "services",
                 "solutions", "labs", "bank", "energy", "and", "of", "for", "north", "america", "us", "usa"}


def tracked_companies() -> list[str]:
    """Distinctive words of tracked company names ("neurocrine", "vallourec") to spot their own mail."""
    if not CSV_FILE.exists():
        return []
    import csv
    words = set()
    with open(CSV_FILE, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            for w in re.findall(r"[a-z0-9]+", (row.get("company") or "").lower())[:2]:
                if len(w) >= 4 and w not in GENERIC_WORDS:
                    words.add(w)
    return sorted(words)


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def uidvalidity(imap) -> str:
    data = imap.response("UIDVALIDITY")[1]
    return data[0].decode() if data and data[0] else ""


def clean(text: str) -> str:
    text = URL.sub("[link]", text)
    text = re.sub(r"[ \t\r\f\v\xa0\u2007\u200b-\u200d\u202f\ufeff]+", " ", text)
    return re.sub(r"\n(?: ?\n)+", "\n", text).strip()


def excerpt(text: str) -> str:
    """The start of the mail plus later sentences that carry the news (interview, rejection, deadline)."""
    head, rest = text[:EXCERPT], text[EXCERPT:]
    extra = [s.strip()[:250] for s in re.split(r"(?<=[.!?])\s+|\n", rest) if SIGNAL.search(s)][:4]
    return head + ("" if not rest else " ..." + (" | " + " | ".join(extra) if extra else ""))


def header(msg, name: str) -> str:
    return " ".join(str(msg.get(name, "")).split())


def fetch_batches(imap, uids: list[int], item: str, size: int):
    """UID FETCH many messages per round trip. Yields (uid, response line, bytes)."""
    for i in range(0, len(uids), size):
        status, data = imap.uid("FETCH", ",".join(map(str, uids[i:i + size])), f"(UID INTERNALDATE {item})")
        if status != "OK":
            continue
        for part in data or []:
            if isinstance(part, tuple):
                m = re.search(rb"UID (\d+)", part[0])
                if m:
                    yield int(m.group(1)), part[0], part[1]


def scan(since: str | None, max_count: int, signals_only: bool = False, until: str | None = None) -> dict:
    imap = connect()
    try:
        state, validity = read_state(), uidvalidity(imap)
        if since:
            query = f'(SINCE "{datetime.strptime(since, "%Y-%m-%d"):%d-%b-%Y}")'
        elif state.get("last_uid") and state.get("uidvalidity") == validity:
            query = f"(UID {int(state['last_uid']) + 1}:*)"
        else:
            query = f'(SINCE "{datetime.now() - timedelta(days=3):%d-%b-%Y}")'
        if until:  # IMAP BEFORE is exclusive: mail up to the day before --until
            query = query[:-1] + f' BEFORE "{datetime.strptime(until, "%Y-%m-%d"):%d-%b-%Y}")'
        status, data = imap.uid("SEARCH", None, query)
        uids = [int(u) for u in (data[0].split() if status == "OK" and data and data[0] else [])]
        if not since and state.get("uidvalidity") == validity:
            uids = [u for u in uids if u > int(state.get("last_uid", 0))]  # "N:*" always returns the newest
        uids.sort()
        more = len(uids) > max_count
        uids = uids[:max_count]
        companies = re.compile(r"\b(?:" + "|".join(map(re.escape, tracked_companies())) + r")", re.I) \
            if tracked_companies() else None
        kept, skipped, quiet = [], 0, 0
        wanted = []
        for uid, _, raw in fetch_batches(imap, uids, "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)]", 200):
            head = email.message_from_bytes(raw, policy=default_policy)
            sender, subject = header(head, "From"), header(head, "Subject")
            if NOISE.search(sender) or NOISE.search(subject) or not (
                    JOB_SENDER.search(sender) or JOB_SUBJECT.search(subject)
                    or (companies and companies.search(sender))):
                skipped += 1
            else:
                wanted.append(uid)
        for uid, meta, raw in fetch_batches(imap, wanted, "BODY.PEEK[]", 25):
            received = imaplib.Internaldate2tuple(meta)
            when = datetime.fromtimestamp(time.mktime(received)) if received else None
            msg = email.message_from_bytes(raw, policy=default_policy)
            sender, subject = header(msg, "From"), header(msg, "Subject")
            text = clean(body_text(msg))
            signal = bool(SIGNAL.search(text) or SIGNAL.search(subject))
            if signals_only and not signal:
                quiet += 1
                continue
            kept.append({"uid": uid, "date": f"{when:%Y-%m-%d %H:%M}" if when else "", "from": sender,
                         "subject": subject, "signal": signal,
                         "text": excerpt(text) if signal else text[:SHORT] + (" ..." if len(text) > SHORT else "")})
        kept.sort(key=lambda m: m["uid"])
        return {"since": since or (f"after UID {state['last_uid']}" if state.get("uidvalidity") == validity
                                   and state.get("last_uid") else "3 days back"),
                "scanned": len(uids), "left_out": skipped, "no_signal_left_out": quiet,
                "scanned_through_uid": uids[-1] if uids else None,
                "more_after_that": more, "messages": kept}
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


def show(uid: int) -> dict:
    imap = connect()
    try:
        status, full = imap.uid("FETCH", str(uid), "(INTERNALDATE BODY.PEEK[])")
        if status != "OK" or not full or not isinstance(full[0], tuple):
            return {"error": f"no message with UID {uid} in INBOX"}
        msg = email.message_from_bytes(full[0][1], policy=default_policy)
        return {"uid": uid, "from": header(msg, "From"), "subject": header(msg, "Subject"),
                "date": header(msg, "Date"), "text": clean(body_text(msg))[:SHOW_MAX]}
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


def done(uid: int) -> dict:
    imap = connect()
    try:
        validity = uidvalidity(imap)
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass
    state = read_state()
    last = max(uid, int(state.get("last_uid", 0))) if state.get("uidvalidity") == validity else uid
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"uidvalidity": validity, "last_uid": last,
                                 "last_run": datetime.now().isoformat(timespec="seconds")}, indent=2), encoding="utf-8")
    return {"done_through_uid": last}


def main() -> int:
    p = argparse.ArgumentParser(description="Read Gmail, read-only: codes, links, and application mail.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("code", "link"):
        s = sub.add_parser(name)
        s.add_argument("--sender", required=True, help="text in the From address, e.g. greenhouse")
        s.add_argument("--since-minutes", type=int, default=15)
        s.add_argument("--wait", type=int, default=120, help="seconds to keep checking")
        if name == "link":
            s.add_argument("--contains", default=LINK_WORDS, help="regex the link must match")
    s = sub.add_parser("scan")
    s.add_argument("--since", help="YYYY-MM-DD; default: after the last `done` (or 3 days back)")
    s.add_argument("--max", type=int, default=150, help="most messages to look at in one scan")
    s.add_argument("--until", help="YYYY-MM-DD; only mail before this day (catch-up runs)")
    s.add_argument("--signals-only", action="store_true",
                   help="leave out mail with no rejection/assessment/interview/offer wording (catch-up runs)")
    s = sub.add_parser("show")
    s.add_argument("uid", type=int)
    s = sub.add_parser("done")
    s.add_argument("--uid", type=int, required=True)
    a = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if a.cmd == "check":
            connect().logout()
            print("Gmail OK: signed in and opened INBOX read-only.")
            return 0
        if a.cmd in ("scan", "show", "done"):
            result = scan(a.since, a.max, a.signals_only, a.until) if a.cmd == "scan" else show(a.uid) if a.cmd == "show" else done(a.uid)
            print(json.dumps(result, indent=1, ensure_ascii=False))
            return 1 if "error" in result else 0
        result = search(a.cmd, a.sender, a.since_minutes, a.wait, getattr(a, "contains", LINK_WORDS))
    except (InboxError, OSError, imaplib.IMAP4.error) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(result))
    return 0 if a.cmd in result else 1


if __name__ == "__main__":
    sys.exit(main())
