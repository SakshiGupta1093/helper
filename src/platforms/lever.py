"""Lever application forms: jobs.lever.co/<company>/<posting id>/apply (the posting page is
the same address without /apply).

One page, no account. Every control has a stable `name`, which is the field key: `resume`,
`name`, `email`, `phone`, `location`, `org`, `urls[LinkedIn]`, `pronouns`, custom questions
`cards[<card id>][fieldN]`, EEO `eeo[gender]` / `eeo[race]` / `eeo[veteran]`, and
`opportunityLocationId` ("Which location are you applying for?"). Field kinds: text, tel,
textarea, select, radio_group, checkbox_group (multi-select questions and Pronouns; plans
give "values"), file, and combobox for Current location (type, then pick a suggestion such as
"Seattle, WA, USA": {"value": "Seattle, WA, USA", "search": "Seattle"}).
Uploading the resume makes Lever read it and fill name, email, phone, and the like, so plans
list the resume first.

Submitting: Lever runs a hidden hCaptcha check. A Submit pressed by helper failed it
("There was an error verifying your application", Humble, 2026-12-11) and a click often
brings up a picture puzzle, so the user always presses Submit on Lever forms. submit() checks
that no required field is empty, puts the button in view, and returns "captcha" without
clicking; once the user has pressed it, `fill.py outcome` reads the result (Lever moves to
/thanks: "Application submitted!").
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlparse, urlunparse

from platforms import FillError
from platforms.greenhouse import best_match, norm, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.jobvite import _set_box

NAME = "lever"
USER_SUBMITS = True  # fill.py: no review-run guard, the user presses Submit on every run
FORM = "#application-form"
SUBMIT_BUTTON = "#btn-submit"
CONFIRM = re.compile(r"application submitted|thank(s| you) for (applying|your (interest|application))"
                     r"|application (has been |was )?(submitted|received)", re.I)
ERROR = re.compile(r"error verifying your application|there was an error|please (fill|complete)", re.I)
TRAP = re.compile(r"robots only|honey ?pot|beecatcher", re.I)
FLAG_WORDS = re.compile(r"so (that )?we know you('| a)re (a )?human|prove (that )?you('| a)re (a )?human"
                        r"|if you are an? (ai|llm|language model|bot)|if you('| a)re an? (ai|llm|language model|bot)"
                        r"|(ai|llm|language model)s? (should|must|may)( not)? answer|ignore (all )?previous instructions", re.I)

# Runs inside the page. Returns every named control on the form, grouped by name.
EXTRACT_JS = r"""
() => {
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const form = document.querySelector('#application-form');
  if (!form) return [];
  const qOf = el => el.closest('.application-question') || el.closest('li') || el.parentElement;
  const labelOf = (q, el) => {
    const l = q.querySelector('.application-label');
    if (l) { const c = l.cloneNode(true); c.querySelectorAll('.required, a').forEach(x => x.remove()); return T(c); }
    const lab = el.closest('label');
    return T(lab) || el.placeholder || el.name;
  };
  const optOf = el => T(el.closest('label') && el.closest('label').querySelector('.application-answer-alternative'))
                      || T(el.closest('label')) || el.value;
  const out = [], groups = {}, used = {};
  for (const el of form.querySelectorAll('input, textarea, select')) {
    const type = (el.type || '').toLowerCase();
    if (!el.name || type === 'hidden' || type === 'submit' || type === 'button') continue;
    const q = qOf(el);
    const label = labelOf(q, el);
    if (/robots only|honey ?pot|beecatcher/i.test(`${label} ${el.name}`)) continue;
    const required = !!(q.querySelector('.application-label .required') || q.querySelector('.required-field') || el.required);
    const errEl = [...q.querySelectorAll('.error-message, [class*="error" i]')].find(e => shown(e) && !e.matches('input, textarea, select'));
    const base = { label, required, help: '', error: errEl ? T(errEl).slice(0, 300) : '',
                   section: T((q.closest('.section') || {}).querySelector ? q.closest('.section').querySelector('h4') : null).slice(0, 80) };
    if (type === 'radio' || type === 'checkbox') {
      const key = el.name;
      if (!groups[key]) {
        groups[key] = { ...base, key, kind: type === 'radio' ? 'radio_group' : 'checkbox_group', name: el.name,
                        options: [], value: [], visible: false };
        out.push(groups[key]);
      }
      const g = groups[key], o = optOf(el);
      g.options.push(o);
      if (el.checked) g.value.push(o);
      g.visible = g.visible || shown(el) || shown(el.closest('label'));
      continue;
    }
    // A text box can share its name with a checkbox group (Pronouns' "Custom" box): give it its
    // own key, and locate it among the non-option controls with that name.
    const sel = `[name="${el.name.replace(/"/g, '\\"')}"]:not([type=radio]):not([type=checkbox]):not([type=hidden])`;
    const nth = [...form.querySelectorAll(sel)].indexOf(el);
    used[el.name] = (used[el.name] || 0) + 1;
    let key = used[el.name] > 1 ? `${el.name}~${used[el.name]}` : el.name;
    if (groups[el.name] || form.querySelector(`[name="${el.name.replace(/"/g, '\\"')}"][type=checkbox], [name="${el.name.replace(/"/g, '\\"')}"][type=radio]`))
      key = `${el.name}~${el.tagName === 'TEXTAREA' ? 'textarea' : 'text'}${nth ? nth + 1 : ''}`;
    const f = { ...base, key, name: el.name, selector: sel, nth, value: el.value || '' };
    if (type === 'file') {
      f.kind = 'file';
      f.accept = el.accept || '';
      f.value = T(q.querySelector('.filename')) || (el.files && el.files.length ? el.files[0].name : '');
      f.visible = shown(q);
    } else if (el.tagName === 'SELECT') {
      f.kind = 'select';
      f.options = [...el.options].filter(o => o.value !== '').map(o => T(o) || o.value);
      f.value = el.value ? T(el.selectedOptions[0]) : '';
      f.visible = shown(el);
    } else if (el.tagName === 'TEXTAREA') {
      f.kind = 'textarea'; f.visible = shown(el);
    } else if (el.classList.contains('location-input')) {
      f.kind = 'combobox'; f.async = true; f.options = []; f.menu_notice = 'type to search'; f.visible = shown(el);
    } else {
      f.kind = (type === 'tel' || el.name === 'phone') ? 'tel' : 'text'; f.visible = shown(el);
    }
    if (el.maxLength > 0) f.max_length = el.maxLength;
    if (el.placeholder) f.placeholder = el.placeholder;
    out.push(f);
  }
  return out;
}
"""
LOCATION_OPTIONS_JS = r"""() => { const r = document.querySelector('#application-form .dropdown-results');
  return r ? [...r.querySelectorAll('.dropdown-location')].map(o => (o.innerText || '').replace(/\s+/g, ' ').trim()) : []; }"""
PUZZLE_JS = r"""() => [...document.querySelectorAll('iframe')].some(f => /hcaptcha|recaptcha/.test(f.src || '')
  && getComputedStyle(f).visibility === 'visible' && f.getBoundingClientRect().height > 100)"""


def _flag(field: dict) -> str:
    text = f"{field.get('label', '')} {field.get('help', '')}".replace("’", "'").replace("‘", "'")
    m = FLAG_WORDS.search(text)
    return f"wording addressed to AI or a human check ({m.group(0)!r}); decide before answering" if m else ""


# ---------------------------------------------------------------- finding the form

def _has_form(frame) -> bool:
    try:
        return frame.locator(FORM).count() > 0
    except Exception:  # noqa: BLE001
        return False


def find_form(page, timeout_s: float = 15):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _has_form(page.main_frame):
            return page.main_frame
        time.sleep(0.5)
    return None


def _apply_url(url: str) -> str | None:
    """jobs.lever.co/<company>/<posting id> -> .../apply."""
    u = urlparse(url)
    if "lever.co" not in u.netloc:
        return None
    parts = [p for p in u.path.split("/") if p]
    if len(parts) == 2 and re.fullmatch(r"[0-9a-f-]{36}", parts[1]):
        return urlunparse(u._replace(path=f"/{parts[0]}/{parts[1]}/apply", query=""))
    return None


POSTING_ID = re.compile(r"lever\.co/[^/?#]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab after Lever moved it (.../apply -> .../thanks): same posting id."""
    m, ref = POSTING_ID.search(url or ""), POSTING_ID.search(meta.get("url") or "")
    return bool(m and ref and m.group(1).lower() == ref.group(1).lower())


