"""Jobvite application forms (jobs.jobvite.com/<company>/job/<id>/apply).

The form is an AngularJS page with native inputs and <select>s labelled by <label for>.
Files go in through attachment buttons (the resume's "Select", "Add Cover Letter") that
open a small menu with a "File" option (a file input). A run is one or more steps: each
step's main button says "Next" until the last one, which sends the application. Steps
swap in place without loading a new page, so a step change is noticed by the visible
fields changing.

Field kinds: text, textarea, tel, date, select (native), file (attachment button),
checkbox, checkbox_group, radio_group.

Safety: hidden fields are never filled, a CAPTCHA is left for the user, and "Apply with
LinkedIn / Indeed" is never used.
"""

from __future__ import annotations

import re
import time
from datetime import date

from platforms import FillError
# Shared helpers (kept in the working handlers so those stay unchanged).
from platforms.greenhouse import best_match, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.greenhouse import _check as check_box
from platforms.icims import CODE_INPUTS_JS, _captcha_visible, reveal_challenge  # noqa: F401

NAME = "jobvite"
JOBVITE_URL = re.compile(r"\.jobvite\.com/", re.I)
CONFIRM = re.compile(r"thank you for (applying|your application|your interest|submitting)|thanks for applying"
                     r"|(application|resume) (has been |was )?(successfully )?(submitted|received|sent)"
                     r"|you have (successfully )?applied|successfully (applied|submitted)|application complete", re.I)
CODE_TEXT = re.compile(r"(verification|security|one[- ]time) (code|passcode)|enter the code|code (was |has been )?sent", re.I)
NEXT_LABEL = re.compile(r"^(next|continue)\b", re.I)
FINAL_LABEL = re.compile(r"^(submit|send)\b|^apply( now)?$|^finish\b", re.I)

