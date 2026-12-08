"""Workday application forms (<tenant>.wdN.myworkdayjobs.com/<lang>/<site>/job/...).

The posting's "Apply" opens a menu; helper picks "Apply Manually" (never "Autofill with
Resume", "Use My Last Application", or the LinkedIn/Indeed buttons). The apply flow is a
row of steps shown in a progress bar: Create Account/Sign In, My Information, My
Experience, Application Questions, Voluntary Disclosures, Self Identify, Review. Each step
is one "page" for fill.py; "Save and Continue" (or "Create Account" / "Sign In" on the
first step) is `next`, and the Review step's "Submit" is `submit`.

Every company is its own Workday tenant with its own account (profile/workday_accounts.txt).

Input ids are generated per page load ("input-4"), so fields are keyed by Workday's
data-automation-id names: a field's wrapper is `formField-<name>`, and fields inside a
repeating entry ("Work Experience 2") are keyed `<entry>:<name>`. The account page has a
box "for robots only" (data-automation-id "beecatcher"): a bot trap, never filled.

Field kinds: text, textarea, password, select (a button that opens a list), multiselect
(a search box whose picks show as chips; "How did you hear about us?", Skills, School),
date (month/day/year boxes), radio_group, checkbox, checkbox_group, file, and action (an
"Add" or "Delete" button, pressed only when a plan says {"click": true}).
"""

from __future__ import annotations

import re
import time
from urllib.parse import unquote
from datetime import date

from platforms import FillError
from platforms.greenhouse import best_match, norm, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.icims import _captcha_visible, reveal_challenge
from platforms.jobvite import _parse_date

NAME = "workday"
WORKDAY_URL = re.compile(r"myworkdayjobs\.com|myworkdaysite\.com|\.workday\.com", re.I)
CONFIRM = re.compile(r"application (has been |was )?(successfully )?submitted|thank you for (applying|your application)"
                     r"|thanks for applying|you have (successfully )?applied|congratulations", re.I)
CODE_TEXT = re.compile(r"(verification|security|one[- ]time) (code|passcode)|enter the code|verify your (email|account)", re.I)
NEXT_LABEL = re.compile(r"^(save and continue|continue|next|create account|sign in|verify)$", re.I)
FINAL_LABEL = re.compile(r"^submit( application)?$", re.I)
TRAP = re.compile(r"beecatcher|honey-?pot|for robots only", re.I)
NOT_PRESSED = re.compile(r"linkedin|indeed|google|apple|facebook|back|cancel|delete|remove|sign out|withdraw|autofill|"
                         r"use my last|save for later|forgot", re.I)

ROOTS_JS = r"""
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const all = sel => [...document.querySelectorAll(sel)];
  const esc = v => CSS.escape(v);
  const aid = el => (el && el.getAttribute('data-automation-id')) || '';
"""

