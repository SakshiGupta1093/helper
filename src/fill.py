"""Fill a job application form in helper's Chrome window.

    .venv\\Scripts\\python src\\fill.py open <job_id>                 open the form (reuses the posting's tab)
    .venv\\Scripts\\python src\\fill.py extract <job_id> [--page N]   list fields -> jobs\\<job_id>\\fields_pageN.json
    .venv\\Scripts\\python src\\fill.py apply <job_id> [--page N]     fill from plan_pageN.json, verify, screenshot
    .venv\\Scripts\\python src\\fill.py check <job_id> [--page N]     re-read values and errors (changes nothing)
    .venv\\Scripts\\python src\\fill.py submit <job_id> [--approved]  click Submit, report the outcome
    .venv\\Scripts\\python src\\fill.py code <job_id> <code>          type an emailed security code, submit again
    .venv\\Scripts\\python src\\fill.py outcome <job_id>              check for a confirmation without clicking
    .venv\\Scripts\\python src\\fill.py runs                          submitted runs per platform

plan_pageN.json (written by Claude Code):
    {"answers": [{"key": "first_name", "value": "..."},
                 {"key": "resume", "file": "jobs/<job_id>/<resume>.pdf"},
                 {"key": "gdpr_consent", "check": true},
                 {"key": "question_123", "values": ["A", "B"]}],
     "skip": [{"key": "question_456", "reason": "AI-directed question"}]}

First-3 rule: until a platform has 3 confirmed submissions, `submit` refuses to run
without --approved (passed only after the user types "submit").
Exit codes: 0 ok, 1 something failed (see output), 2 usage, 3 needs the user's approval.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
JOBS = ROOT / "jobs"
RUNS_FILE = ROOT / "tracker" / "platform_runs.json"
REVIEW_RUNS = 3

import browser  # noqa: E402
import platforms  # noqa: E402
from platforms import FillError  # noqa: E402


# ---------------------------------------------------------------- job files

def job_dir(job_id: str) -> Path:
    folder = JOBS / job_id
    if not (folder / "meta.json").exists():
        raise FillError(f"no jobs/{job_id}/meta.json; run scrape.py first")
    return folder


def load_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def runs() -> dict:
    return load_json(RUNS_FILE, {}) or {}


# ---------------------------------------------------------------- browser

def find_tab(ctx, folder: Path, meta: dict):
    run = load_json(folder / "run.json", {}) or {}
    known = [u for u in (run.get("form_page_url"), meta.get("final_url"), meta.get("url")) if u]
    for u in known:
        for p in ctx.pages:
            if p.url == u or p.url.split("#")[0] == u.split("#")[0]:
                return p
    page = ctx.new_page()
    page.goto(meta.get("final_url") or meta["url"], wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    return page


def form_for(ctx, folder: Path, meta: dict):
    handler = platforms.load(meta.get("platform", "generic"))
    page = find_tab(ctx, folder, meta)
    page.bring_to_front()
    frame = handler.open_form(page)
    if frame is None:
        raise FillError("couldn't find the application form on the page; check the browser window")
    run = load_json(folder / "run.json", {}) or {}
    run.update({"platform": handler.NAME, "form_page_url": page.url, "frame_url": frame.url})
    save_json(folder / "run.json", run)
    return handler, page, frame


def stitch(parts: list[Path], out: Path) -> None:
    import pymupdf

    pixes = [pymupdf.Pixmap(str(p)) for p in parts]
    pixes = [pymupdf.Pixmap(pymupdf.csRGB, p) if p.alpha or p.n != 3 else p for p in pixes]
    canvas = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, max(p.width for p in pixes),
                                                         sum(p.height for p in pixes)), False)
    canvas.clear_with(255)
    y = 0
    for p in pixes:
        p.set_origin(0, y)
        canvas.copy(p, p.irect)
        y += p.height
    canvas.save(str(out))


# Cookie banners (e.g. OneTrust) force `visibility: visible !important`, so hide with
# !important, and use opacity too, which child elements can't override.
HIDE_PINNED_JS = """(form) => {
  const hidden = [];
  for (const el of document.querySelectorAll('body *')) {
    const pos = getComputedStyle(el).position;
    if ((pos === 'fixed' || pos === 'sticky') && !el.contains(form)) {
      const old = ['visibility', 'opacity'].map(p => [p, el.style.getPropertyValue(p), el.style.getPropertyPriority(p)]);
      hidden.push([el, old]);
      el.style.setProperty('visibility', 'hidden', 'important');
      el.style.setProperty('opacity', '0', 'important');
    }
  }
  window.__helperHidden = hidden;
}"""
RESTORE_PINNED_JS = """() => {
  for (const [el, old] of window.__helperHidden || [])
    for (const [p, v, prio] of old) v ? el.style.setProperty(p, v, prio) : el.style.removeProperty(p);
  window.__helperHidden = [];
}"""


def frame_screenshot(page, frame, path: Path) -> bool:
    """Chrome doesn't paint cross-site iframes outside the viewport in full-page shots, so
    scroll the form through the window one screen at a time and stitch the pieces. Headers
    and cookie banners pinned to the window are hidden while capturing, then restored."""
    el = frame.frame_element()
    box = el.bounding_box()
    if not box or box["height"] < 50:
        return False
    scroll_y = page.evaluate("() => window.scrollY")
    top, total = box["y"] + scroll_y, box["height"]
    vh = page.evaluate("() => window.innerHeight")
    page.evaluate(HIDE_PINNED_JS, el)
    try:
        parts = _capture_parts(page, el, path, top, total, vh)
    finally:
        page.evaluate(RESTORE_PINNED_JS)
    if not parts:
        return False
    stitch(parts, path)
    for p in parts:
        p.unlink(missing_ok=True)
    return True


def _capture_parts(page, el, path: Path, top: float, total: float, vh: float) -> list[Path]:
    parts, done = [], 0.0
    while done < total - 1 and len(parts) < 40:
        page.evaluate(f"() => window.scrollTo(0, {top + done})")
        page.wait_for_timeout(350)
        s = page.evaluate("() => window.scrollY")
        b = el.bounding_box()
        start = top + done - s                     # where the next unseen part sits in the viewport
        end = min(vh, top + total - s)
        if start < -2 or end - start < 1:
            break
        start = max(start, 0.0)
        part = path.with_name(f"{path.stem}_part{len(parts)}.png")
        page.screenshot(path=str(part), clip={"x": b["x"], "y": start, "width": b["width"], "height": end - start})
        parts.append(part)
        done += end - start
    return parts


def screenshot(page, path: Path, frame=None) -> None:
    """Full-page shot; for a form embedded in an iframe, just that form."""
    try:
        if frame is not None and frame != page.main_frame and frame_screenshot(page, frame, path):
            return
        page.screenshot(path=str(path), full_page=True)
    except Exception:  # noqa: BLE001
        page.screenshot(path=str(path))


# ---------------------------------------------------------------- printing

def short(items, n: int = 12) -> str:
    items = list(items)
    s = " / ".join(str(i) for i in items[:n])
    return s + (f" (+{len(items) - n} more)" if len(items) > n else "")


def print_fields(fields: list[dict]) -> None:
    for f in fields:
        flags = ("*" if f["required"] else " ") + ("" if f.get("visible", True) else " HIDDEN")
        line = f"[{f['key']}] {f['kind']}{' multi' if f.get('multi') else ''}{flags}  {f['label'][:110]}"
        if f.get("section"):
            line += f"   <{f['section'][:40]}>"
        print(line)
        if f.get("help"):
            print(f"      help: {f['help'][:200]}")
        if f.get("options"):
            print(f"      options: {short(f['options'])}")
        elif f.get("async"):
            print(f"      options: appear after typing ({f.get('menu_notice') or 'search'})")
        if f.get("value") not in ("", [], False, None):
            print(f"      current: {f['value']!r}"[:160])
        if f.get("error"):
            print(f"      ERROR: {f['error'][:160]}")


# ---------------------------------------------------------------- commands

def cmd_open(job_id: str) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        print(f"Form open ({handler.NAME}): {frame.url[:120]}")
    return 0


def cmd_extract(job_id: str, page_no: int) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        fields = handler.extract(frame)
        save_json(folder / f"fields_page{page_no}.json", {
            "page": page_no, "platform": handler.NAME, "url": page.url, "frame_url": frame.url,
            "extracted_at": datetime.now().isoformat(timespec="seconds"), "fields": fields})
    hidden = sum(not f.get("visible", True) for f in fields)
    print(f"{len(fields)} fields ({sum(f['required'] for f in fields)} required, {hidden} hidden) "
          f"-> jobs/{job_id}/fields_page{page_no}.json")
    print_fields(fields)
    return 0


def resolve_file(path: str) -> str:
    p = Path(path)
    p = p if p.is_absolute() else ROOT / p
    if not p.exists():
        raise FillError(f"file not found: {path}")
    if p.suffix.lower() == ".tex":
        raise FillError("upload the PDF, never the .tex")
    return str(p)


def attached(frame, path: str) -> bool:
    """True if the form already shows this file's name (an uploaded file chip)."""
    try:
        text = frame.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:  # noqa: BLE001
        return False
    return Path(path).name in text


