"""Keep the Notion application tracker up to date, with an offline CSV backup.

    .venv\\Scripts\\python src\\notion.py check                     token, database, and columns all OK?
    .venv\\Scripts\\python src\\notion.py find --company "Acme" [--url URL] [--json]   rows already tracked
    .venv\\Scripts\\python src\\notion.py set-status (--page <page id> | --job <job_id>) oa|interview|offer|rejected|applied
            [--add-note TEXT] [--force]                       a status read from her email (/status)
    .venv\\Scripts\\python src\\notion.py upsert <job_id> [--status in_progress|not_submitted|applied]
            [--note TEXT | --add-note TEXT] [--need TEXT] [--applied-date today|YYYY-MM-DD] [--resume <pdf>]
            [--applied-at linkedin|handshake|nuworks|indeed|jobright|website|...]
    .venv\\Scripts\\python src\\notion.py sync                      push rows that didn't reach Notion; pick up
                                                                rows the user marked Applied herself

Column names, status values, and the database id come from profile/tracker.yaml (private).
Every change goes to tracker/applications.csv first, so nothing is lost if Notion is down.
Notes (--note/--add-note) are written to Notion only if tracker.yaml maps a `note` column;
otherwise they stay in the CSV.
--need is the one line telling the user what helper needs from her (an answer, a file, a
form to fill by hand). It goes to the tracker's `need` column while the row isn't applied
and is cleared when the status becomes applied (or with --need ""). helper only rewrites
that column when its own text changed, so notes the user typed on other rows stay.
set-status changes only the Status (and clears helper's need line). It moves a row forward
(Complete it -> Applied -> OA -> Interview -> Offer) or to Rejected, and refuses to move it
back, to change an Offer or a Rejected row, or to touch a row it can't find; --force overrides
that when she says so. --json on find adds each row's page id and job_id for it.
--applied-at says where the user applied when it isn't the form's platform (e.g. LinkedIn
Easy Apply, Handshake): a key or option from tracker.yaml's applied_at_values. It is kept
in meta.json, so later updates keep it. A --resume outside the project is copied into the
job's folder first (/log, for a file she used herself).
The token comes from Windows Credential Manager and is never printed.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from creds import get_secret  # noqa: E402

CONFIG = ROOT / "profile" / "tracker.yaml"
CSV_FILE = ROOT / "tracker" / "applications.csv"
JOBS = ROOT / "jobs"
API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
FIELDS = ["job_id", "company", "role", "location", "url", "platform", "applied_at", "status", "applied_date",
          "resume_file", "note", "notion_page_id", "synced", "updated_at", "need", "need_shown"]


class NotionError(RuntimeError):
    pass


# ---------------------------------------------------------------- config and API

def config() -> dict:
    if not CONFIG.exists():
        raise NotionError("profile/tracker.yaml is missing (database id and column names)")
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["notion"]


def token() -> str:
    t = get_secret("notion_token")
    if not t:
        raise NotionError("no notion_token saved; run: .venv\\Scripts\\python src\\creds.py set notion_token")
    return t


def api(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}/{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token()}", "Notion-Version": VERSION, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("message", "")
        except json.JSONDecodeError:
            msg = ""
        raise NotionError(f"Notion said {e.code}: {msg}") from None
    except urllib.error.URLError as e:
        raise NotionError(f"can't reach Notion ({e.reason})") from None


def upload_file(path: Path) -> str:
    """Notion's file upload API: create an upload, send the bytes, return its id."""
    created = api("POST", "file_uploads", {"filename": path.name, "content_type": "application/pdf"})
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: application/pdf\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{API}/file_uploads/{created['id']}/send", method="POST", data=body,
        headers={"Authorization": f"Bearer {token()}", "Notion-Version": VERSION,
                 "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            json.load(r)
    except urllib.error.HTTPError as e:
        raise NotionError(f"resume upload failed ({e.code})") from None
    return created["id"]


def rich(text: str) -> list[dict]:
    text = text or ""
    return [{"text": {"content": text[i:i + 2000]}} for i in range(0, min(len(text), 2000 * 100), 2000)] or []


def plain(prop: dict) -> str:
    return "".join(t.get("plain_text", "") for t in prop.get("rich_text", prop.get("title", [])))


# ---------------------------------------------------------------- CSV backup

def read_csv() -> list[dict]:
    if not CSV_FILE.exists():
        return []
    with open(CSV_FILE, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(rows: list[dict]) -> None:
    CSV_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CSV_FILE, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)


def save_row(row: dict) -> None:
    rows = [r for r in read_csv() if r["job_id"] != row["job_id"]] + [row]
    write_csv(rows)


# ---------------------------------------------------------------- Notion rows

def properties(cfg: dict, row: dict, resume_upload_id: str | None) -> dict:
    c, p = cfg["columns"], {}
    p[c["company"]] = {"title": rich(row["company"] or "Unknown company")}
    if row.get("role"):
        p[c["role"]] = {"rich_text": rich(row["role"])}
    if row.get("location"):
        p[c["location"]] = {"rich_text": rich(row["location"])}
    if row.get("url"):
        p[c["url"]] = {"url": row["url"]}
    if row.get("status"):
        p[c["status"]] = {"status": {"name": row["status"]}}
    if row.get("applied_at"):
        p[c["applied_at"]] = {"select": {"name": row["applied_at"]}}
    if row.get("applied_date"):
        p[c["applied_date"]] = {"date": {"start": row["applied_date"]}}
    if c.get("note"):  # notes stay in the CSV unless tracker.yaml maps a Note column
        p[c["note"]] = {"rich_text": rich(row.get("note", ""))}
    if c.get("need") and row.get("need", "") != row.get("need_shown", ""):
        # Only when helper's own "what I need from you" text changed (set, edited, or cleared).
        p[c["need"]] = {"rich_text": rich(row.get("need", ""))}
    if resume_upload_id:
        p[c["resume"]] = {"files": [{"type": "file_upload", "file_upload": {"id": resume_upload_id},
                                     "name": Path(row["resume_file"]).name}]}
    return p


def find_by_url(cfg: dict, url: str) -> str | None:
    if not url:
        return None
    res = api("POST", f"databases/{cfg['database_id']}/query",
              {"filter": {"property": cfg["columns"]["url"], "url": {"equals": url}}, "page_size": 5})
    return res["results"][0]["id"] if res.get("results") else None


def push(cfg: dict, row: dict, upload_resume: bool) -> str:
    """Create or update the row's Notion page. Returns the page id."""
    page_id = row.get("notion_page_id") or find_by_url(cfg, row.get("url", ""))
    upload_id = None
    if upload_resume and row.get("resume_file"):
        pdf = ROOT / row["resume_file"]
        if pdf.exists():
            upload_id = upload_file(pdf)
    props = properties(cfg, row, upload_id)
    if page_id:
        api("PATCH", f"pages/{page_id}", {"properties": props})
    else:
        page_id = api("POST", "pages", {"parent": {"database_id": cfg["database_id"]}, "properties": props})["id"]
    row["need_shown"] = row.get("need", "")
    return page_id


# ---------------------------------------------------------------- commands

def cmd_check() -> int:
    cfg = config()
    db = api("GET", f"databases/{cfg['database_id']}")
    props = db["properties"]
    ok = True
    print(f"Database: {''.join(t['plain_text'] for t in db['title'])}")
    for logical, name in cfg["columns"].items():
        found = name in props
        ok &= found
        print(f"  {'OK     ' if found else 'MISSING'} {logical:<13} -> {name!r}" + (f" ({props[name]['type']})" if found else ""))
    status_opts = {o["name"] for o in props.get(cfg["columns"]["status"], {}).get("status", {}).get("options", [])}
    for logical, name in cfg["status_values"].items():
        if name not in status_opts:
            ok = False
            print(f"  MISSING status option {name!r} (for {logical})")
    select_opts = {o["name"] for o in props.get(cfg["columns"]["applied_at"], {}).get("select", {}).get("options", [])}
    for logical, name in cfg["applied_at_values"].items():
        if name not in select_opts:
            ok = False
            print(f"  MISSING Applied At option {name!r} (for {logical})")
    unsynced = [r for r in read_csv() if r.get("synced") != "yes"]
    print(f"{'All good.' if ok else 'Fix the MISSING items in profile/tracker.yaml.'} "
          f"{len(unsynced)} CSV row(s) waiting to sync.")
    return 0 if ok else 1


def cmd_find(company: str, url: str | None, as_json: bool = False) -> int:
    cfg = config()
    c = cfg["columns"]
    filters = [{"property": c["company"], "title": {"contains": company}}]
    if url:
        filters.append({"property": c["url"], "url": {"equals": url}})
    res = api("POST", f"databases/{cfg['database_id']}/query", {"filter": {"or": filters}, "page_size": 50})
    rows = res.get("results", [])
    if as_json:
        by_page = {r.get("notion_page_id", "").replace("-", ""): r["job_id"] for r in read_csv() if r.get("notion_page_id")}
        out = []
        for r in rows:
            p = r["properties"]
            out.append({"page_id": r["id"], "job_id": by_page.get(r["id"].replace("-", ""), ""),
                        "company": plain(p[c["company"]]), "role": plain(p.get(c["role"], {})),
                        "status": (p.get(c["status"], {}).get("status") or {}).get("name", ""),
                        "applied_date": (p.get(c["applied_date"], {}).get("date") or {}).get("start", ""),
                        "url": p.get(c["url"], {}).get("url") or ""})
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0
    for r in rows:
        p = r["properties"]
        status = (p.get(c["status"], {}).get("status") or {}).get("name", "")
        applied = (p.get(c["applied_date"], {}).get("date") or {}).get("start", "")
        # Full role title: the year or term at the end is what tells duplicates apart.
        print(f"  {plain(p[c['company']])[:25]:<25} {status:<12} {applied or '-':<11} "
              f"{plain(p.get(c['role'], {}))}  {p.get(c['url'], {}).get('url') or ''}")
    local = [r for r in read_csv() if company.lower() in r["company"].lower() or (url and r["url"] == url)]
    for r in local:
        if r.get("synced") != "yes":
            print(f"  (not yet in Notion) {r['company'][:25]:<25} {r['role'][:45]:<45} {r['status']:<12} {r['url']}")
    print(f"{len(rows)} row(s) in Notion" + (f", {len(local)} in the CSV backup" if local else ""))
    return 0


STAGES = ["in_progress", "applied", "oa", "interview", "offer"]  # forward order; rejected can follow any but offer


def cmd_set_status(page_id: str | None, job_id: str | None, status: str, add_note: str | None, force: bool) -> int:
    cfg = config()
    c, vals = cfg["columns"], cfg["status_values"]
    if status not in vals or status in ("in_progress", "not_submitted"):
        raise NotionError(f"status must be one of: applied, oa, interview, offer, rejected (got {status!r})")
    target = vals[status]
    rows = read_csv()
    norm = lambda x: (x or "").replace("-", "")  # noqa: E731
    row = next((r for r in rows if (job_id and r["job_id"] == job_id)
                or (page_id and norm(r.get("notion_page_id")) == norm(page_id))), None)
    if job_id and not row:
        raise NotionError(f"no CSV row for job {job_id}")
    page_id = page_id or (row or {}).get("notion_page_id")
    if not page_id:
        raise NotionError(f"job {job_id} has no Notion page yet; run notion.py sync first")
    props = api("GET", f"pages/{page_id}")["properties"]
    current = (props.get(c["status"], {}).get("status") or {}).get("name", "")
    name = f"{plain(props[c['company']])} | {plain(props.get(c['role'], {}))[:50]}"
    if current == target:
        print(f"No change: {name} is already {target}")
        return 0
    rank = {vals[k]: i for i, k in enumerate(STAGES)}
    if not force:
        why = ("it is already an Offer" if current == vals["offer"]
               else "it is already Rejected" if current == vals["rejected"]
               else f"that would move it back from {current}" if status != "rejected" and current in rank
               and rank[target] < rank[current] else "")
        if why:
            print(f"Not changed: {name} -> {target}: {why} (--force overrides)")
            return 2
    update = {c["status"]: {"status": {"name": target}}}
    if c.get("need") and row and row.get("need_shown"):
        update[c["need"]] = {"rich_text": []}  # helper's "what I need from you" line no longer applies
    api("PATCH", f"pages/{page_id}", {"properties": update})
    if row:
        row.update({"status": target, "need": "", "need_shown": "", "synced": "yes",
                    "updated_at": datetime.now().isoformat(timespec="seconds")})
        if add_note:
            row["note"] = (row.get("note", "").rstrip() + f"\n{date.today():%Y-%m-%d}: {add_note}").strip()
        write_csv(rows)
    print(f"Notion updated: {name} | {current or '-'} -> {target}" + ("" if row else " (no CSV row; note not kept)"))
    return 0


def applied_at_option(cfg: dict, value: str) -> str:
    """A key or option name from tracker.yaml's applied_at_values -> the Notion option."""
    vals = cfg["applied_at_values"]
    for key, option in vals.items():
        if value.lower() in (key.lower(), option.lower()):
            return option
    raise NotionError(f"unknown Applied At {value!r}; use one of: " + ", ".join(sorted(set(vals.values()))))


def cmd_upsert(job_id: str, status: str | None, note: str | None, add_note: str | None,
               applied_date: str | None, resume: str | None, need: str | None = None,
               applied_at: str | None = None) -> int:
    cfg = config()
    folder = JOBS / job_id
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        raise NotionError(f"no jobs/{job_id}/meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if applied_at:
        meta["applied_at"] = applied_at_option(cfg, applied_at)
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    row = next((r for r in read_csv() if r["job_id"] == job_id), None) or {"job_id": job_id, "note": ""}
    platform = meta.get("platform", "generic")
    row.update({"company": meta.get("company") or "", "role": meta.get("role") or "",
                "location": meta.get("location") or "", "url": meta.get("url") or "", "platform": platform,
                "applied_at": meta.get("applied_at")
                              or cfg["applied_at_values"].get(platform, cfg["applied_at_values"]["default"]),
                "notion_page_id": row.get("notion_page_id") or meta.get("notion_page_id", "")})
    if status:
        row["status"] = cfg["status_values"].get(status, status)
    if note is not None:
        row["note"] = note
    if add_note:
        row["note"] = (row.get("note", "").rstrip() + f"\n{date.today():%Y-%m-%d}: {add_note}").strip()
    if need is not None:
        row["need"] = " ".join(need.split())
    if row.get("status") == cfg["status_values"]["applied"]:
        row["need"] = ""  # applied: nothing more is needed from the user
    if applied_date:
        row["applied_date"] = f"{date.today():%Y-%m-%d}" if applied_date == "today" else applied_date
    if resume:
        pdf = (ROOT / resume) if not Path(resume).is_absolute() else Path(resume)
        if pdf.suffix.lower() != ".pdf" or not pdf.exists():
            raise NotionError(f"resume must be an existing PDF: {resume}")
        pdf = pdf.resolve()
        if not pdf.is_relative_to(ROOT):  # a file she used herself: keep a copy with the job
            pdf = Path(shutil.copy2(pdf, folder / pdf.name)).resolve()
        row["resume_file"] = pdf.relative_to(ROOT).as_posix()
    row["synced"], row["updated_at"] = "no", datetime.now().isoformat(timespec="seconds")
    save_row(row)
    try:
        page_id = push(cfg, row, upload_resume=bool(resume))
    except NotionError as exc:
        print(f"Saved to tracker/applications.csv, but Notion wasn't updated: {exc}. Run notion.py sync later.")
        return 1
    row["notion_page_id"], row["synced"] = page_id, "yes"
    save_row(row)
    meta["notion_page_id"] = page_id
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Notion updated: {row['company']} | {row['role'][:50]} | {row.get('status', '')}"
          + (f" | applied {row['applied_date']}" if row.get("applied_date") else "")
          + (" | resume uploaded" if resume else "")
          + (f" | needs from you: {row['need']}" if row.get("need") else ""))
    return 0


def pull_applied(cfg: dict, rows: list[dict]) -> None:
    """Rows waiting on the user: if she marked one Applied in Notion herself (e.g. a form she
    filled by hand), copy that into the CSV so the push below clears helper's need note."""
    c, applied = cfg["columns"], cfg["status_values"]["applied"]
    for row in rows:
        if not (row.get("need_shown") and row.get("notion_page_id")) or row.get("status") == applied:
            continue
        p = api("GET", f"pages/{row['notion_page_id']}")["properties"]
        if (p.get(c["status"], {}).get("status") or {}).get("name") == applied:
            row["status"], row["need"], row["synced"] = applied, "", "no"
            row["_keep_files"] = True  # she may have uploaded her own file; don't replace it
            row["applied_date"] = (p.get(c["applied_date"], {}).get("date") or {}).get("start") or row.get("applied_date", "")
            print(f"  marked Applied in Notion: {row['company']} | {row['role'][:50]} (clearing the note)")


def cmd_sync() -> int:
    cfg = config()
    rows, failed = read_csv(), 0
    try:
        pull_applied(cfg, rows)
    except NotionError as exc:
        print(f"  couldn't check Notion for rows you marked Applied: {exc}")
    for row in rows:
        if row.get("synced") == "yes":
            continue
        try:
            row["notion_page_id"] = push(cfg, row, upload_resume=not row.pop("_keep_files", False))
            row["synced"] = "yes"
            print(f"  synced {row['company']} | {row['role'][:50]}")
        except NotionError as exc:
            failed += 1
            print(f"  FAILED {row['company']} | {row['role'][:50]}: {exc}")
    write_csv(rows)
    print("Nothing to sync." if not rows else f"Done; {failed} failed.")
    return 1 if failed else 0


def main() -> int:
    p = argparse.ArgumentParser(description="Notion application tracker.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    f = sub.add_parser("find")
    f.add_argument("--company", required=True)
    f.add_argument("--url")
    f.add_argument("--json", action="store_true", help="JSON with page ids and job ids")
    t = sub.add_parser("set-status")
    g = t.add_mutually_exclusive_group(required=True)
    g.add_argument("--page")
    g.add_argument("--job")
    t.add_argument("status", help="oa | interview | offer | rejected | applied")
    t.add_argument("--add-note", help="local CSV note (never written to Notion)")
    t.add_argument("--force", action="store_true", help="allow moving back or changing an Offer/Rejected row")
    u = sub.add_parser("upsert")
    u.add_argument("job_id")
    u.add_argument("--status")
    g = u.add_mutually_exclusive_group()
    g.add_argument("--note")
    g.add_argument("--add-note")
    u.add_argument("--applied-date")
    u.add_argument("--resume")
    u.add_argument("--need", help='one line: what helper needs from the user ("" clears it)')
    u.add_argument("--applied-at", help="where she applied, if not the form's platform (e.g. linkedin)")
    sub.add_parser("sync")
    a = p.parse_args()
    try:
        if a.cmd == "check":
            return cmd_check()
        if a.cmd == "find":
            return cmd_find(a.company, a.url, a.json)
        if a.cmd == "set-status":
            return cmd_set_status(a.page, a.job, a.status, a.add_note, a.force)
        if a.cmd == "upsert":
            return cmd_upsert(a.job_id, a.status, a.note, a.add_note, a.applied_date, a.resume, a.need,
                              a.applied_at)
        return cmd_sync()
    except NotionError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