# Each field: {key, selector (the field's wrapper), kind, label, required, options, value,
# visible, error, section}. Options of select lists are read by opening them (in Python).
EXTRACT_JS = r"""
() => {
""" + ROOTS_JS + r"""
  const star = /\s*\*\s*$/;
  const out = [], keys = {};
  const entryOf = el => {
    // A repeating entry: an ancestor whose automation id ends in -N ("workExperience-2"),
    // or a role=group labelled "Work Experience 2".
    for (let a = el.parentElement; a; a = a.parentElement) {
      const id = aid(a);
      if (/^[A-Za-z]+-\d+$/.test(id)) return { name: id, sel: `[data-automation-id="${id}"]` };
      if (a.getAttribute('role') === 'group' && a.getAttribute('aria-labelledby')) {
        const lid = a.getAttribute('aria-labelledby');
        const l = document.getElementById(lid.split(/\s+/)[0]);
        const name = T(l);
        if (name && /\d+$/.test(name)) return { name, sel: `[role=group][aria-labelledby="${lid}"]` };
      }
    }
    return null;
  };
  const sectionOf = el => {
    for (let a = el.parentElement; a; a = a.parentElement) {
      if (a.getAttribute('role') === 'group' || a.tagName === 'SECTION' || a.tagName === 'FIELDSET') {
        const h = a.querySelector('h2, h3, h4, legend');
        if (h && T(h)) return T(h).slice(0, 60);
      }
    }
    return '';
  };
  const uniq = (key) => { keys[key] = (keys[key] || 0) + 1; return keys[key] > 1 ? `${key}#${keys[key]}` : key; };
  const selFor = (base, el) => {
    const hits = all(base);
    const i = hits.indexOf(el);
    return hits.length > 1 && i >= 0 ? `${base} >> nth=${i}` : base;
  };
  const errorOf = w => {
    const n = [...w.querySelectorAll('[data-automation-id="errorMessage"], [role=alert], [data-automation-id*="rror"]')]
                .find(x => shown(x) && T(x) && !/successfully upload|uploaded successfully/i.test(T(x)));
    return n ? T(n).replace(/^error:?\s*/i, '') : '';
  };
  const labelOf = (w, ctl) => {
    let l = w.querySelector('label, legend');
    let t = T(l);
    if (!t && ctl) t = ctl.getAttribute('aria-label') || '';
    if (!t) { const g = w.querySelector('[role=group], [role=radiogroup]');
              const lid = g && g.getAttribute('aria-labelledby'); if (lid) t = T(document.getElementById(lid)); }
    return t;
  };
  const isTrap = el => TRAP.test(`${aid(el)} ${el.name || ''} ${el.id || ''}`) ||
                       TRAP.test(T(el.id ? document.querySelector(`label[for="${esc(el.id)}"]`) : null));
  const TRAP = /beecatcher|honey-?pot|for robots only/i;

  const done = new Set();
  const wrappers = all('[data-automation-id^="formField-"]').filter(w => !w.parentElement.closest('[data-automation-id^="formField-"]'));
  for (const w of wrappers) {
    const ctls = [...w.querySelectorAll('input, textarea, button, [role=spinbutton]')];
    if (ctls.some(isTrap) || TRAP.test(T(w.querySelector('label')))) { ctls.forEach(c => done.add(c)); continue; }
    ctls.forEach(c => done.add(c));
    const file = w.querySelector('input[type=file]');
    // An upload question ("Upload your transcript") has an unnamed wrapper; its box carries
    // the question id ("<id>-FileUpload") and its label is plain text above the drop zone.
    const fu = file && w.querySelector('[data-automation-id$="-FileUpload"]');
    const qid = fu && /^[0-9a-f]{32}-FileUpload$/.test(aid(fu)) ? aid(fu).replace(/-FileUpload$/, '') : '';
    const name = aid(w).slice('formField-'.length) || qid || (file ? 'resume' : 'field');
    const entry = entryOf(w);
    const base = (entry ? `${entry.sel} ` : '') + `[data-automation-id="${aid(w)}"]`;
    const key = uniq(entry ? `${entry.name}:${name}` : name);
    let raw = labelOf(w, ctls[0]);
    if (!raw && qid) raw = T(w).split(/\s*Drop files here/i)[0];
    const f = { key, selector: selFor(base, w), label: raw.replace(star, '').trim(), help: '',
                required: star.test(raw) || ctls.some(c => c.getAttribute('aria-required') === 'true' || c.required),
                error: errorOf(w), section: entry ? entry.name : sectionOf(w), visible: shown(w), value: '' };
    const radios = [...w.querySelectorAll('input[type=radio]')];
    const checks = [...w.querySelectorAll('input[type=checkbox]')];
    const multi = w.querySelector('[data-automation-id="multiselectInputContainer"], input[data-automation-id="searchBox"]');
    const listBtn = w.querySelector('button[aria-haspopup="listbox"], button[aria-haspopup="true"]');
    const dateBox = w.querySelector('[data-automation-id^="dateSection"]');
    const optLabel = b => { const l = b.id && document.querySelector(`label[for="${esc(b.id)}"]`); return T(l) || b.getAttribute('aria-label') || b.value; };
    if (file) {
      out.push({ ...f, kind: 'file', value: [...w.querySelectorAll('[data-automation-id="file-upload-item"], [data-automation-id="fileName"]')].map(T).join(', ') });
    } else if (radios.length) {
      out.push({ ...f, kind: 'radio_group', options: radios.map(optLabel), value: radios.filter(b => b.checked).map(optLabel).join(', ') });
    } else if (multi) {
      const chips = [...w.querySelectorAll('[data-automation-id="selectedItem"]')].map(c => c.getAttribute('title') || T(c));
      out.push({ ...f, kind: 'multiselect', async: true, value: chips });
    } else if (dateBox) {
      const part = p => { const b = w.querySelector(`[data-automation-id="dateSection${p}-input"], [data-automation-id="dateSection${p}"] input`);
                          return b ? (b.value || b.getAttribute('aria-valuetext') || T(b)) : null; };
      const parts = ['Month', 'Day', 'Year'].map(p => [p, part(p)]).filter(([, v]) => v !== null);
      const val = parts.every(([, v]) => /^\d+$/.test(v)) ? parts.map(([, v]) => v).join('/') : '';
      out.push({ ...f, kind: 'date', format: parts.map(([p]) => p[0] === 'Y' ? 'YYYY' : (p[0] === 'M' ? 'MM' : 'DD')).join('/'), value: val });
    } else if (listBtn) {
      const v = T(listBtn) || listBtn.getAttribute('aria-label') || '';
      out.push({ ...f, kind: 'select', value: /^select one$/i.test(v) ? '' : v.replace(/\s*select one\s*$/i, '') });
    } else if (checks.length > 1) {
      out.push({ ...f, kind: 'checkbox_group', options: checks.map(optLabel), value: checks.filter(b => b.checked).map(optLabel) });
    } else if (checks.length === 1) {
      out.push({ ...f, kind: 'checkbox', label: f.label || optLabel(checks[0]), value: checks[0].checked });
    } else {
      const el = w.querySelector('textarea, input');
      if (!el) continue;
      const type = (el.type || '').toLowerCase();
      const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (type === 'password' ? 'password' : 'text');
      out.push({ ...f, kind, value: kind === 'password' ? (el.value ? '(set)' : '') : (el.value || ''),
                 max_length: el.maxLength > 0 ? el.maxLength : null });
    }
  }
  // Boxes outside a formField wrapper: the account page's email/password, consent checkboxes.
  for (const el of all('input, textarea')) {
    if (done.has(el) || isTrap(el)) continue;
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'file', 'radio'].includes(type)) continue;
    if (el.closest('[data-automation-id="multiselectInputContainer"], [role=listbox], [data-automation-id^="dateSection"]')) continue;
    const id = aid(el) || el.name;
    if (!id) continue;
    const l = el.id && document.querySelector(`label[for="${esc(el.id)}"]`);
    const raw = T(l) || el.getAttribute('aria-label') || '';
    if (TRAP.test(raw)) continue;
    const kind = type === 'checkbox' ? 'checkbox' : (type === 'password' ? 'password' : (el.tagName === 'TEXTAREA' ? 'textarea' : 'text'));
    const base = aid(el) ? `${el.tagName.toLowerCase()}[data-automation-id="${aid(el)}"]` : `${el.tagName.toLowerCase()}[name="${esc(el.name)}"]`;
    out.push({ key: uniq(id), selector: selFor(base, el), kind, label: raw.replace(star, '').trim(), help: '',
               required: star.test(raw) || el.required || el.getAttribute('aria-required') === 'true',
               error: '', section: '', visible: shown(el) || shown(l),
               value: kind === 'checkbox' ? el.checked : (kind === 'password' ? (el.value ? '(set)' : '') : el.value) });
  }
  // The account page's switch between its two forms ("Already have an account? Sign In").
  for (const b of all('button[data-automation-id="signInLink"], button[data-automation-id="createAccountLink"]')) {
    if (!shown(b)) continue;
    const name = aid(b) === 'signInLink' ? 'Sign In instead' : 'Create Account instead';
    out.push({ key: 'action:' + name, selector: `button[data-automation-id="${aid(b)}"]`, kind: 'action', label: name,
               required: false, help: '', error: '', section: '', visible: true, value: '' });
  }
  // An entry's Delete: a trash-icon button inside the entry ("Delete Education 2").
  for (const b of all('button')) {
    if (!shown(b) || aid(b) || !b.querySelector('svg.wd-icon-trash')) continue;
    const g = b.closest('[role=group][aria-labelledby]');
    if (!g) continue;
    const lid = g.getAttribute('aria-labelledby');
    const name = T(document.getElementById(lid.split(/\s+/)[0]));
    if (!name) continue;
    out.push({ key: uniq('action:Delete ' + name), selector: `[role=group][aria-labelledby="${lid}"] button:has(svg.wd-icon-trash)`,
               kind: 'action', label: 'Delete ' + name, required: false, help: '', error: '', section: name, visible: true, value: '' });
  }
  // Add / Delete buttons of repeating entries ("Add Work Experience", "Delete Education 2").
  for (const b of all('button[data-automation-id="add-button"], button[data-automation-id="panel-set-delete-button"], button[aria-label^="Add "], button[aria-label^="Delete "]')) {
    if (!shown(b)) continue;
    let name = b.getAttribute('aria-label') || T(b);
    const s = sectionOf(b);
    if (/^add$/i.test(name) && s) name = `Add ${s}`;
    else if (/^add another$/i.test(name) && s) name = `Add Another (${s.replace(/\s+\d+$/, '')})`;
    const base = b.getAttribute('aria-label') ? `button[aria-label="${b.getAttribute('aria-label')}"]` : `button[data-automation-id="${aid(b)}"]`;
    out.push({ key: uniq('action:' + name), selector: selFor(base, b), kind: 'action', label: name, required: false,
               help: '', error: '', section: sectionOf(b), visible: true, value: '' });
  }
  return out;
}
"""