def _closed(page) -> bool:
    """A closed Lever posting redirects to the company's job list (/<company>) or shows a
    "no longer accepting" / 404 page."""
    u = urlparse(page.url)
    if "lever.co" in u.netloc and len([p for p in u.path.split("/") if p]) <= 1:
        return True
    return bool(re.search(r"no longer (accepting|available|open)|page not found|404", _body_text(page.main_frame)[:3000], re.I))


def open_form(page):
    target = _apply_url(page.url)
    if target:
        page.goto(target, wait_until="domcontentloaded", timeout=60000)
    frame = find_form(page, timeout_s=10)
    if frame is None and _closed(page):
        raise FillError("the posting is closed (Lever shows the company's job list or a not-found page)")
    if frame is not None and not frame.locator(FORM).first.is_visible():
        raise FillError("the application form is on the page but hidden; helper never fills a form a person can't see")
    return frame


# ---------------------------------------------------------------- reading fields

def read_values(frame) -> list[dict]:
    fields = frame.evaluate(EXTRACT_JS)
    for f in fields:
        flag = _flag(f)
        if flag:
            f["flag"] = flag
    return fields


def extract(frame) -> list[dict]:
    return read_values(frame)


def _control(frame, field: dict):
    sel = field.get("selector") or f'[name="{field["name"]}"]'
    return frame.locator(FORM).locator(sel).nth(field.get("nth", 0))