EXTRACT_JS = r"""
() => {
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const esc = v => CSS.escape(v);
  const star = /\*\s*$/;
  const FILE = /[^\s/\\]+\.(pdf|docx?|txt|rtf|odt)\b/ig;
  const wrapperOf = el => el.closest('.jv-form-field, fieldset, .jv-apply-section, li') || el.parentElement;
  const labelOf = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${esc(el.id)}"]`); if (l) t = T(l); }
    if (!t) t = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
                  .map(i => T(document.getElementById(i))).join(' ').trim();
    if (!t) { const w = wrapperOf(el); const l = w && w.querySelector('label, legend'); if (l) t = T(l); }
    if (!t) t = el.getAttribute('aria-label') || el.placeholder || '';
    return t.trim();
  };
  const errorOf = el => {
    const w = wrapperOf(el);
    const n = w && [...w.querySelectorAll('[class*="error"], [class*="message"], [role=alert]')]
      .find(e => shown(e) && !e.querySelector('input, select, textarea, label') && T(e));
    return n ? T(n) : '';
  };
  const helpOf = el => {
    const w = wrapperOf(el);
    const n = w && w.querySelector('[class*="description"], [class*="instruction"], [class*="help"]');
    return n ? T(n).slice(0, 600) : '';
  };
  const sectionOf = el => {
    let n = wrapperOf(el);
    while (n && n !== document.body) {
      let p = n.previousElementSibling;
      while (p) {
        const hs = p.matches('h1,h2,h3,h4,legend') ? [p] : [...p.querySelectorAll('h1,h2,h3,h4,legend')];
        if (hs.length) return T(hs[hs.length - 1]).slice(0, 80);
        p = p.previousElementSibling;
      }
      n = n.parentElement;
    }
    return '';
  };
  const isPlaceholder = o => o.value === '' || o.value === '?' || /^\s*select an option/i.test(T(o));
  const optLabel = b => { const l = b.id && document.querySelector(`label[for="${esc(b.id)}"]`);
                          return T(l || b.closest('label')) || b.value; };
  const out = [], groups = new Set();

  // Attachment buttons (resume, cover letter). Each opens a menu with a file input.
  const ATTACH_SKIP = /^(cancel|save|close|remove|delete|x|×)$/i;
  for (const sec of document.querySelectorAll('.jv-apply-with, .jv-additional-files')) {
    for (const b of sec.querySelectorAll('button')) {
      const text = (b.getAttribute('aria-label') || T(b)).trim();
      if (!text || ATTACH_SKIP.test(text) || b.closest('.jv-add-attachment')) continue;
      if (/linkedin|indeed|social/i.test(text)) continue;
      const head = (b.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => T(document.getElementById(i))).join(' ').trim();
      const label = head || text;
      const key = /resume|cv\b/i.test(label) ? 'resume' : /cover/i.test(label) ? 'cover_letter'
                : 'file_' + label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
      if (out.some(f => f.key === key)) continue;
      const files = T(sec).match(FILE) || [];
      out.push({ key, selector: '', kind: 'file', label: label.replace(star, '').replace(/^add /i, '').trim(),
                 required: b.getAttribute('aria-required') === 'true' || star.test(head),
                 help: '', error: errorOf(b), section: T(sec.querySelector('h3')).slice(0, 80),
                 button: text, value: files.join(', '), visible: shown(b) });
    }
  }

  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'file'].includes(type)) continue;
    if (/captcha/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    if (el.closest('.jv-add-attachment, .flatpickr-calendar')) continue;  // upload menus, date picker parts
    if (!el.id && !el.name) continue;
    const label = labelOf(el);
    const base = { key: el.id || el.name, selector: el.id ? `[id="${el.id}"]` : `[name="${el.name}"]`,
                   label: label.replace(star, '').trim(),
                   required: !!(el.required || el.getAttribute('aria-required') === 'true' || star.test(label)),
                   help: helpOf(el), error: errorOf(el), section: sectionOf(el) };
    const sameName = el.name ? document.querySelectorAll(`input[type="${type}"][name="${esc(el.name)}"]`) : [];
    if (type === 'radio' || (type === 'checkbox' && sameName.length > 1)) {
      if (groups.has(el.name)) continue;
      groups.add(el.name);
      const boxes = [...sameName], fs = el.closest('fieldset');
      const w = el.closest('.jv-form-field');
      const gl = (fs && T(fs.querySelector('legend'))) || (w && T(w.querySelector('.jv-form-field-label, label:not([for])'))) || base.label;
      out.push({ ...base, key: el.name, selector: `[name="${el.name}"]`, kind: type === 'radio' ? 'radio_group' : 'checkbox_group',
                 label: gl.replace(star, '').trim(), required: boxes.some(b => b.required) || star.test(gl) || base.required,
                 options: boxes.map(optLabel), value: boxes.filter(b => b.checked).map(optLabel),
                 visible: boxes.some(b => shown(b) || shown(b.closest('label')) ||
                                          shown(b.id && document.querySelector(`label[for="${esc(b.id)}"]`))) });
      continue;
    }
    if (type === 'checkbox') {
      const l = el.id && document.querySelector(`label[for="${esc(el.id)}"]`);
      out.push({ ...base, kind: 'checkbox', label: (T(l || el.closest('label')) || base.label).replace(star, '').trim(),
                 value: el.checked, visible: shown(el) || shown(l) || shown(el.closest('label')) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      out.push({ ...base, kind: 'select', multi: el.multiple,
                 options: [...el.options].filter(o => !isPlaceholder(o)).map(o => T(o)),
                 value: [...el.selectedOptions].filter(o => !isPlaceholder(o)).map(o => T(o)).join(', '),
                 visible: shown(el) });
      continue;
    }
    // flatpickr date boxes: the typed input is read-only, a visible alt input may stand in for it.
    if (el._flatpickr) {
      const alt = el._flatpickr.altInput;
      out.push({ ...base, kind: 'date', picker: 'flatpickr', value: el.value || '',
                 visible: shown(el) || shown(alt) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date'].includes(type) ? type : 'text');
    out.push({ ...base, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  return out;
}
"""
FORM_SHOWN_JS = r"""() => {
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  return [...document.querySelectorAll('.jv-apply-step input, .jv-apply-step select, .jv-apply-step textarea, .jv-apply-step button')]
    .some(shown);
}"""
# What identifies a step: its visible field ids and section headings.
SIGNATURE_JS = r"""() => {
  const T = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const ids = [...document.querySelectorAll('input, select, textarea')].filter(shown).map(e => e.id || e.name).filter(Boolean);
  const heads = [...document.querySelectorAll('h1, h2, h3')].filter(shown).map(T);
  return ids.join('|') + ' # ' + heads.join('|');
}"""
ERRORS_JS = r"""() => {
  const T = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  return [...document.querySelectorAll('.jv-apply-error, [class*="error"], [role=alert]')]
    .filter(e => shown(e) && !e.querySelector('input, select, textarea, label') && !e.closest('.jv-add-attachment'))
    .map(T).filter(Boolean);
}"""
STEP_JS = r"""() => {
  const T = el => (el ? (el.innerText || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return { title: document.title,
           headings: [...document.querySelectorAll('h1, h2, h3, legend')].filter(shown).map(T).filter(Boolean).slice(0, 12) };
}"""