FORM_SHOWN_JS = r"""() => {
""" + ROOTS_JS + r"""
  // The apply flow (not the posting): its step page, or the sign-in / create-account box.
  if (!all('[data-automation-id="applyFlowPage"], [data-automation-id="signInContent"]').some(shown)) return false;
  const boxes = all('input, textarea, button[aria-haspopup]').filter(el =>
    !(el.tagName === 'INPUT' && ['hidden', 'submit', 'button'].includes((el.type || '').toLowerCase())) &&
    !/beecatcher/.test(aid(el)) && shown(el));
  // (The Review step has no boxes, only its Submit button.)
  return boxes.length > 0 || all('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]').some(shown);
}"""
STEP_JS = r"""() => {
""" + ROOTS_JS + r"""
  const active = document.querySelector('[data-automation-id="progressBarActiveStep"]');
  return { step: T(active), url: location.href.slice(0, 140),
           headings: all('h2, h3').filter(shown).map(T).filter(Boolean).slice(0, 10) };
}"""
SIGNATURE_JS = r"""() => {
""" + ROOTS_JS + r"""
  const active = document.querySelector('[data-automation-id="progressBarActiveStep"]');
  const ids = all('[data-automation-id^="formField-"]').filter(shown).map(aid);
  const heads = all('h2, h3').filter(shown).map(T);
  return T(active) + ' # ' + location.pathname + ' # ' + ids.join('|') + ' # ' + heads.join('|');
}"""
ERRORS_JS = r"""() => {
""" + ROOTS_JS + r"""
  const msgs = all('[data-automation-id="errorMessage"], [data-automation-id="errorBanner"], [data-automation-id="inputAlert"], ' +
                   '[data-automation-id="formErrorBanner"], [role=alert]')
    .filter(e => shown(e) && T(e)).map(e => T(e).replace(/^error:?\s*/i, ''));
  // Status notices also use role=alert (the Review step's "<file> successfully uploaded").
  return [...new Set(msgs)].filter(m => !/^errors? found$/i.test(m) && !/successfully upload|uploaded successfully|^saved\b/i.test(m));
}"""
BUTTONS_JS = r"""() => {
""" + ROOTS_JS + r"""
  return all('button, [role=button]').map((b, i) => ({ i, text: T(b) || b.getAttribute('aria-label') || '', id: aid(b),
    shown: shown(b), header: !!b.closest('[data-automation-id="header"], header, nav'),
    disabled: b.disabled || b.getAttribute('aria-disabled') === 'true' })).filter(b => b.shown);
}"""
BUTTON_BY_INDEX_JS = r"""(i) => [...document.querySelectorAll('button, [role=button]')][i] || null"""
# Workday pins a footer (Back / Save and Continue) to the bottom of the window, so a control
# scrolled just into view can sit under it: scroll each one to the middle first.
CENTER_JS = "e => e.scrollIntoView({block: 'center', inline: 'nearest'})"
OPEN_OPTIONS_JS = ROOTS_JS + r"""
  // The open list: Workday renders it in a popup layer at the end of the body. Picked
  // chips of search lists use the same markup inside the field, so they are left out, and
  // only the outermost element of an option counts.
  const cand = all('[role=listbox] [role=option], [data-automation-id="promptOption"], [data-automation-id="menuItem"]')
    .filter(o => shown(o) && !o.closest('[data-automation-id="selectedItemList"], [data-automation-id="multiselectInputContainer"]'));
  const opts = cand.filter(o => !cand.some(p => p !== o && p.contains(o)));
"""
OPTIONS_JS = "() => {" + OPEN_OPTIONS_JS + r"""
  return opts.map(o => (o.getAttribute('data-automation-label') || T(o)).trim());
}"""
OPTION_AT_JS = "(i) => {" + OPEN_OPTIONS_JS + r"""
  return opts[i] || null;
}"""


