"""Greenhouse application forms: job-boards.greenhouse.io pages and the embedded job_app iframe.

Field kinds: text, textarea, tel, date, combobox (Greenhouse's searchable dropdowns; some
are "async" and only show options after typing, like Location), select (native), file,
checkbox, checkbox_group, radio_group.

Safety: hidden fields are never filled, the reCAPTCHA field is never touched, and submit
stops at a CAPTCHA challenge or an emailed security code instead of working around it.
"""

from __future__ import annotations

import random
import re
import time
from urllib.parse import urljoin

from platforms import FillError

NAME = "greenhouse"
FORM_FRAME = re.compile(r"greenhouse\.io/(embed/job_app|[^/?#]+/jobs/\d+)", re.I)
FORM_MARKERS = "#first_name, #email, #application-form, #application_form"
# Symbols around the words are allowed (">_ APPLY NOW", "Apply now →").
APPLY_BUTTON = re.compile(r"^[^a-z0-9]*apply( now| here| (for|to) this (job|role|position))?[^a-z0-9]*$", re.I)
CONFIRM = re.compile(r"thank you for applying|thanks for applying|application (has been |was )?(submitted|received)"
                     r"|we('ve| have) received your application|your application has been", re.I)
SEARCH_BOX = re.compile(r"location|\bcity\b|school|university|college", re.I)
CODE_TEXT = re.compile(r"(security|verification) code|enter the code|code (was |has been )?sent", re.I)

# Runs inside the form's frame. Returns every fillable field.
EXTRACT_JS = r"""
() => {
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const esc = v => CSS.escape(v);
  const wrapperOf = el => el.closest('.field-wrapper, .file-upload, fieldset, .checkbox, .application-question, li')
                          || el.parentElement;
  const BAD = /^(attach|dropbox|google drive|enter manually|select\.\.\.|locate me)$/i;
  const labelFor = el => {
    const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    let t = ids.map(i => T(document.getElementById(i))).join(' ').trim();
    if (!t && el.id) { const l = document.querySelector(`label[for="${esc(el.id)}"]`); if (l && !BAD.test(T(l))) t = T(l); }
    if (!t) { const w = wrapperOf(el);
      const l = w && [...w.querySelectorAll('legend, label, .label, [id$="-label"], [id^="upload-label"]')]
                      .map(T).find(x => x && !BAD.test(x));
      if (l) t = l; }
    if (!t) t = el.getAttribute('aria-label') || el.placeholder || '';
    return t.trim();
  };
  const textById = attr => attr.split(/\s+/).filter(Boolean).map(i => T(document.getElementById(i))).filter(Boolean).join(' ');
  const errorOf = el => {
    let e = textById([el.getAttribute('aria-errormessage') || '',
                      ...(el.getAttribute('aria-describedby') || '').split(/\s+/).filter(x => /error/i.test(x))].join(' '));
    if (!e) { const w = wrapperOf(el); const n = w && w.querySelector('.helper-text--error, [class*="error-message"], [id$="-error"]');
              if (n) e = T(n); }
    return e;
  };
  const helpOf = el => {
    let h = textById((el.getAttribute('aria-describedby') || '').split(/\s+/).filter(x => !/error|placeholder/i.test(x)).join(' '));
    if (!h) { const w = wrapperOf(el);
              const n = w && w.querySelector('.description, [class*="description"], .helper-text:not(.helper-text--error)');
              if (n) h = T(n); }
    return h.slice(0, 600);
  };
  const sectionOf = el => {
    let n = wrapperOf(el);
    while (n && n !== document.body) {
      let p = n.previousElementSibling;
      while (p) {
        const hs = p.matches('h1,h2,h3,h4') ? [p] : [...p.querySelectorAll('h1,h2,h3,h4')];
        if (hs.length) return T(hs[hs.length - 1]).slice(0, 80);
        p = p.previousElementSibling;
      }
      n = n.parentElement;
    }
    return '';
  };
  const star = /\*\s*$/;
  const optLabel = b => { const l = b.id && document.querySelector(`label[for="${esc(b.id)}"]`);
                          return T(l || b.closest('label')) || b.value; };
  const out = [], groups = new Set();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (/recaptcha|captcha/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    if (el.classList.contains('iti__search-input')) continue;
    if (!el.id && !el.name) continue;  // dropdowns' internal mirror inputs
    const w = wrapperOf(el), label = labelFor(el);
    const base = { key: el.id || el.name, selector: el.id ? `[id="${el.id}"]` : `[name="${el.name}"]`,
                   label: label.replace(star, '').trim(), required: !!(el.required || el.getAttribute('aria-required') === 'true' || star.test(label)),
                   help: helpOf(el), error: errorOf(el), section: sectionOf(el) };
    const sameName = el.name ? document.querySelectorAll(`input[type="${type}"][name="${esc(el.name)}"]`) : [];
    if (type === 'radio' || (type === 'checkbox' && sameName.length > 1)) {
      if (groups.has(el.name)) continue;
      groups.add(el.name);
      const boxes = [...sameName], fs = el.closest('fieldset');
      const gl = (fs && T(fs.querySelector('legend'))) || base.label;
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
    if (type === 'file') {
      const m = T(w).match(/[^\s/\\]+\.(pdf|docx?|txt|rtf)\b/i);
      out.push({ ...base, kind: 'file', accept: el.accept || '', value: m ? m[0] : '', visible: shown(w) });
      continue;
    }
    if (el.getAttribute('role') === 'combobox' && el.classList.contains('select__input')) {
      const ctl = el.closest('.select__control') || w;  // the value lives in the control, whatever wraps it
      const multi = !!ctl.querySelector('[class*="value-container--is-multi"]');
      out.push({ ...base, kind: 'combobox', multi, options: [],
                 value: multi ? [...ctl.querySelectorAll('.select__multi-value__label')].map(T)
                              : T(ctl.querySelector('.select__single-value')),
                 visible: shown(el) || shown(ctl) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      out.push({ ...base, kind: 'select', multi: el.multiple, options: [...el.options].map(o => T(o) || o.value).filter(Boolean),
                 value: [...el.selectedOptions].map(o => T(o) || o.value).join(', '), visible: shown(el) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date'].includes(type) ? type : 'text');
    out.push({ ...base, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  return out;
}
"""
OPTIONS_JS = """(id) => [...document.querySelectorAll(`[id="react-select-${id}-listbox"] [role=option]`)]
                         .map(o => (o.innerText || '').replace(/\\s+/g, ' ').trim())"""