# ---------------------------------------------------------------- finding the form

def _frames(page) -> list:
    """The page itself, then any embedded Jobvite frames (company sites can embed the form)."""
    return [page.main_frame] + [f for f in page.frames if f != page.main_frame and f.url and JOBVITE_URL.search(f.url)]


def _form_shown(frame) -> bool:
    try:
        return bool(frame.evaluate(FORM_SHOWN_JS))
    except Exception:  # noqa: BLE001  (detached or navigating frame)
        return False


def find_form(page, timeout_s: float = 15):
    deadline = time.time() + timeout_s
    while True:
        for f in _frames(page):
            if _form_shown(f):
                return f
        if time.time() >= deadline:
            return None
        time.sleep(0.5)


def _job_code(url: str) -> str | None:
    m = re.search(r"/job/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else None


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab: a Jobvite page for the same job (the posting or its /apply page)."""
    code = _job_code(meta.get("application_url") or meta.get("final_url") or meta.get("url") or "")
    return bool(url and code and JOBVITE_URL.search(url) and _job_code(url) == code)


APPLY_TEXT = re.compile(r"^[^a-z0-9]*apply( now| for this (job|position|role))?[^a-z0-9]*$", re.I)


def _click_apply(page) -> bool:
    """On the posting page, use its own Apply link (never "Apply with LinkedIn/Indeed")."""
    for f in _frames(page):
        loc = f.locator("a, button").filter(has_text=APPLY_TEXT)
        try:
            n = min(loc.count(), 6)
        except Exception:  # noqa: BLE001
            continue
        for i in range(n):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=8000)
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def open_form(page):
    frame = find_form(page, timeout_s=6)
    if frame is None and _click_apply(page):
        pause(1.0, 2.0)
        frame = find_form(page, timeout_s=20)
    return frame


# ---------------------------------------------------------------- reading fields

def read_values(frame) -> list[dict]:
    return frame.evaluate(EXTRACT_JS)


def extract(frame) -> list[dict]:
    return read_values(frame)


# ---------------------------------------------------------------- filling

def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:  # noqa: BLE001
        return ""


ATTACH_BUTTON_JS = r"""(key) => {
  const T = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const SKIP = /^(cancel|save|close|remove|delete|x|×)$/i;
  for (const sec of document.querySelectorAll('.jv-apply-with, .jv-additional-files')) {
    for (const b of sec.querySelectorAll('button')) {
      const text = (b.getAttribute('aria-label') || T(b)).trim();
      if (!text || SKIP.test(text) || /linkedin|indeed|social/i.test(text) || !shown(b)) continue;
      const head = (b.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => T(document.getElementById(i) || document.createElement('i'))).join(' ').trim();
      const label = head || text;
      const k = /resume|cv\b/i.test(label) ? 'resume' : /cover/i.test(label) ? 'cover_letter'
              : 'file_' + label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
      if (k === key) return b;
    }
  }
  return null;
}"""
OPEN_MENU_INPUT_JS = r"""() => {
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const menu = [...document.querySelectorAll('.jv-add-attachment')].find(shown);
  return menu ? menu.querySelector('input[type=file]') : null;
}"""


def _upload(frame, field: dict, path: str) -> str:
    """Click the attachment button, then give the file to its menu's "File" option."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    btn = frame.evaluate_handle(ATTACH_BUTTON_JS, field["key"]).as_element()
    if btn is None:
        raise FillError(f"couldn't find the {field['label']!r} button")
    btn.scroll_into_view_if_needed()
    btn.click()
    inp = None
    deadline = time.time() + 6
    while time.time() < deadline:
        frame.wait_for_timeout(300)
        inp = frame.evaluate_handle(OPEN_MENU_INPUT_JS).as_element()
        if inp is not None:
            break
    if inp is None:
        raise FillError("the upload menu didn't open (no 'File' option)")
    inp.set_input_files(path)
    # Jobvite uploads the file (and may read the resume into the form) before showing its name.
    deadline = time.time() + 90
    while time.time() < deadline:
        frame.wait_for_timeout(700)
        if name.lower() in _body_text(frame).lower():
            return f"uploaded {name}"
        errs = _errors(frame)
        if errs:
            raise FillError(f"upload of {name} shows an error: {errs[:3]}")
    raise FillError(f"uploaded {name}, but the form doesn't show the file name")


def _choose_select(frame, field: dict, want) -> str:
    loc = frame.locator(field["selector"]).first
    opts = loc.evaluate("s => [...s.options].filter(o => o.value !== '' && o.value !== '?')"
                        ".map(o => o.text.replace(/\\s+/g, ' ').trim())")
    wants = want if isinstance(want, list) else [want]
    labels = []
    for w in wants:
        idx = best_match(opts, str(w))
        if idx is None:
            raise FillError(f"no option matches {w!r}; options: {opts[:15]}")
        labels.append(opts[idx])
    if len(labels) > 1 and not loc.evaluate("s => s.multiple"):
        raise FillError(f"several values {labels} for a single-choice list")
    loc.scroll_into_view_if_needed()
    loc.select_option(label=labels if isinstance(want, list) else labels[0])
    pause(0.3, 0.7)  # a choice can reveal follow-up questions
    got = loc.evaluate("s => [...s.selectedOptions].map(o => o.text.replace(/\\s+/g, ' ').trim())")
    if sorted(got) != sorted(labels):
        raise FillError(f"list shows {got} after choosing {labels}")
    return ", ".join(labels)


def _parse_date(value: str) -> date:
    v = value.strip()
    if v.lower() == "today":
        return date.today()
    for pat, order in ((r"^(\d{4})-(\d{1,2})-(\d{1,2})$", "ymd"), (r"^(\d{1,2})/(\d{1,2})/(\d{4})$", "mdy")):
        m = re.match(pat, v)
        if m:
            a, b, c = (int(x) for x in m.groups())
            return date(a, b, c) if order == "ymd" else date(c, a, b)
    raise FillError(f"date {value!r} must be MM/DD/YYYY, YYYY-MM-DD, or 'today'")


def _set_picker_date(loc, value: str) -> str:
    d = _parse_date(value)
    loc.evaluate("(el, d) => el._flatpickr.setDate(new Date(d[0], d[1] - 1, d[2]), true)", [d.year, d.month, d.day])
    got = loc.evaluate("el => el._flatpickr.selectedDates.map(x => [x.getFullYear(), x.getMonth() + 1, x.getDate()])")
    if got != [[d.year, d.month, d.day]]:
        raise FillError(f"date picker shows {got} after choosing {d.isoformat()}")
    return f"{d:%m/%d/%Y} (shown as {loc.input_value()!r})"


def _set_box(frame, box, on: bool) -> None:
    """Jobvite draws its own radio/checkbox icons and hides the real input (0x0,
    visibility hidden), so a person clicks the option's label; helper does the same."""
    if box.is_checked() == on:
        return
    if box.is_visible():
        check_box(frame, box, on)
        return
    bid = box.get_attribute("id")
    label = frame.locator(f'label[for="{bid}"]') if bid else box.locator("xpath=ancestor::label[1]")
    if not label.count() or not label.first.is_visible():
        raise FillError("the option's label isn't visible")
    label.first.scroll_into_view_if_needed()
    label.first.click(timeout=6000)
    frame.wait_for_timeout(250)
    if box.is_checked() != on:
        raise FillError(f"option didn't change to {on} after clicking its label")


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if not field.get("visible", True):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]

    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])

    loc = frame.locator(field["selector"]).first
    if kind == "checkbox":
        _set_box(frame, loc, bool(answer.get("check", True)))
        return "checked" if answer.get("check", True) else "unchecked"

    if kind in ("checkbox_group", "radio_group"):
        wants = answer.get("values") or ([answer["value"]] if "value" in answer else [])
        if not wants:
            raise FillError("group needs 'value' or 'values'")
        box_kind = "radio" if kind == "radio_group" else "checkbox"
        boxes = frame.locator(f'input[type="{box_kind}"]{field["selector"]}')
        pairs = [(boxes.nth(i), field["options"][i]) for i in range(boxes.count())]
        picked = []
        for want in wants:
            idx = best_match([label for _, label in pairs], want)
            if idx is None:
                raise FillError(f"no option matches {want!r}; options: {field['options']}")
            picked.append(idx)
        for i, (box, _label) in enumerate(pairs):
            if kind == "radio_group" and i not in picked:
                continue
            _set_box(frame, box, i in picked)
            pause(0.1, 0.3)
        return ", ".join(pairs[i][1] for i in picked)

    if kind == "select":
        want = answer.get("values") or answer.get("value", "")
        if not want:
            raise FillError("dropdown needs 'value' (or 'values' for a multi-select)")
        return _choose_select(frame, field, want)

    value = str(answer.get("value", ""))
    if kind == "date" and field.get("picker") == "flatpickr":
        return _set_picker_date(loc, value)
    if kind == "date":
        value = _parse_date(value).isoformat()  # a native date box takes YYYY-MM-DD
    loc.scroll_into_view_if_needed()
    loc.focus()
    loc.fill(value)
    loc.blur()  # Angular marks the field touched and validates on blur
    got = loc.input_value()
    if kind == "tel":
        if re.sub(r"\D", "", got)[-10:] != re.sub(r"\D", "", value)[-10:]:
            raise FillError(f"phone shows {got!r} after typing {value!r}")
    elif got != value:
        raise FillError(f"field shows {got[:60]!r} after typing")
    return value if len(value) <= 80 else value[:77] + "..."