# ---------------------------------------------------------------- finding the form

def _form_shown(frame) -> bool:
    try:
        return bool(frame.evaluate(FORM_SHOWN_JS))
    except Exception:  # noqa: BLE001
        return False


def find_form(page, timeout_s: float = 15):
    deadline = time.time() + timeout_s
    while True:
        if _form_shown(page.main_frame):
            return page.main_frame
        if time.time() >= deadline:
            return None
        time.sleep(0.5)


def _job(url: str) -> tuple[str, str] | None:
    """(host, job slug) of a posting or apply-flow URL."""
    m = re.search(r"//([^/]+)/(?:[a-z]{2}-[A-Z]{2}/)?[^/]+/job/(?:[^/]+/)?([^/?#]+?_[A-Za-z0-9-]+?)(?:/apply|[/?#]|$)",
                  url or "")
    return (m.group(1).lower(), m.group(2).lower()) if m else None


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab: the same tenant's apply flow for this job, or the tenant's candidate
    home that opens after Submit."""
    want = _job(meta.get("application_url") or meta.get("url") or "")
    if not want or not url:
        return False
    got = _job(url)
    if got:
        return got[0] == want[0] and got[1].split("_")[-1] == want[1].split("_")[-1]
    m = re.search(r"//([^/]+)/", url)
    if not (m and m.group(1).lower() == want[0]):
        return False
    # Sign-in and account-activation pages carry the job in their redirect parameter.
    from urllib.parse import unquote
    if want[1].split("_")[-1] in unquote(unquote(url)).lower():
        return True
    return bool(re.search(r"/userHome|/candidateHome|/applications", url, re.I))


EMAIL_SIGN_IN = '[data-automation-id="SignInWithEmailButton"], button:text-is("Sign in with email")'


def _choose_email_sign_in(page) -> bool:
    """Some tenants (NVIDIA, OCLC) open the account step on a choice of sign-in methods;
    helper takes "Sign in with email", never Apple, Google, or LinkedIn."""
    btn = page.locator(EMAIL_SIGN_IN).filter(visible=True)
    if not btn.count() or page.locator("input:visible").count():
        return False
    btn.first.click()
    pause(1.0, 2.0)
    return True


def open_form(page):
    """From the posting: Apply -> Apply Manually. Never the autofill, last-application,
    or LinkedIn/Indeed choices."""
    frame = find_form(page, timeout_s=4)
    if frame is not None:
        if _choose_email_sign_in(page):
            return find_form(page, timeout_s=20)
        return frame
    if "/apply" not in page.url:
        btn = page.locator('[data-automation-id="adventureButton"], a[role=button]:has-text("Apply")').filter(visible=True)
        if btn.count():
            btn.first.click()
            pause(1.0, 2.0)
    manual = page.locator('[data-automation-id="applyManually"], a[role=button]:text-is("Apply Manually")').filter(visible=True)
    try:
        manual.first.wait_for(timeout=8000)
        manual.first.click()
        pause(1.0, 2.0)
    except Exception:  # noqa: BLE001  (some postings go straight to the flow)
        pass
    frame = find_form(page, timeout_s=8)
    if frame is not None and not _choose_email_sign_in(page):
        return frame
    _choose_email_sign_in(page)
    return find_form(page, timeout_s=20)


# ---------------------------------------------------------------- reading and filling

def read_values(frame) -> list[dict]:
    return frame.evaluate(EXTRACT_JS)


def _open_list(frame, btn):
    btn.evaluate(CENTER_JS)
    btn.click()
    frame.wait_for_timeout(700)


def _list_options(frame, wait_s: float = 4) -> list[str]:
    deadline, last, since = time.time() + wait_s, None, time.time()
    while True:
        opts = [o for o in frame.evaluate(OPTIONS_JS) if o]
        if opts != last:
            last, since = opts, time.time()
        if (opts and time.time() - since > 0.6) or time.time() >= deadline:
            return opts
        frame.wait_for_timeout(250)


def _click_option(frame, idx: int) -> None:
    opt = frame.evaluate_handle(OPTION_AT_JS, idx).as_element()
    if opt is None:
        raise FillError("the list closed before an option was picked")
    opt.evaluate(CENTER_JS)
    opt.click()


LIST_OPEN_JS = r"""() => [...document.querySelectorAll('[data-behavior-click-outside-close]')]
  .some(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })"""


def _close_list(frame) -> None:
    frame.page.keyboard.press("Escape")
    frame.wait_for_timeout(300)
    # A search list whose search found nothing can reopen a moment later (its emptied box
    # starts a new search) and then lies over the next field; taking focus off the box and
    # pressing Escape again closes it.
    for _ in range(3):
        frame.wait_for_timeout(500)
        if not frame.evaluate(LIST_OPEN_JS):
            return
        frame.evaluate("() => document.activeElement && document.activeElement.blur()")
        frame.page.keyboard.press("Escape")


def extract(frame) -> list[dict]:
    """Every field, with each select list's options (read by opening the list)."""
    fields = read_values(frame)
    for f in fields:
        if f["kind"] != "select" or not f.get("visible"):
            continue
        btn = frame.locator(f["selector"]).first.locator('button[aria-haspopup]').first
        try:
            _open_list(frame, btn)
            f["options"] = [o for o in _list_options(frame) if not re.fullmatch(r"select one", o, re.I)]
        except Exception as exc:  # noqa: BLE001
            f["options_error"] = f"{type(exc).__name__}: {exc}"[:120]
        finally:
            _close_list(frame)
    return fields