def cmd_apply(job_id: str, page_no: int) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    fields_doc = load_json(folder / f"fields_page{page_no}.json")
    plan = load_json(folder / f"plan_page{page_no}.json")
    if not fields_doc or not plan:
        raise FillError(f"need fields_page{page_no}.json (fill.py extract) and plan_page{page_no}.json")
    by_key = {f["key"]: f for f in fields_doc["fields"]}
    results = []
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        todo = plan.get("answers", [])
        for attempt in range(3):
            waiting = []  # answers whose field isn't on the form yet
            for ans in todo:
                field = by_key.get(ans.get("key"))
                if "file" in ans and attached(frame, ans["file"]):
                    # Upload inputs are replaced by a file chip (so re-extracting drops them, and a
                    # fields file from before the upload points at an input that is gone).
                    results.append({"key": ans["key"], "ok": True, "detail": "already attached"})
                    continue
                if field is None:
                    waiting.append(ans)
                    continue
                try:
                    if "file" in ans:
                        ans = {**ans, "file": resolve_file(ans["file"])}
                    detail = handler.apply_answer(frame, field, ans)
                    results.append({"key": field["key"], "ok": True, "detail": detail})
                except Exception as exc:  # noqa: BLE001  (report every field, keep going)
                    results.append({"key": field["key"], "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:300]})
                handler.pause()
            if not waiting or attempt == 2:
                break
            # Conditional fields (e.g. race only after Hispanic = No) appear once earlier answers
            # are in: re-read the form and try again. Hidden fields are still refused.
            fresh = handler.extract(frame)
            if not any(f["key"] not in by_key for f in fresh):
                break
            by_key = {f["key"]: f for f in fresh}
            save_json(folder / f"fields_page{page_no}.json", {**fields_doc, "fields": fresh,
                      "extracted_at": datetime.now().isoformat(timespec="seconds")})
            print(f"Re-read the form: {len(fresh)} fields; retrying {len(waiting)} answer(s).")
            todo = waiting
        results += [{"key": a.get("key"), "ok": False, "detail": "not on the form (not in fields file)"} for a in waiting]
        after = {f["key"]: f for f in handler.read_values(frame)}
        screenshot(page, folder / f"screenshot_page{page_no}.png", frame)

    planned = {a.get("key") for a in plan.get("answers", [])}
    skipped = {s.get("key") for s in plan.get("skip", [])}
    missing = [f for f in after.values() if f["required"] and f.get("visible", True) and f["key"] not in planned
               and f["key"] not in skipped and f.get("value") in ("", [], False, None)]
    errors = [{"key": k, "error": f["error"]} for k, f in after.items() if f.get("error")]
    save_json(folder / f"apply_page{page_no}.json", {"results": results, "unplanned_required": [f["key"] for f in missing],
                                                     "errors": errors})
    bad = [r for r in results if not r["ok"]]
    print(f"Filled {len(results) - len(bad)}/{len(results)} fields. Screenshot: jobs/{job_id}/screenshot_page{page_no}.png")
    for r in bad:
        print(f"  FAILED [{r['key']}] {r['detail']}")
    for f in missing:
        print(f"  EMPTY REQUIRED [{f['key']}] {f['label'][:100]}")
    for e in errors:
        print(f"  FORM ERROR [{e['key']}] {e['error'][:150]}")
    return 1 if bad or missing or errors else 0


def cmd_check(job_id: str, page_no: int) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        fields = handler.read_values(frame)
    print_fields(fields)
    empty = [f for f in fields if f["required"] and f.get("visible", True) and f.get("value") in ("", [], False, None)]
    print(f"\n{len(empty)} required field(s) empty; {sum(bool(f.get('error')) for f in fields)} showing errors")
    return 1 if empty else 0


def confirm_frame(page, text: str):
    """The embedded frame showing the confirmation text, if any. A full-page shot leaves
    cross-site iframes blank, so the confirmation must be captured from its frame."""
    for f in page.frames:
        if f == page.main_frame:
            continue
        try:
            body = f.evaluate("() => document.body ? document.body.innerText : ''") or ""
        except Exception:  # noqa: BLE001
            continue
        if text and text.lower() in body.lower():
            return f
    return None


def finish(job_id: str, folder: Path, page, handler, outcome: dict) -> int:
    confirmed = outcome["status"] == "confirmed"
    name = "confirmation.png" if confirmed else f"submit_{outcome['status']}.png"
    frame = confirm_frame(page, outcome.get("detail", "")) if confirmed else handler.find_form(page, timeout_s=2)
    screenshot(page, folder / name, frame)
    run = load_json(folder / "run.json", {}) or {}
    run.setdefault("attempts", []).append({"at": datetime.now().isoformat(timespec="seconds"), **outcome})
    if outcome["status"] == "confirmed":
        run["submitted_at"] = datetime.now().isoformat(timespec="seconds")
        counts = runs()
        counts[handler.NAME] = counts.get(handler.NAME, 0) + 1
        save_json(RUNS_FILE, counts)
    save_json(folder / "run.json", run)
    tab = "left open"
    if confirmed:
        # Done with this tab: close it so the open tabs are only the ones that need the user.
        try:
            tab = "closed" if browser.close_page(page) else "blanked (last tab)"
        except Exception as exc:  # noqa: BLE001 - the submit already succeeded
            tab = f"left open ({exc.__class__.__name__})"
    print(json.dumps({**outcome, "screenshot": f"jobs/{job_id}/{name}", "tab": tab}, indent=2))
    return 0 if outcome["status"] == "confirmed" else 1


def cmd_submit(job_id: str, approved: bool) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    platform = meta.get("platform", "generic")
    done = runs().get(platform, 0)
    if done < REVIEW_RUNS and not approved:
        print(f"Not submitted: {platform} has {done} confirmed run(s); the first {REVIEW_RUNS} need the user's "
              f"'submit' before rerunning with --approved.")
        return 3
    run = load_json(folder / "run.json", {}) or {}
    if run.get("submitted_at"):
        print(f"Not submitted: this application was already submitted at {run['submitted_at']}.")
        return 1
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        outcome = handler.submit(page, frame)
        return finish(job_id, folder, page, handler, outcome)


def cmd_code(job_id: str, code: str) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    with browser.attach() as ctx:
        handler, page, frame = form_for(ctx, folder, meta)
        outcome = handler.enter_code(page, frame, code.strip())
        return finish(job_id, folder, page, handler, outcome)


def cmd_outcome(job_id: str) -> int:
    folder = job_dir(job_id)
    meta = load_json(folder / "meta.json")
    if (load_json(folder / "run.json", {}) or {}).get("submitted_at"):
        print("Already recorded as submitted.")
        return 0
    with browser.attach() as ctx:
        handler = platforms.load(meta.get("platform", "generic"))
        page = find_tab(ctx, folder, meta)
        result = handler.outcome(page)
        if result["status"] in ("confirmed", "needs_code", "captcha"):
            return finish(job_id, folder, page, handler, result)
    print(json.dumps({"status": "not_submitted_yet", "detail": result["detail"]}, indent=2))
    return 1


def main() -> int:
    p = argparse.ArgumentParser(description="Fill a job application form.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("open", "extract", "apply", "check", "submit", "code", "outcome"):
        s = sub.add_parser(name)
        s.add_argument("job_id")
        if name in ("extract", "apply", "check"):
            s.add_argument("--page", type=int, default=1)
        if name == "submit":
            s.add_argument("--approved", action="store_true")
        if name == "code":
            s.add_argument("code")
    sub.add_parser("runs")
    a = p.parse_args()
    try:
        if a.cmd == "runs":
            counts = runs()
            for name in platforms.SUPPORTED:
                n = counts.get(name, 0)
                print(f"{name:<12} {n} submitted{'  (review before submit)' if n < REVIEW_RUNS else ''}")
            return 0
        if a.cmd == "open":
            return cmd_open(a.job_id)
        if a.cmd == "extract":
            return cmd_extract(a.job_id, a.page)
        if a.cmd == "apply":
            return cmd_apply(a.job_id, a.page)
        if a.cmd == "check":
            return cmd_check(a.job_id, a.page)
        if a.cmd == "submit":
            return cmd_submit(a.job_id, a.approved)
        if a.cmd == "outcome":
            return cmd_outcome(a.job_id)
        return cmd_code(a.job_id, a.code)
    except (FillError, browser.BrowserError) as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