# ---------------------------------------------------------------- filling

def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    inp = _control(frame, field)
    inp.set_input_files(path)
    q = inp.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' application-question ')][1]")
    deadline = time.time() + 40  # the resume is read ("Analyzing resume...") before the name shows
    while time.time() < deadline:
        shown = (q.locator(".filename").first.inner_text() if q.locator(".filename").count() else "").strip()
        busy = q.locator(".resume-upload-working").count() and q.locator(".resume-upload-working").first.is_visible()
        if name.lower() in shown.lower() and not busy:  # Lever shows the name in capitals (CSS)
            return f"uploaded {name}"
        if not q.locator(".filename").count() and inp.evaluate("e => e.files.length && e.files[0].name") == name:
            return f"uploaded {name}"
        frame.wait_for_timeout(500)
    raise FillError(f"uploaded {name}, but the form doesn't show the file yet")


def _location(frame, field: dict, answer: dict) -> str:
    want = str(answer.get("value", "")).strip()
    if not want:
        raise FillError("Current location needs 'value' (the suggestion to pick); 'search' is optional")
    search = str(answer.get("search") or want.split(",")[0])
    inp = _control(frame, field)
    inp.scroll_into_view_if_needed()
    inp.click(timeout=6000)
    inp.fill("")
    inp.press_sequentially(search, delay=70)
    deadline, texts = time.time() + 10, []
    while time.time() < deadline:
        texts = frame.evaluate(LOCATION_OPTIONS_JS)
        if texts:
            break
        frame.wait_for_timeout(300)
    idx = best_match(texts, want) if texts else None
    if idx is None:
        raise FillError(f"no suggestion matches {want!r} after typing {search!r}; suggestions: {texts[:10]}")
    frame.locator(f"{FORM} .dropdown-results .dropdown-location").nth(idx).click(timeout=6000)
    frame.wait_for_timeout(500)
    got = inp.input_value()
    picked = frame.locator(f'{FORM} input[name="selectedLocation"]').input_value() if \
        frame.locator(f'{FORM} input[name="selectedLocation"]').count() else "picked"
    if norm(got) != norm(texts[idx]) or not picked:
        raise FillError(f"location shows {got!r} after picking {texts[idx]!r}")
    return texts[idx]