def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:  # noqa: BLE001
        return ""


def _wrapper(frame, field: dict):
    loc = frame.locator(field["selector"]).first
    if not loc.count():
        raise FillError("field is no longer on the page (re-extract)")
    return loc


def _visible_now(frame, field: dict) -> bool:
    try:
        return frame.locator(field["selector"]).first.is_visible()
    except Exception:  # noqa: BLE001
        return False


def _fill_text(loc, kind: str, value: str) -> str:
    loc.evaluate(CENTER_JS)
    loc.click()
    loc.press("Control+A")
    loc.press("Backspace")
    if len(value) > 200:
        loc.fill(value)
    else:
        loc.press_sequentially(value, delay=25)
    loc.press("Tab")
    got = loc.input_value()
    if kind == "password":
        if got != value:
            raise FillError("password field didn't take the value")
        return "(secret entered)"
    digits = re.sub(r"\D", "", value)
    if got.strip() != value.strip() and not (len(digits) >= 7 and re.sub(r"\D", "", got) == digits
                                             and not re.search(r"[A-Za-z]", value)):
        raise FillError(f"field shows {got[:60]!r} after typing")  # (phone numbers may be reformatted)
    return value if len(value) <= 80 else value[:77] + "..."


def _choose_select(frame, field: dict, want: str) -> str:
    w = _wrapper(frame, field)
    btn = w.locator('button[aria-haspopup]').first
    _open_list(frame, btn)
    opts = _list_options(frame)
    idx = best_match(opts, want)
    if idx is None:
        _close_list(frame)
        raise FillError(f"no option matches {want!r}; options: {opts[:20]}")
    _click_option(frame, idx)
    frame.wait_for_timeout(600)
    got = re.sub(r"\s+", " ", btn.inner_text()).strip()
    if norm(got) != norm(opts[idx]):
        raise FillError(f"list shows {got!r} after choosing {opts[idx]!r}")
    return opts[idx]


def _chips(w) -> list[str]:
    return [re.sub(r"\s+", " ", t).strip() for t in
            w.locator('[data-automation-id="selectedItem"]').evaluate_all(
                "els => els.map(e => e.getAttribute('title') || e.innerText)")]


def _same(a: str, b: str) -> bool:
    """Same item: equal, or equal once a "(...)" note is dropped ("Amazon Web Services
    (AWS)"). Nothing looser: catalogs hold "Python Sqlite3" next to "Python" and
    "Communication Access Programming Language (CAPL)" next to "Communication"."""
    na, nb = norm(a), norm(b)
    bare = lambda s: re.sub(r"\s*\([^)]*\)", "", s).strip()  # noqa: E731
    return na == nb or bare(na) == bare(nb)