NOTICE_JS = """() => { const n = document.querySelector('.select__menu-notice, [class*="menu-notice"]');
                       return n ? n.innerText.trim() : ''; }"""
ERRORS_JS = r"""() => [...document.querySelectorAll('.helper-text--error, [id$="-error"], [role=alert], [class*="error-message"]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean)"""
CODE_INPUTS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const ins = [...document.querySelectorAll('input')].filter(vis);
  const boxes = ins.filter(i => i.maxLength === 1 || /security-input|code-input/i.test(i.id + ' ' + i.className));
  if (boxes.length >= 4) return boxes.map(i => i.id ? `[id="${i.id}"]` : null);
  const one = ins.find(i => /code|security/i.test(`${i.id} ${i.name} ${i.getAttribute('aria-label') || ''} ${i.placeholder}`));
  return one ? [one.id ? `[id="${one.id}"]` : `[name="${one.name}"]`] : [];
}"""


def pause(lo: float = 0.25, hi: float = 0.8) -> None:
    time.sleep(random.uniform(lo, hi))


def norm(s) -> str:
    s = str(s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().rstrip("*").strip().lower()


def best_match(options: list[str], want: str) -> int | None:
    """Exact match first, then a unique starts-with, then a unique contains."""
    w, opts = norm(want), [norm(o) for o in options]
    exact = [i for i, o in enumerate(opts) if o == w]
    if exact:
        return exact[0]
    for test in (lambda o: o.startswith(w), lambda o: w in o):
        hits = [i for i, o in enumerate(opts) if test(o)]
        if len(hits) == 1:
            return hits[0]
    return None


# ---------------------------------------------------------------- finding the form

def _has_form(frame) -> bool:
    try:
        return frame.locator(FORM_MARKERS).count() > 0
    except Exception:  # noqa: BLE001  (detached frame)
        return False


def find_form(page, timeout_s: float = 15):
    deadline, scrolled = time.time() + timeout_s, False
    while time.time() < deadline:
        frames = [f for f in page.frames if f.url and FORM_FRAME.search(f.url)] + [page.main_frame]
        for f in frames:
            if _has_form(f):
                return f
        if not scrolled:  # embedded forms often load lazily near the bottom of the page
            try:
                page.mouse.wheel(0, 30000)
            except Exception:  # noqa: BLE001
                pass
            scrolled = True
        time.sleep(0.5)
    return None


NO_SMOOTH_JS = """() => { for (const el of [document.documentElement, document.body]) if (el) el.style.scrollBehavior = 'auto'; }"""


def _no_smooth_scroll(page, frame) -> None:
    """Smooth scrolling keeps fields moving, so clicks never settle. Turn the animation off."""
    for f in {page.main_frame, frame}:
        try:
            f.evaluate(NO_SMOOTH_JS)
        except Exception:  # noqa: BLE001
            pass


def _follow_apply(page):
    """Click (or follow) the first visible Apply button/link, then look for the form.
    Career sites often have a hidden "Apply now" (mobile header) before the visible ones,
    and some put the Greenhouse form on a separate apply page."""
    for f in [page.main_frame, *page.frames]:
        # Match the visible text: accessible names can carry icon labels ("Apply now Arrow").
        for sel in ("a", "button, [role=button]"):
            loc = f.locator(sel).filter(has_text=APPLY_BUTTON)
            try:
                count = min(loc.count(), 8)
            except Exception:  # noqa: BLE001
                continue
            for i in range(count):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    href = el.get_attribute("href") if sel == "a" else None
                    if href and not href.startswith(("#", "javascript:")):
                        page.goto(urljoin(f.url, href), wait_until="domcontentloaded", timeout=60000)
                    else:
                        el.click(timeout=8000)
                except Exception:  # noqa: BLE001
                    continue
                pause(1.0, 2.0)
                frame = find_form(page, timeout_s=20)
                if frame:
                    return frame
    return None


FRAME_CLIPPED_JS = """(e) => {
  for (let p = e; p; p = p.parentElement) {
    const s = getComputedStyle(p), r = p.getBoundingClientRect();
    if (s.display === 'none' || s.visibility === 'hidden') return true;
    if (r.height < 50 || r.width < 50) return true;   // e.g. a height-0, overflow-hidden wrapper
  }
  return false;
}"""


def _frame_shown(frame) -> bool:
    """An embedded form can sit in a collapsed wrapper until "Apply" is clicked. Fields inside
    it still look visible from within the frame, so check the iframe element in the page."""
    if frame.parent_frame is None:
        return True
    try:
        return not frame.frame_element().evaluate(FRAME_CLIPPED_JS)
    except Exception:  # noqa: BLE001  (detached or cross-process quirk: don't block on it)
        return True


def open_form(page):
    frame = find_form(page, timeout_s=8)
    if frame is None or not _frame_shown(frame):
        frame = _follow_apply(page) or frame
    if frame and not _frame_shown(frame):
        raise FillError("the application form is collapsed or hidden on the page (an Apply button "
                        "may need a click); helper never fills a form a person can't see")
    if frame:
        _no_smooth_scroll(page, frame)
    return frame


# ---------------------------------------------------------------- reading fields

def read_values(frame) -> list[dict]:
    return frame.evaluate(EXTRACT_JS)


def _open_menu(inp) -> None:
    """Open a dropdown from the keyboard. Mouse clicks can stall on pages whose layout keeps
    shifting (Playwright waits for the field to hold still), so focus + Arrow Down is used."""
    inp.focus()
    inp.press("ArrowDown")


def _menu_options(frame, key: str) -> tuple[list[str], str]:
    inp = frame.locator(f'[id="{key}"]')
    try:
        _open_menu(inp)
    except Exception:  # noqa: BLE001
        return [], "couldn't open"
    opts: list[str] = []
    for _ in range(8):  # menus can take a moment to render
        frame.wait_for_timeout(200)
        opts = frame.evaluate(OPTIONS_JS, key)
        if opts:
            break
    notice = "" if opts else frame.evaluate(NOTICE_JS)
    inp.press("Escape")
    frame.wait_for_timeout(150)
    return opts, notice


def extract(frame) -> list[dict]:
    fields = read_values(frame)
    for f in fields:
        if f["kind"] == "combobox" and f["visible"]:
            if SEARCH_BOX.search(f"{f['key']} {f['label']}"):
                f["options"], f["async"] = [], True  # results depend on what's typed
                f["menu_notice"] = "type to search"
                continue
            opts, notice = _menu_options(frame, f["key"])
            f["options"] = opts
            if not opts:
                f["async"] = True  # options appear only after typing
                f["menu_notice"] = notice
    return fields


# ---------------------------------------------------------------- filling

OPTION_IDS_JS = """(id) => [...document.querySelectorAll(`[id="react-select-${id}-listbox"] [role=option]`)].map(o => o.id)"""


def _wait_options(frame, key: str, seconds: float) -> list[str]:
    deadline, texts = time.time() + seconds, []
    while time.time() < deadline:
        texts = frame.evaluate(OPTIONS_JS, key)
        if texts:
            break
        frame.wait_for_timeout(250)
    return texts


def _pick_with_keys(frame, inp, key: str, idx: int) -> None:
    """Arrow to option idx (react-select tracks it in aria-activedescendant), then Enter."""
    target = frame.evaluate(OPTION_IDS_JS, key)[idx]
    for _ in range(400):
        if inp.get_attribute("aria-activedescendant") == target:
            break
        ids = frame.evaluate(OPTION_IDS_JS, key)
        cur = inp.get_attribute("aria-activedescendant")
        pos = ids.index(cur) if cur in ids else -1
        inp.press("ArrowDown" if pos < idx else "ArrowUp")
    else:
        raise FillError("couldn't move to the option with the keyboard")
    inp.press("Enter")


def _clear_typed(inp) -> None:
    # Only clear typed text: on an empty multi-select input, fill("") sends Delete, which
    # removes the last chosen chip.
    if inp.input_value():
        inp.fill("")


MULTI_CHIPS_JS = """(key) => {
  const el = document.getElementById(key);
  const ctl = el && el.closest('.select__control');
  return ctl ? [...ctl.querySelectorAll('.select__multi-value__label')].map(e => e.innerText.trim()) : [];
}"""


def _choose(frame, key: str, want: str, is_async: bool) -> str:
    inp = frame.locator(f'[id="{key}"]')
    inp.focus()
    pause(0.15, 0.4)
    _clear_typed(inp)
    inp.press_sequentially(want if is_async else want[:30], delay=random.randint(35, 80))
    texts = _wait_options(frame, key, 8 if is_async else 2.5)
    idx = best_match(texts, want) if texts else None
    if idx is None and not is_async:  # the typed filter hid it; look at the full list
        _clear_typed(inp)
        if not _wait_options(frame, key, 0.6):
            _open_menu(inp)
        texts = _wait_options(frame, key, 2)
        idx = best_match(texts, want)
    if idx is None:
        inp.press("Escape")
        raise FillError(f"no option matches {want!r}; options: {texts[:15]}")
    _pick_with_keys(frame, inp, key, idx)
    pause(0.2, 0.5)
    return texts[idx]


def _check(frame, box, on: bool) -> None:
    if box.is_checked() == on:
        return
    try:
        box.set_checked(on, timeout=4000)
    except Exception:  # noqa: BLE001  (layout never settles, or a styled box hides the input)
        box.focus()
        box.press("Space")
    if box.is_checked() != on:
        raise FillError(f"checkbox didn't change to {on}")


def _group_boxes(frame, field) -> list[tuple]:
    kind = "radio" if field["kind"] == "radio_group" else "checkbox"
    boxes = frame.locator(f'input[type="{kind}"]{field["selector"]}')
    return [(boxes.nth(i), field["options"][i]) for i in range(boxes.count())]


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if not field.get("visible", True):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind, sel = field["kind"], field["selector"]
    loc = frame.locator(sel).first

    if kind == "file":
        path = answer.get("file")
        if not path:
            raise FillError("file field needs 'file' in the plan")
        loc.set_input_files(path)
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        deadline = time.time() + 15
        while time.time() < deadline:  # after upload the input is replaced by a chip with the file name
            if name.lower() in _body_text(frame).lower():
                return f"uploaded {name}"
            frame.wait_for_timeout(400)
        raise FillError(f"uploaded {name}, but the form doesn't show the file name yet")

    if kind == "checkbox":
        _check(frame, loc, bool(answer.get("check", True)))
        return "checked" if answer.get("check", True) else "unchecked"

    if kind in ("checkbox_group", "radio_group"):
        wants = answer.get("values") or ([answer["value"]] if "value" in answer else [])
        if not wants:
            raise FillError("group needs 'value' or 'values'")
        boxes = _group_boxes(frame, field)
        picked = []
        for want in wants:
            idx = best_match([label for _, label in boxes], want)
            if idx is None:
                raise FillError(f"no option matches {want!r}; options: {field['options']}")
            picked.append(idx)
        for i, (box, _label) in enumerate(boxes):
            if kind == "radio_group" and i not in picked:
                continue  # choosing one radio clears the others
            _check(frame, box, i in picked)
            pause(0.1, 0.3)
        return ", ".join(boxes[i][1] for i in picked)

    if kind == "combobox":
        wants = answer.get("values") or [answer.get("value", "")]
        chosen = []
        # A re-run must not re-pick: chosen options drop out of a multi-select's list.
        have = frame.evaluate(MULTI_CHIPS_JS, field["key"]) if field.get("multi") else []
        for want in wants:
            if not want:
                raise FillError("dropdown needs 'value'")
            idx = best_match(have, want) if have else None
            if idx is not None:
                chosen.append(have[idx])
                continue
            chosen.append(_choose(frame, field["key"], want, field.get("async", False)))
        if field.get("multi") and len(chosen) > 1:
            chips = frame.evaluate(MULTI_CHIPS_JS, field["key"])
            missing = [c for c in chosen if c not in chips]
            if missing:
                raise FillError(f"multi-select shows {chips} after choosing {chosen}; missing {missing}")
        return ", ".join(chosen)

    if kind == "select":
        idx = best_match(field["options"], answer.get("value", ""))
        if idx is None:
            raise FillError(f"no option matches {answer.get('value')!r}; options: {field['options'][:15]}")
        loc.select_option(label=field["options"][idx])
        return field["options"][idx]

    value = str(answer.get("value", ""))
    loc.focus()
    loc.fill(value)
    got = loc.input_value()
    if kind == "tel":
        if re.sub(r"\D", "", got)[-10:] != re.sub(r"\D", "", value)[-10:]:
            raise FillError(f"phone shows {got!r} after typing {value!r}")
    elif got != value:
        raise FillError(f"field shows {got[:60]!r} after typing")
    return value if len(value) <= 80 else value[:77] + "..."


# ---------------------------------------------------------------- submitting

def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:  # noqa: BLE001
        return ""


def _form_frames(page) -> list:
    return [page.main_frame] + [f for f in page.frames if f.url and FORM_FRAME.search(f.url)]


def _captcha_visible(page) -> bool:
    for f in page.frames:
        if f.url and re.search(r"recaptcha/.*bframe|hcaptcha.*challenge|challenges\.cloudflare", f.url):
            try:
                box = f.frame_element().bounding_box()
                if box and box["width"] > 100 and box["height"] > 100:
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def wait_outcome(page, baseline: dict, timeout_s: float = 40) -> dict:
    """After a submit click: confirmed | needs_code | captcha | errors | unknown."""
    deadline, errors_seen_at = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        for f in _form_frames(page):
            text = _body_text(f)
            new_confirm = [m.group(0) for m in CONFIRM.finditer(text) if m.group(0).lower() not in baseline.get(f.url, set())]
            if new_confirm or "confirmation" in (f.url or "").lower():
                return {"status": "confirmed", "detail": (new_confirm or [f.url])[0]}
            if CODE_TEXT.search(text) and f.evaluate(CODE_INPUTS_JS):
                return {"status": "needs_code", "detail": "the form asks for a code sent by email"}
        if _captcha_visible(page):
            return {"status": "captcha", "detail": "a CAPTCHA challenge is showing; the user has to solve it"}
        frame = find_form(page, timeout_s=1)
        errs = frame.evaluate(ERRORS_JS) if frame else []
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": sorted(set(errs))[:10]}
    return {"status": "unknown", "detail": "no confirmation, code prompt, or error appeared; check the screenshot"}


def _baseline(page) -> dict:
    return {f.url: {m.group(0).lower() for m in CONFIRM.finditer(_body_text(f))} for f in _form_frames(page)}


def _click_submit(frame) -> None:
    btn = frame.locator("button[type=submit], input[type=submit]").filter(visible=True)
    if not btn.count():
        btn = frame.get_by_role("button", name=re.compile(r"submit", re.I)).filter(visible=True)
    if not btn.count():
        raise FillError("couldn't find a visible Submit button")
    pause(0.6, 1.4)
    try:
        btn.first.click(timeout=6000)
    except Exception:  # noqa: BLE001  (layout never settles; press it from the keyboard)
        btn.first.focus()
        btn.first.press("Enter")


def outcome(page) -> dict:
    """Look for a result without clicking anything (e.g. after the user solved a CAPTCHA)."""
    return wait_outcome(page, {}, timeout_s=6)


def submit(page, frame) -> dict:
    baseline = _baseline(page)
    _click_submit(frame)
    return wait_outcome(page, baseline)


def enter_code(page, frame, code: str) -> dict:
    target = None
    for f in _form_frames(page):
        sels = f.evaluate(CODE_INPUTS_JS)
        if sels and all(sels):
            target = (f, sels)
            break
    if not target:
        raise FillError("couldn't find the security code box")
    f, sels = target
    if len(sels) == 1:
        f.locator(sels[0]).fill(code)
    else:
        if len(code) != len(sels):
            raise FillError(f"code has {len(code)} characters but the form has {len(sels)} boxes")
        for sel, ch in zip(sels, code):
            f.locator(sel).fill(ch)
            time.sleep(random.uniform(0.08, 0.2))
    baseline = _baseline(page)
    _click_submit(frame if _has_form(frame) else f)
    return wait_outcome(page, baseline)
