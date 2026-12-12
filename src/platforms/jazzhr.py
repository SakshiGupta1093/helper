"""JazzHR application forms (<company>.applytojob.com/apply/<code>/<slug>).

One page: each field sits in a `.resumator-field-wrapper` with a `.resumator-label` div
(no <label for>), the resume goes in through "Attach resume" (a plain file input), and the
"Submit Application" button posts the form. Companies can add their own questions and a
voluntary EEO block to the same page.

Most JazzHR forms carry a reCAPTCHA "I'm not a robot" checkbox. helper never touches it:
`submit` stops with `captcha` until the user has ticked it, then presses Submit.

Field kinds: text, textarea, tel, date, select (native), file, checkbox, checkbox_group,
radio_group.
"""

from __future__ import annotations

import re
import time

from platforms import FillError
from platforms.greenhouse import best_match, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.icims import _captcha_visible, reveal_challenge
from platforms.jobvite import _choose_select, _parse_date, _set_box

NAME = "jazzhr"
JAZZ_URL = re.compile(r"\.applytojob\.com/", re.I)
FORM_MARKER = "#resumator-firstname-value, form#form_submit_new_resume input.resumator-field"
CONFIRM = re.compile(r"thank you for (applying|your application|your interest|submitting)|thanks for applying"
                     r"|(application|resume) (has been |was )?(successfully )?(submitted|received|sent)"
                     r"|you have (successfully )?applied|successfully (applied|submitted)", re.I)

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
  const wrapperOf = el => el.closest('.resumator-field-wrapper, fieldset, li') || el.parentElement;
  const fieldsIn = w => w ? w.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]), select, textarea').length : 0;
  const rawLabel = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${esc(el.id)}"]`); if (l) t = T(l); }
    const w = wrapperOf(el);
    if (!t && w) { const l = w.querySelector('.resumator-label, legend'); if (l) t = T(l); }
    if (!t) t = el.getAttribute('aria-label') || el.placeholder || '';
    return t.trim();
  };
  const errorOf = el => {
    const w = wrapperOf(el);
    const n = w && [...w.querySelectorAll('[class*="error"], [role=alert]')]
      .find(e => shown(e) && !e.querySelector('input, select, textarea') && T(e));
    return n ? T(n) : '';
  };
  const optLabel = b => {
    const l = b.id && document.querySelector(`label[for="${esc(b.id)}"]`);
    const t = T(l || b.closest('label'));
    if (t) return t;
    const next = b.nextSibling;
    return ((next && next.textContent) || b.value || '').replace(/\s+/g, ' ').trim();
  };
  const isPlaceholder = o => o.value === '' || /^\s*(-+\s*)?(select|choose|please select)\b.*$/i.test(T(o));
  const out = [], groups = new Set();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (/captcha/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    if (!el.id && !el.name) continue;
    const raw = rawLabel(el), w = wrapperOf(el);
    let label = raw.replace(star, '').trim();
    // One label over several boxes ("Location": Address / City / State / Postal).
    if (fieldsIn(w) > 1 && el.placeholder && type !== 'radio' && type !== 'checkbox') label = `${label}: ${el.placeholder}`;
    const base = { key: el.id || el.name, selector: el.id ? `[id="${el.id}"]` : `[name="${el.name}"]`, label,
                   required: !!(el.required || el.getAttribute('aria-required') === 'true' || star.test(raw)),
                   help: '', error: errorOf(el), section: '' };
    const sameName = el.name ? document.querySelectorAll(`input[type="${type}"][name="${esc(el.name)}"]`) : [];
    if (type === 'radio' || (type === 'checkbox' && sameName.length > 1)) {
      if (groups.has(el.name)) continue;
      groups.add(el.name);
      const boxes = [...sameName];
      out.push({ ...base, key: el.name, selector: `[name="${el.name}"]`, kind: type === 'radio' ? 'radio_group' : 'checkbox_group',
                 required: boxes.some(b => b.required) || base.required,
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
    if (type === 'file') {
      // The input can sit behind an "Attach resume" link that a person clicks first.
      // Older pages wrap it in .resumator-field-wrapper; newer ones in a .form-group (#resumator-resume).
      const box = el.closest('.resumator-field-wrapper, #resumator-resume, .form-group') || w;
      const attach = box && box.querySelector('#resumator-choose-upload, a[id*="choose-upload"]');
      out.push({ ...base, kind: 'file', accept: el.accept || '', value: el.files && el.files[0] ? el.files[0].name : '',
                 visible: shown(el) || shown(attach) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      out.push({ ...base, kind: 'select', multi: el.multiple,
                 options: [...el.options].filter(o => !isPlaceholder(o)).map(o => T(o)),
                 value: [...el.selectedOptions].filter(o => !isPlaceholder(o)).map(o => T(o)).join(', '),
                 visible: shown(el) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date'].includes(type) ? type : 'text');
    out.push({ ...base, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  return out;
}
"""
ERRORS_JS = r"""() => {
  const T = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const form = document.getElementById('form_submit_new_resume') || document.body;
  return [...form.querySelectorAll('[class*="error"], [role=alert]')]
    .filter(e => shown(e) && !e.querySelector('input, select, textarea')).map(T).filter(Boolean);
}"""
RECAPTCHA_JS = r"""() => {
  const box = document.querySelector('.g-recaptcha iframe[src*="recaptcha"][src*="anchor"]');
  const resp = document.querySelector('textarea[name="g-recaptcha-response"]');
  if (!box || !resp) return null;
  const r = box.getBoundingClientRect();
  return { shown: r.width > 0 && r.height > 0, solved: !!resp.value };
}"""
STEP_JS = r"""() => ({ title: document.title, url: location.href,
  headings: [...document.querySelectorAll('h1, h2, h3')].map(h => (h.innerText || '').replace(/\s+/g, ' ').trim())
            .filter(Boolean).slice(0, 10) })"""


# ---------------------------------------------------------------- finding the form

def _frames(page) -> list:
    return [page.main_frame] + [f for f in page.frames if f != page.main_frame and f.url and JAZZ_URL.search(f.url)]


def _form_shown(frame) -> bool:
    try:
        loc = frame.locator(FORM_MARKER)
        return loc.count() > 0 and loc.first.is_visible()
    except Exception:  # noqa: BLE001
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
    m = re.search(r"/apply/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else None


def owns_tab(url: str, meta: dict) -> bool:
    code = _job_code(meta.get("application_url") or meta.get("final_url") or meta.get("url") or "")
    return bool(url and code and JAZZ_URL.search(url) and _job_code(url) == code)


APPLY_TEXT = re.compile(r"^[^a-z0-9]*apply( now| for this (job|position|role))?[^a-z0-9]*$", re.I)


def open_form(page):
    frame = find_form(page, timeout_s=6)
    if frame is None:
        # Some career pages show the form only after "Apply" (never "Apply with LinkedIn").
        for f in _frames(page):
            loc = f.locator("a, button").filter(has_text=APPLY_TEXT)
            for i in range(min(loc.count(), 6)):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        el.click(timeout=8000)
                        frame = find_form(page, timeout_s=15)
                        break
                except Exception:  # noqa: BLE001
                    continue
            if frame:
                break
    return frame


# ---------------------------------------------------------------- reading and filling

def read_values(frame) -> list[dict]:
    return frame.evaluate(EXTRACT_JS)


def extract(frame) -> list[dict]:
    return read_values(frame)


def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    inp = frame.locator(field["selector"]).first
    if not inp.is_visible():
        link = frame.locator("#resumator-choose-upload, #resumator-resume-switch-upload").filter(visible=True)
        if not link.count():
            raise FillError("the file box is hidden and there's no visible 'Attach resume' link")
        link.first.click()
        frame.wait_for_timeout(500)
    inp.set_input_files(path)
    frame.wait_for_timeout(800)
    got = inp.evaluate("e => e.files && e.files[0] ? e.files[0].name : ''")
    if got != name:
        raise FillError(f"the file box holds {got!r} after choosing {name}")
    errs = _errors(frame)
    if errs:
        raise FillError(f"upload of {name} shows an error: {errs[:3]}")
    return f"attached {name}"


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
    if kind == "date":
        value = _parse_date(value).isoformat()
    loc.scroll_into_view_if_needed()
    loc.focus()
    loc.fill(value)
    loc.blur()
    got = loc.input_value()
    if kind == "tel" or re.search(r"phone", field.get("label", ""), re.I):
        if re.sub(r"\D", "", got)[-10:] != re.sub(r"\D", "", value)[-10:]:
            raise FillError(f"phone shows {got!r} after typing {value!r}")
    elif got != value:
        raise FillError(f"field shows {got[:60]!r} after typing")
    return value if len(value) <= 80 else value[:77] + "..."


# ---------------------------------------------------------------- submitting

def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:  # noqa: BLE001
        return ""


def _errors(frame) -> list[str]:
    try:
        return sorted(set(frame.evaluate(ERRORS_JS)))[:12]
    except Exception:  # noqa: BLE001
        return []


def _confirm_texts(page) -> set[str]:
    return {m.group(0).lower() for f in _frames(page) for m in CONFIRM.finditer(_body_text(f))}


def _confirmation(page, baseline=frozenset()) -> dict | None:
    for f in _frames(page):
        for m in CONFIRM.finditer(_body_text(f)):
            if m.group(0).lower() not in baseline:
                return {"status": "confirmed", "detail": m.group(0)}
    return None


def _show_checkbox(page, frame) -> None:
    """Bring the tab forward with the "I'm not a robot" box in view (nothing is clicked)."""
    try:
        page.bring_to_front()
        frame.locator(".g-recaptcha").first.scroll_into_view_if_needed()
        page.evaluate("() => window.scrollBy(0, 150)")
    except Exception:  # noqa: BLE001
        pass


def _recaptcha(frame) -> dict | None:
    try:
        return frame.evaluate(RECAPTCHA_JS)
    except Exception:  # noqa: BLE001
        return None


def wait_outcome(page, frame, baseline, dialogs: list, timeout_s: float = 60) -> dict:
    deadline, errors_seen_at = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        if _captcha_visible(page):
            reveal_challenge(page)
            return {"status": "captcha", "detail": "a picture CAPTCHA is showing; the user has to solve it"}
        done = _confirmation(page, baseline)
        if done:
            return done
        if dialogs:
            return {"status": "errors", "detail": dialogs[:5]}
        cur = find_form(page, timeout_s=0.5)
        errs = _errors(cur) if cur else []
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": errs}
    return {"status": "unknown", "detail": {"note": "no confirmation, CAPTCHA, or error appeared; check the screenshot",
                                            **_step_info(page)}}


def _step_info(page) -> dict:
    try:
        return page.main_frame.evaluate(STEP_JS)
    except Exception:  # noqa: BLE001
        return {}


def submit(page, frame) -> dict:
    rc = _recaptcha(frame)
    if rc and rc["shown"] and not rc["solved"]:
        _show_checkbox(page, frame)
        return {"status": "captcha", "detail": "tick \"I'm not a robot\" in helper's Chrome (and solve any picture "
                                               "puzzle), then run submit again; nothing was sent"}
    btn = frame.locator("#resumator-submit-resume").filter(visible=True)
    if not btn.count():
        btn = frame.locator("input[type=button], input[type=submit], button").filter(
            has_text=re.compile(r"submit", re.I)).filter(visible=True)
    if not btn.count():
        raise FillError("couldn't find a visible Submit Application button")
    dialogs: list[str] = []

    def on_dialog(d):  # JazzHR reports some problems in a browser alert
        dialogs.append(d.message)
        try:
            d.accept()
        except Exception:  # noqa: BLE001
            pass

    page.on("dialog", on_dialog)
    baseline = _confirm_texts(page)
    pause(0.6, 1.4)
    try:
        btn.first.click(timeout=8000)
    except Exception:  # noqa: BLE001  (a cookie banner over the button: press it from the keyboard)
        btn.first.focus()
        btn.first.press("Enter")
    try:
        return wait_outcome(page, frame, baseline, dialogs)
    finally:
        page.remove_listener("dialog", on_dialog)


def outcome(page) -> dict:
    """Look for a result without clicking anything."""
    if _captcha_visible(page):
        reveal_challenge(page)
        return {"status": "captcha", "detail": "a CAPTCHA challenge is showing"}
    done = _confirmation(page)
    if done:
        return done
    return {"status": "not_submitted", "detail": _step_info(page)}


def enter_code(page, frame, code: str) -> dict:
    raise FillError("JazzHR forms don't ask for emailed codes; check the browser window")