def _exact_idx(opts: list[str], want: str) -> int | None:
    return next((i for i, o in enumerate(opts) if _same(o, want)), None)


def _remove_chip(w, text: str) -> None:
    names = _chips(w)
    if text not in names:
        return
    chip = w.locator('[data-automation-id="selectedItem"]').nth(names.index(text))
    chip.locator('[data-automation-id="DELETE_charm"]').first.click(force=True)
    time.sleep(0.6)


NO_ITEMS = re.compile(r"^no items\.?$", re.I)


def _clear_box(box) -> None:
    """Empty a search box. Ctrl+A does not select a search box's text in Workday's lists,
    so the text is replaced the way Playwright's fill does it, then checked."""
    if not box.input_value():
        return
    box.fill("")
    if box.input_value():
        box.press("End")
        for _ in range(len(box.input_value())):
            box.press("Backspace")
    if box.input_value():
        raise FillError(f"couldn't clear the search box ({box.input_value()!r})")


def _fresh_options(frame, before: list[str], wait_s: float) -> list[str]:
    """The list after a search: wait until it differs from what showed before Enter (a list
    left open keeps the previous search's hits until the new ones arrive)."""
    deadline = time.time() + wait_s
    while time.time() < deadline and frame.evaluate(OPTIONS_JS) == before:
        frame.wait_for_timeout(250)
    return _list_options(frame, wait_s=2)


def _wait_new_chip(w, have: list[str], wait_s: float) -> list[str]:
    deadline = time.time() + wait_s
    while True:
        new = [c for c in _chips(w) if c not in have]
        if new or time.time() >= deadline:
            return new
        time.sleep(0.3)


def _pick_one(frame, w, box, want: str, search: str | None) -> str:
    have = _chips(w)
    hit = next((c for c in have if _same(c, want)), None)
    if hit:
        return hit
    _close_list(frame)  # a list left open by the previous field would be read as this one's
    box.evaluate(CENTER_JS)
    try:
        box.click(timeout=3000)
    except Exception:  # noqa: BLE001  (once a pick is made, its chip row lies over the search box)
        box.focus()
    _clear_box(box)
    text = search or want
    box.press_sequentially(text, delay=50)
    if box.input_value().strip() != text:
        got = box.input_value()
        _clear_box(box)
        raise FillError(f"search box held {got!r} after typing")
    # Some lists show hits while typing; others search on Enter, and until then a list left
    # open still shows the previous search's hits. Only an exact hit is ever taken (plans
    # name the catalog's own wording), so a stale or loose hit is never picked.
    opts = [o for o in _list_options(frame, wait_s=2) if not NO_ITEMS.match(o)]
    idx = _exact_idx(opts, want)
    if idx is None:
        raw = frame.evaluate(OPTIONS_JS)
        box.press("Enter")  # a search with exactly one hit is picked by Workday itself
        new = _wait_new_chip(w, have, 2.5)
        if new:
            hit = next((c for c in new if _same(c, want)), None)
            for c in new:
                if c != hit:  # Workday's only hit isn't what the plan names: take it back out
                    _remove_chip(w, c)
            if hit:
                return hit
            raise FillError(f"only hit {new} (removed)")
        opts = [o for o in _fresh_options(frame, raw, wait_s=6) if not NO_ITEMS.match(o)]
        idx = _exact_idx(opts, want)
        if idx is None:
            _clear_box(box)  # left in the box, a missed search would prefix the next one
            _close_list(frame)
            raise FillError(f"no exact hit; hits: {opts[:8]}")
    _click_option(frame, idx)
    new = _wait_new_chip(w, have, 4)
    if not new:
        # A category can carry the same name as the option inside it ("GM Careers Website"
        # > "GM Careers Website", "Job Alert"): the click opened it, so pick inside.
        inner = [o for o in _list_options(frame, wait_s=2) if not NO_ITEMS.match(o)]
        j = _exact_idx(inner, want)
        if j is not None and inner != opts:
            opts, idx = inner, j
            _click_option(frame, idx)
            new = _wait_new_chip(w, have, 4)
    for c in new:
        if not _same(c, opts[idx]):  # the list changed under the click
            _remove_chip(w, c)
    if not any(_same(c, opts[idx]) for c in new):
        _close_list(frame)
        raise FillError(f"{opts[idx]!r} didn't show as picked")
    return opts[idx]


def _choose_multi(frame, field: dict, wants: list[str], search: str | None = None) -> str:
    """A search list: each value is searched and its matching hit picked (it shows as a
    chip). Every value is tried even when one isn't found (a skill missing from the
    company's catalog); the misses are reported together at the end."""
    w = _wrapper(frame, field)
    box = w.locator('input[data-automation-id="searchBox"], input').first
    picked, missed = [], []
    for want in wants:
        try:
            picked.append(_pick_one(frame, w, box, want, search))
        except FillError as exc:
            missed.append(f"{want!r}: {exc}")
    _close_list(frame)
    if missed:
        raise FillError(f"picked {picked}; not picked: " + "; ".join(missed))
    return ", ".join(picked)