# ---------------------------------------------------------------- moving between steps

def _errors(frame) -> list[str]:
    try:
        return sorted(set(frame.evaluate(ERRORS_JS)))[:12]
    except Exception:  # noqa: BLE001
        return []


def _signature(frame) -> str:
    try:
        return frame.evaluate(SIGNATURE_JS)
    except Exception:  # noqa: BLE001
        return ""


def _step_info(frame) -> dict:
    try:
        return frame.evaluate(STEP_JS)
    except Exception:  # noqa: BLE001
        return {}


def _label(btn) -> str:
    text = btn.evaluate("b => (b.getAttribute('aria-label') || b.innerText || b.value || '').trim()") or ""
    return re.sub(r"^[^\w]+|[^\w]+$", "", text)


def _primary_button(frame):
    """The step's main button: a visible button labelled Next/Continue or Submit/Send.
    Nothing else is ever pressed."""
    seen = []
    for sel in ("button.jv-button-primary", "button[type=submit]", "input[type=submit]"):
        loc = frame.locator(sel).filter(visible=True)
        for i in range(loc.count()):
            el = loc.nth(i)
            if el.evaluate("b => !!b.closest('.jv-add-attachment, .jv-add-attachment-paste')"):
                continue  # the paste-resume box's own Save button
            text = _label(el)
            seen.append(text)
            if NEXT_LABEL.match(text) or FINAL_LABEL.match(text):
                return el, text
    raise FillError(f"couldn't find a Next/Submit button on this step (buttons: {sorted(set(seen))[:10]})")