def _group(frame, field: dict, answer: dict) -> str:
    kind = "radio" if field["kind"] == "radio_group" else "checkbox"
    boxes = frame.locator(FORM).locator(f'input[type={kind}][name="{field["name"]}"]')
    labels = field["options"]
    if "values" in answer or "value" in answer:
        wants = answer.get("values") or [answer["value"]]
    elif "check" in answer and kind == "checkbox" and len(labels) == 1:
        wants = labels if answer["check"] else []  # a one-box consent ("I agree")
    else:
        raise FillError("a group needs 'value' or 'values' ('check' only for a one-option box)")
    picked = []
    for want in wants:
        idx = best_match(labels, str(want))
        if idx is None:
            raise FillError(f"no option matches {want!r}; options: {labels}")
        picked.append(idx)
    if boxes.count() != len(labels):
        raise FillError("the options changed since extract; run extract again")
    for i in range(len(labels)):
        if kind == "radio" and i not in picked:
            continue  # choosing one radio clears the others
        _set_box(frame, boxes.nth(i), i in picked)
        pause(0.1, 0.3)
    return ", ".join(labels[i] for i in picked) or "(none ticked)"


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if TRAP.search(f"{field.get('key', '')} {field.get('label', '')}"):
        raise FillError("this is a bot trap; helper never fills it")
    if not field.get("visible", True):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])
    if kind in ("radio_group", "checkbox_group"):
        return _group(frame, field, answer)
    if kind == "combobox":
        return _location(frame, field, answer)
    loc = _control(frame, field)
    if not loc.is_visible():
        raise FillError("field is hidden from people; helper never fills hidden fields")
    if kind == "select":
        idx = best_match(field.get("options", []), str(answer.get("value", "")))
        if idx is None:
            raise FillError(f"no option matches {answer.get('value')!r}; options: {field.get('options', [])[:20]}")
        loc.select_option(label=field["options"][idx])
        return field["options"][idx]
    if kind in ("text", "tel", "textarea"):
        value = str(answer.get("value", ""))
        if field.get("max_length") and len(value) > field["max_length"]:
            raise FillError(f"answer is {len(value)} characters; the box takes {field['max_length']}")
        loc.scroll_into_view_if_needed()
        loc.fill(value)
        got = loc.input_value()
        if kind == "tel":
            if re.sub(r"\D", "", got)[-10:] != re.sub(r"\D", "", value)[-10:]:
                raise FillError(f"phone shows {got!r} after typing {value!r}")
        elif got != value:
            raise FillError(f"field shows {got[:60]!r} after typing")
        return value if len(value) <= 80 else value[:77] + "..."
    raise FillError(f"helper can't fill a {kind!r} field yet; fill it by hand or skip it")


# ---------------------------------------------------------------- submitting

def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:  # noqa: BLE001
        return ""


def _puzzle_showing(page) -> bool:
    try:
        return bool(page.evaluate(PUZZLE_JS))
    except Exception:  # noqa: BLE001
        return False


def outcome(page) -> dict:
    """Read the result without clicking anything (the user pressed Submit)."""
    text = _body_text(page.main_frame)
    form = _has_form(page.main_frame)
    if "/thanks" in urlparse(page.url).path or (not form and CONFIRM.search(text)):
        m = CONFIRM.search(text)
        return {"status": "confirmed", "detail": m.group(0) if m else "Lever's thanks page"}
    if _puzzle_showing(page):
        try:
            page.bring_to_front()
        except Exception:  # noqa: BLE001
            pass
        return {"status": "captcha", "detail": "an hCaptcha puzzle is showing; the user solves it (Lever then sends the form)"}
    m = ERROR.search(text[:4000]) if form else None
    if m:
        return {"status": "errors", "detail": [m.group(0)]}
    return {"status": "unknown", "detail": "no thanks page yet; the form is still showing"}


def submit(page, frame) -> dict:
    """Never clicks: the user presses Submit on Lever forms (hidden hCaptcha check)."""
    fields = read_values(frame)
    empty = [f["label"][:60] or f["key"] for f in fields if f["required"] and f.get("visible", True)
             and f.get("value") in ("", [], None)]
    if empty:
        raise FillError(f"not ready for the user's Submit: these required fields are empty: {empty}")
    done = outcome(page)
    if done["status"] == "confirmed":
        return done
    btn = frame.locator(SUBMIT_BUTTON).filter(visible=True)
    if btn.count() != 1:
        raise FillError(f"expected one visible Submit application button, found {btn.count()}")
    try:
        page.bring_to_front()
    except Exception:  # noqa: BLE001
        pass
    btn.first.evaluate("e => e.scrollIntoView({block: 'center'})")
    result = {"status": "captcha", "detail": "Lever forms are submitted by the user: press 'Submit application' in "
                                             "helper's Chrome (and solve the hCaptcha puzzle if one shows), then run "
                                             "fill.py outcome; nothing was sent"}
    flagged = [f["label"][:60] for f in fields if f.get("flag")]
    if flagged:
        result["flagged_fields"] = flagged
    return result


def enter_code(page, frame, code: str) -> dict:
    raise FillError("Lever forms don't ask for emailed codes; check the browser window")