def _set_date(frame, field: dict, value: str) -> str:
    """Month/day/year boxes. Plans give MM/YYYY, MM/DD/YYYY, YYYY-MM-DD, or "today"."""
    w = _wrapper(frame, field)
    v = value.strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", v)
    if re.fullmatch(r"\d{4}", v):  # year-only boxes (education From / To)
        parts = {"Year": v}
    elif m:
        parts = {"Month": f"{int(m.group(1)):02d}", "Year": m.group(2)}
    else:
        d = _parse_date(v) if v.lower() != "today" else date.today()
        parts = {"Month": f"{d.month:02d}", "Day": f"{d.day:02d}", "Year": str(d.year)}
    typed = []
    for p in ("Month", "Day", "Year"):
        # Each part is a tiny input under a visible "MM" / "YYYY" display; a click on the
        # display puts the cursor in that input, as it does for a person.
        box = w.locator(f'[data-automation-id="dateSection{p}-input"]')
        if not box.count():
            continue
        if p not in parts:
            raise FillError(f"this date asks for a {p.lower()}; give MM/DD/YYYY")
        display = w.locator(f'[data-automation-id="dateSection{p}-display"]')
        target = display.first if display.count() and display.first.is_visible() else box.first
        target.evaluate(CENTER_JS)
        target.click()
        frame.page.keyboard.press("Control+A")
        frame.page.keyboard.type(parts[p], delay=70)
        typed.append(parts[p])
        frame.wait_for_timeout(200)
    if not typed:
        raise FillError("couldn't find the date boxes")
    frame.page.keyboard.press("Tab")
    frame.wait_for_timeout(400)
    got = [b for b in read_values(frame) if b["key"] == field["key"]]
    shown_val = got[0]["value"] if got else ""
    if shown_val and [int(x) for x in shown_val.split("/")] != [int(x) for x in typed]:
        raise FillError(f"date shows {shown_val!r} after typing {'/'.join(typed)!r}")
    return "/".join(typed)


def _set_check(frame, box, on: bool) -> None:
    if box.is_checked() == on:
        return
    try:
        box.evaluate(CENTER_JS)
        box.click(timeout=4000)
    except Exception:  # noqa: BLE001  (a styled box covers the input: click its label)
        bid = box.get_attribute("id")
        frame.locator(f'label[for="{bid}"]').first.click()
    frame.wait_for_timeout(300)
    if box.is_checked() != on:
        raise FillError("checkbox didn't change")


def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    inp = _wrapper(frame, field).locator('input[type=file]').first
    inp.set_input_files(path)
    deadline = time.time() + 90
    while time.time() < deadline:
        frame.wait_for_timeout(800)
        text = _body_text(frame).lower()
        if name.lower() in text and not re.search(r"uploading", text):
            return f"uploaded {name}"
        errs = _errors(frame)
        if errs:
            raise FillError(f"upload of {name} shows an error: {errs[:3]}")
    raise FillError(f"uploaded {name}, but the page doesn't show the file name")


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if TRAP.search(f"{field.get('key', '')} {field.get('label', '')}"):
        raise FillError("this box is a bot trap; helper never fills it")
    if not _visible_now(frame, field):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    if kind == "action":
        if not answer.get("click"):
            raise FillError("an action needs {\"click\": true} in the plan")
        btn = frame.locator(field["selector"]).first
        btn.evaluate(CENTER_JS)
        btn.click()
        frame.wait_for_timeout(1500)
        return f"clicked {field['label']!r}"
    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])
    if kind == "select":
        if not answer.get("value"):
            raise FillError("list needs 'value'")
        return _choose_select(frame, field, str(answer["value"]))
    if kind == "multiselect":
        wants = answer.get("values") or ([answer["value"]] if answer.get("value") else [])
        if not wants:
            raise FillError("search list needs 'value' or 'values'")
        return _choose_multi(frame, field, [str(x) for x in wants], answer.get("search"))
    if kind == "date":
        return _set_date(frame, field, str(answer.get("value", "")))

    w = _wrapper(frame, field)
    if kind == "radio_group":
        want = str(answer.get("value", ""))
        idx = best_match(field.get("options", []), want)
        if idx is None:
            raise FillError(f"no option matches {want!r}; options: {field.get('options')}")
        radio = w.locator("input[type=radio]").nth(idx)
        _set_check(frame, radio, True)
        return field["options"][idx]
    if kind == "checkbox_group":
        wants = answer.get("values") or [answer.get("value")]
        for want in wants:
            idx = best_match(field.get("options", []), str(want))
            if idx is None:
                raise FillError(f"no option matches {want!r}; options: {field.get('options')}")
            _set_check(frame, w.locator("input[type=checkbox]").nth(idx), True)
        return ", ".join(str(x) for x in wants)
    if kind == "checkbox":
        box = w if w.evaluate("e => e.tagName === 'INPUT'") else w.locator("input[type=checkbox]").first
        on = bool(answer.get("check", True))
        _set_check(frame, box, on)
        return "checked" if on else "unchecked"

    box = w if w.evaluate("e => ['INPUT', 'TEXTAREA'].includes(e.tagName)") else w.locator("textarea, input").first
    return _fill_text(box, kind, str(answer.get("value", "")))