def _press(btn) -> None:
    pause(0.6, 1.4)
    try:
        btn.click(timeout=8000)
    except Exception:  # noqa: BLE001  (layout never settles; press it from the keyboard)
        btn.focus()
        btn.press("Enter")


def _confirm_texts(page) -> set[str]:
    return {m.group(0).lower() for f in _frames(page) for m in CONFIRM.finditer(_body_text(f))}


def _confirmation(page, baseline=frozenset()) -> dict | None:
    for f in _frames(page):
        for m in CONFIRM.finditer(_body_text(f)):
            if m.group(0).lower() not in baseline:
                return {"status": "confirmed", "detail": m.group(0)}
    return None


def wait_step(page, frame, before: str, baseline=frozenset(), timeout_s: float = 45) -> dict:
    """After pressing Next/Submit: moved | errors | captcha | needs_code | confirmed | unknown.
    The step swaps in place, so "moved" means the visible fields changed and no errors show."""
    deadline, errors_seen_at = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        if _captcha_visible(page):
            reveal_challenge(page)
            return {"status": "captcha", "detail": "a CAPTCHA challenge is showing (tab brought to the front, "
                                                   "puzzle scrolled into view); the user has to solve it"}
        done = _confirmation(page, baseline)
        if done:
            return done
        cur = find_form(page, timeout_s=1) or frame
        if CODE_TEXT.search(_body_text(cur)) and cur.evaluate(CODE_INPUTS_JS):
            return {"status": "needs_code", "detail": "the form asks for a code sent by email"}
        errs = _errors(cur)
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": errs}
            continue
        errors_seen_at = None
        sig = _signature(cur)
        if sig and sig != before and _form_shown(cur):
            time.sleep(1.0)  # let the new step finish rendering
            return {"status": "moved", "detail": _step_info(cur), "url": page.url}
    return {"status": "unknown", "detail": "no new step, confirmation, or error appeared; check the screenshot"}


def next_step(page, frame) -> dict:
    """Press this step's Next (never the button that sends the application)."""
    btn, label = _primary_button(frame)
    if not NEXT_LABEL.match(label):
        raise FillError(f"this is the last step and its button ({label!r}) sends the application: use `fill.py submit`")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(btn)
    return wait_step(page, frame, before, baseline)


def submit(page, frame) -> dict:
    btn, label = _primary_button(frame)
    if NEXT_LABEL.match(label):
        raise FillError(f"this isn't the last step (its button is {label!r}); use `fill.py next` first")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(btn)
    result = wait_step(page, frame, before, baseline, timeout_s=60)
    if result["status"] == "moved":  # a review or extra step after "Submit" is not a confirmation
        return {"status": "unknown", "detail": f"a new step opened instead of a confirmation: {result['detail']}"}
    return result


def outcome(page) -> dict:
    """Look for a result without clicking anything (e.g. after the user solved a CAPTCHA)."""
    if _captcha_visible(page):
        reveal_challenge(page)
        return {"status": "captcha", "detail": "a CAPTCHA challenge is showing"}
    done = _confirmation(page)
    if done:
        return done
    return {"status": "not_submitted", "detail": _step_info(page.main_frame)}


def enter_code(page, frame, code: str) -> dict:
    for f in _frames(page):
        sels = f.evaluate(CODE_INPUTS_JS)
        if sels and all(sels):
            break
    else:
        raise FillError("couldn't find the code box")
    if len(sels) == 1:
        f.locator(sels[0]).fill(code)
    else:
        if len(code) != len(sels):
            raise FillError(f"code has {len(code)} characters but the form has {len(sels)} boxes")
        for sel, ch in zip(sels, code):
            f.locator(sel).fill(ch)
            pause(0.08, 0.2)
    btn, _label_text = _primary_button(f)
    before, baseline = _signature(f), _confirm_texts(page)
    _press(btn)
    return wait_step(page, f, before, baseline)