# ---------------------------------------------------------------- moving between steps

def _errors(frame) -> list[str]:
    try:
        return frame.evaluate(ERRORS_JS)[:12]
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


PRIMARY_IDS = ("createAccountSubmitButton", "signInSubmitButton", "pageFooterNextButton", "bottom-navigation-next-button")


def _primary_button(frame):
    """The step's main button. Workday covers some buttons with a transparent
    "click_filter" div; the click goes to that cover, as a person's click would."""
    buttons = [b for b in frame.evaluate(BUTTONS_JS) if not b["header"]]
    seen = [b["text"] for b in buttons]
    for b in buttons:
        text = b["text"].strip()
        # A cover is not the button: NVIDIA's sign-in cover is labelled "Submit" while
        # the button under it is "Sign In" (_press clicks through the cover anyway).
        if b["disabled"] or NOT_PRESSED.search(text) or b["id"] == "click_filter":
            continue
        if b["id"] in PRIMARY_IDS or NEXT_LABEL.match(text) or FINAL_LABEL.match(text):
            el = frame.evaluate_handle(BUTTON_BY_INDEX_JS, b["i"]).as_element()
            return el, text
    raise FillError(f"couldn't find a Next/Submit button on this step (buttons: {seen[:14]})")


def _press(frame, btn) -> None:
    pause(0.6, 1.4)
    btn.evaluate(CENTER_JS)
    cover = btn.evaluate_handle(
        "b => [...(b.parentElement ? b.parentElement.querySelectorAll('[data-automation-id=\"click_filter\"]') : [])][0] || null"
    ).as_element()
    target = cover if cover is not None and cover.is_visible() else btn
    try:
        target.click(timeout=8000)
    except Exception:  # noqa: BLE001
        btn.focus()
        btn.press("Enter")


def _confirm_texts(page) -> set[str]:
    return {m.group(0).lower() for m in CONFIRM.finditer(_body_text(page.main_frame))}


def _confirmation(page, baseline=frozenset()) -> dict | None:
    # The session can end right as Submit goes through (RaceTrac): the tab lands on the
    # sign-in page with a redirect to the completed-applications list.
    if re.search(r"jobTasks/completed/application", unquote(page.url)):
        return {"status": "confirmed", "detail": "signed out after Submit; redirect to completed applications"
                                                 " (sign in to see 'You've already applied for this job')"}
    for m in CONFIRM.finditer(_body_text(page.main_frame)):
        if m.group(0).lower() not in baseline:
            return {"status": "confirmed", "detail": m.group(0)}
    return None


def wait_step(page, before: str, baseline=frozenset(), timeout_s: float = 45) -> dict:
    """After pressing a step's button: moved | errors | captcha | needs_code | confirmed | unknown."""
    deadline, errors_seen_at = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        if _captcha_visible(page):
            reveal_challenge(page)
            return {"status": "captcha", "detail": "a CAPTCHA challenge is showing; the user has to solve it"}
        done = _confirmation(page, baseline)
        if done:
            return done
        frame = page.main_frame
        try:
            if frame.evaluate("() => document.readyState") != "complete":
                continue
        except Exception:  # noqa: BLE001  (navigating)
            continue
        errs = _errors(frame)
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 2:
                return {"status": "errors", "detail": errs}
            continue
        errors_seen_at = None
        sig = _signature(frame)
        if sig and sig != before:
            if CODE_TEXT.search(_body_text(frame)) and not _form_shown(frame):
                return {"status": "needs_code", "detail": "the page asks to verify the email"}
            if _form_shown(frame):
                time.sleep(1.5)
                return {"status": "moved", "detail": _step_info(frame), "url": page.url}
    return {"status": "unknown", "detail": {"note": "no new step, confirmation, or error appeared; check the screenshot",
                                            **_step_info(page.main_frame)}}


def next_step(page, frame) -> dict:
    btn, label = _primary_button(frame)
    if FINAL_LABEL.match(label):
        raise FillError(f"this step's button ({label!r}) sends the application: use `fill.py submit`")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(frame, btn)
    return wait_step(page, before, baseline)


def submit(page, frame) -> dict:
    btn, label = _primary_button(frame)
    if not FINAL_LABEL.match(label):
        raise FillError(f"this isn't the last step (its button is {label!r}); use `fill.py next` first")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(frame, btn)
    result = wait_step(page, before, baseline, timeout_s=60)
    if result["status"] == "moved":
        return {"status": "unknown", "detail": f"a new page opened instead of a confirmation: {result['detail']}"}
    return result


def outcome(page) -> dict:
    if _captcha_visible(page):
        reveal_challenge(page)
        return {"status": "captcha", "detail": "a CAPTCHA challenge is showing"}
    done = _confirmation(page)
    if done:
        return done
    return {"status": "not_submitted", "detail": _step_info(page.main_frame)}


def enter_code(page, frame, code: str) -> dict:
    raise FillError("Workday verifies accounts with an emailed link, not a code: use inbox.py link and open it")
