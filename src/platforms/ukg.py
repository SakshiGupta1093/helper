"""UKG Pro Recruiting (UltiPro) application forms (recruiting.ultipro.com/<TENANT>/JobBoard/...).

"Apply now" leads to UKG's sign-in (signin-us.ultipro.com): a new candidate signs up with
email + password (the shared account password, typed only into password fields), may be
asked to verify the email, and then goes through the application wizard, one step at a
time. Each sign-in page and wizard step is one "page" for fill.py.

UKG builds pages from web components (<ukg-button>, ...), some with shadow roots, so field
reading and button finding look inside open shadow roots too.

Uploading the resume on the application page opens a parse-review screen (contact, work,
education, skills) whose "Save and continue" is a step of its own; the questions show after it.

Field kinds: text, textarea, tel, date, password, select (native), file, checkbox,
checkbox_group, radio_group, and action (a section button such as "Add Education" or
"Remove <skill>", pressed only when a plan says {"click": true}).
"""

from __future__ import annotations

import re
import time

from platforms import FillError
from platforms.greenhouse import best_match, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.icims import CODE_INPUTS_JS, _captcha_visible, reveal_challenge
from platforms.jobvite import _choose_select, _parse_date, _set_box

NAME = "ukg"
UKG_URL = re.compile(r"\.ultipro\.com/|\.ukg\.(com|net)/", re.I)
CONFIRM = re.compile(r"thank you for (applying|your application|your interest|submitting)|thanks for applying"
                     r"|(application|resume) (has been |was )?(successfully )?(submitted|received|sent|complete)"
                     # not "the position for which you have applied" (a TowneBank question)
                     r"|(?<!which )you have (successfully )?applied|successfully (applied|submitted)", re.I)
CODE_TEXT = re.compile(r"(verification|security|one[- ]time) (code|passcode)|enter the code|code (was |has been )?sent"
                       r"|verify your (email|identity)", re.I)
NEXT_LABEL = re.compile(r"^(next|continue|save (and|&) continue|sign ?up|sign ?in|log ?in|create account|accept|"
                        r"start|begin|apply|apply now|get started|verify)$", re.I)
FINAL_LABEL = re.compile(r"^submit( (my |your )?application)?$", re.I)
NOT_PRESSED = re.compile(r"google|linkedin|indeed|facebook|apple|microsoft|cancel|back|previous|save (as )?draft|"
                         r"withdraw|delete|remove|show password|sign out|log out", re.I)

# Shared by the scripts below: every root (document + open shadow roots), visibility.
ROOTS_JS = r"""
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const roots = [];
  const collect = r => { roots.push(r); for (const el of r.querySelectorAll('*')) if (el.shadowRoot) collect(el.shadowRoot); };
  collect(document);
  const all = sel => roots.flatMap(r => [...r.querySelectorAll(sel)]);
"""

EXTRACT_JS = r"""
() => {
""" + ROOTS_JS + r"""
  const esc = v => CSS.escape(v);
  const star = /\*\s*$/;
  const inRoot = (root, sel) => root.querySelector(sel);
  const labelOf = el => {
    const root = el.getRootNode();
    let t = '';
    if (el.id) { const l = inRoot(root, `label[for="${esc(el.id)}"]`); if (l) t = T(l); }
    if (!t) t = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
                  .map(i => T(inRoot(root, '#' + esc(i)))).join(' ').trim();
    if (!t) { const l = el.closest('label'); if (l) t = T(l); }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t && root.host) {
      const h = root.host;
      t = h.getAttribute('label') || h.getAttribute('aria-label') || '';
      if (!t && h.id) { const l = h.getRootNode().querySelector(`label[for="${esc(h.id)}"]`); if (l) t = T(l); }
    }
    if (!t) { const w = el.closest('[class*="field"], [class*="question"], fieldset, li');
              const l = w && w.querySelector('label, legend, [class*="label"]'); if (l) t = T(l); }
    if (!t) t = el.placeholder || '';
    return t.trim();
  };
  const errorOf = el => {
    const root = el.getRootNode();
    const ids = (el.getAttribute('aria-describedby') || '') + ' ' + (el.getAttribute('aria-errormessage') || '');
    let e = ids.split(/\s+/).filter(Boolean).map(i => inRoot(root, '#' + esc(i))).filter(n => n && shown(n) && /error|invalid/i.test(n.id + ' ' + n.className)).map(T).join(' ');
    if (!e) { const w = el.closest('[class*="field"], [class*="input-wrapper"], fieldset, li') || el.parentElement;
              const n = w && [...w.querySelectorAll('[class*="error"], [role=alert]')].find(x => shown(x) && T(x) && !x.querySelector('input, select, textarea'));
              if (n) e = T(n); }
    return e;
  };
  const idCount = {};
  for (const el of all('[id]')) idCount[el.id] = (idCount[el.id] || 0) + 1;
  // Tag-qualified: a <ukg-input name="x"> wrapper carries the same name as the input inside it.
  const nameCount = {};
  for (const el of all('input[name], select[name], textarea[name]')) nameCount[el.tagName + el.name] = (nameCount[el.tagName + el.name] || 0) + 1;
  // Entries from a parsed resume ("Work Experience 2", "Education 1") repeat the same boxes
  // without ids; they are told apart by their panel's name.
  const panelOf = el => { const p = el.closest('[data-automation="panel-list-item"][aria-label]');
                          return p ? p.getAttribute('aria-label') : ''; };
  const selectorOf = el => {
    const tag = el.tagName.toLowerCase();
    if (el.id && idCount[el.id] === 1) return [`${tag}[id="${el.id}"]`, el.id];
    const root = el.getRootNode();
    if (root.host && root.host.id && idCount[root.host.id] === 1) return [`[id="${root.host.id}"] ${tag}`, root.host.id];
    if (el.name && (nameCount[el.tagName + el.name] === 1 || ['radio', 'checkbox'].includes(el.type))) return [`${tag}[name="${el.name}"]`, el.name];
    const da = el.getAttribute('data-automation'), panel = panelOf(el);
    if (da && panel) {
      const s = `[data-automation="panel-list-item"][aria-label="${panel}"] ${tag}[data-automation="${da}"]`;
      if (root.querySelectorAll(s).length === 1) return [s, `${panel}:${da}`];
    }
    // The parse-review screen repeats the contact boxes (AddressLine1, City, ...) with the
    // same ids as the main page's hidden copies: key the one copy a person can see.
    if (el.id && idCount[el.id] > 1) {
      const s = `${tag}[id="${el.id}"]`, vis = all(s).filter(shown);
      if (vis.length === 1 && vis[0] === el) return [`${s} >> visible=true`, el.id];
    }
    // Attached documents' "Document Type" dropdowns: labelled by aria-labelledby, with a
    // hidden read-only copy of each; the visible one is the one a person can use.
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const s = `${tag}[aria-labelledby="${lb}"]`, list = [...root.querySelectorAll(s)];
      if (list.length === 1) return [s, lb];
      const vis = list.filter(shown);
      if (vis.length === 1 && vis[0] === el) return [`${s} >> visible=true`, lb];
    }
    return [null, null];
  };
  const optLabel = b => { const root = b.getRootNode(); const l = b.id && inRoot(root, `label[for="${esc(b.id)}"]`);
                          return T(l || b.closest('label')) || b.value; };
  const isPlaceholder = o => o.value === '' || /^\s*(-+\s*)?(select|choose|please select)\b/i.test(T(o));
  const out = [], groups = new Set();
  for (const el of all('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (/captcha/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    const [selector, key] = selectorOf(el);
    if (!selector) continue;
    const raw = labelOf(el);
    const host = el.getRootNode().host;
    const base = { key, selector, label: raw.replace(star, '').trim(),
                   required: !!(el.required || el.getAttribute('aria-required') === 'true' || star.test(raw) ||
                                (host && (host.hasAttribute('required') || host.getAttribute('aria-required') === 'true'))),
                   help: '', error: errorOf(el), section: panelOf(el) };
    const sameName = el.name ? all(`input[type="${type}"][name="${esc(el.name)}"]`) : [];
    if (type === 'radio' || (type === 'checkbox' && sameName.length > 1)) {
      if (groups.has(el.name)) continue;
      groups.add(el.name);
      // The question text labels the whole group (role=group aria-labelledby=..., or a legend).
      const grp = el.closest('[role=group], [role=radiogroup], fieldset');
      const gid = grp && grp.getAttribute('aria-labelledby');
      const fs = el.closest('fieldset');
      const gl = (gid && T(el.getRootNode().querySelector('#' + esc(gid)))) || (fs && T(fs.querySelector('legend'))) || base.label;
      out.push({ ...base, key: el.name, selector: `[name="${el.name}"]`, kind: type === 'radio' ? 'radio_group' : 'checkbox_group',
                 label: gl.replace(star, '').trim(), required: sameName.some(b => b.required) || star.test(gl) || base.required,
                 options: sameName.map(optLabel), value: sameName.filter(b => b.checked).map(optLabel),
                 visible: sameName.some(b => shown(b) || shown(b.closest('label'))) });
      continue;
    }
    if (type === 'checkbox') {
      out.push({ ...base, kind: 'checkbox', value: el.checked, visible: shown(el) || shown(el.closest('label')) });
      continue;
    }
    if (type === 'file') {
      const w = el.closest('[class*="upload"], [class*="attach"], [class*="file"]') || el.parentElement;
      out.push({ ...base, kind: 'file', accept: el.accept || '', value: el.files && el.files[0] ? el.files[0].name : '',
                 visible: shown(el) || shown(w) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      out.push({ ...base, kind: 'select', multi: el.multiple,
                 options: [...el.options].filter(o => !isPlaceholder(o)).map(o => T(o)),
                 value: [...el.selectedOptions].filter(o => !isPlaceholder(o)).map(o => T(o)).join(', '),
                 visible: shown(el) });
      continue;
    }
    if (type === 'password') {
      out.push({ ...base, kind: 'password', value: el.value ? '(filled)' : '', visible: shown(el) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date'].includes(type) ? type : 'text');
    out.push({ ...base, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  // <ukg-checkbox data-automation=...> (the registration page's consent box): the input
  // inside has no name or id and the component draws the box a person clicks, so the
  // host is the field.
  for (const host of all('ukg-checkbox[data-automation]')) {
    const da = host.getAttribute('data-automation');
    const raw = T(host) || T(host.parentElement) || da;
    out.push({ key: da, selector: `ukg-checkbox[data-automation="${da}"]`, kind: 'checkbox', picker: 'ukg',
               label: raw.replace(star, '').trim(), required: host.hasAttribute('required') || star.test(raw),
               help: '', error: '', section: panelOf(host), value: !!host.checked, visible: shown(host) });
  }
  // UKG date pickers: <ukg-input type=date> holding month / day / year boxes (no id or name).
  for (const host of all('ukg-input[type=date]')) {
    const box = host.closest('[data-automation$="datepicker"]');
    const da = box && box.getAttribute('data-automation');
    if (!da) continue;
    const group = box.closest('.form-group, [class*="field"]');
    const l = group && group.querySelector('label');
    const raw = (l && T(l)) || T(box.querySelector('.sr-only')) || da;
    out.push({ key: da, selector: `[data-automation="${da}"] ukg-input[type=date]`, kind: 'date', picker: 'ukg',
               label: raw.replace(star, '').trim(), required: host.getAttribute('required') === 'true' || star.test(raw),
               help: '', error: '', section: '', value: host.getAttribute('data-date-value') || host.getAttribute('value') || '',
               visible: shown(host) });
  }
  // Buttons that open a section for editing or adding ("Edit Contact Information", "Add Education").
  // Also the "Remove <skill>" / "Delete Work Experience 2" buttons of a parsed resume, so a
  // plan can drop entries the parser got wrong. Nothing is clicked unless a plan asks.
  // The same button can sit in a hidden copy of a section too: list each name once, as
  // visible if any copy is.
  const actions = new Map();
  for (const da of ['primary-action-button', 'remove-button']) {
    for (const b of all(`button[data-automation="${da}"]`)) {
      const name = b.getAttribute('aria-label') || T(b);
      if (!name || (actions.has(name) && actions.get(name).visible)) continue;
      actions.set(name, { key: 'action:' + name, selector: `button[data-automation="${da}"][aria-label="${name}"]`,
                          kind: 'action', label: name, required: false, help: '', error: '', section: '', value: '', visible: shown(b) });
    }
  }
  out.push(...actions.values());
  return out;
}
"""
FORM_SHOWN_JS = r"""() => {
""" + ROOTS_JS + r"""
  return all('input, select, textarea').some(el => !['hidden', 'submit', 'button'].includes((el.type || '').toLowerCase()) && shown(el));
}"""
SIGNATURE_JS = r"""() => {
""" + ROOTS_JS + r"""
  const ids = all('input, select, textarea').filter(shown).map(e => e.id || e.name).filter(Boolean);
  const heads = all('h1, h2, h3').filter(shown).map(T);
  return location.pathname + ' # ' + ids.join('|') + ' # ' + heads.join('|');
}"""
ERRORS_JS = r"""() => {
""" + ROOTS_JS + r"""
  return all('[class*="error"], [role=alert], [id^="error-element"]')
    .filter(e => shown(e) && !e.querySelector('input, select, textarea') && !/^(error|alert)$/i.test(T(e))).map(T).filter(Boolean);
}"""
BUTTONS_JS = r"""() => {
""" + ROOTS_JS + r"""
  const out = [];
  all('button, ukg-button, input[type=submit], input[type=button], [role=button]').forEach((b, i) => {
    if (!shown(b)) return;
    if (b.tagName === 'BUTTON' && b.getRootNode().host && b.getRootNode().host.tagName === 'UKG-BUTTON') return;  // counted via its host
    const text = (b.getAttribute('aria-label') || T(b) || b.value || '').trim();
    // Page-header buttons ("Sign In", "Find Opportunities", language) are never a step's button.
    const header = !!b.closest('header, nav, ukg-nav-header, ukg-toolbar, [role=banner]') ||
                   /^(SignInButton|OpportunitiesMenuButton|language-picker-link)$/.test(b.id || '');
    out.push({ i, text, header, submit: (b.getAttribute('type') || '').toLowerCase() === 'submit',
               disabled: b.disabled || b.getAttribute('aria-disabled') === 'true' || b.hasAttribute('disabled') });
  });
  return out;
}"""
BUTTON_BY_INDEX_JS = r"""(i) => {
""" + ROOTS_JS + r"""
  return all('button, ukg-button, input[type=submit], input[type=button], [role=button]')[i] || null;
}"""
STEP_JS = r"""() => {
""" + ROOTS_JS + r"""
  return { title: document.title, url: location.href.slice(0, 120), headings: all('h1, h2, h3, legend').filter(shown).map(T).filter(Boolean).slice(0, 12) };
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


def _tenant(url: str) -> str | None:
    m = re.search(r"recruiting\d*\.ultipro\.com/([A-Za-z0-9]+)/", url or "")
    return m.group(1).lower() if m else None


def _opportunity(url: str) -> str | None:
    m = re.search(r"opportunityId=([0-9a-f-]{36})", url or "", re.I)
    return m.group(1).lower() if m else None


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab: the company's UKG pages, or UKG's sign-in pages (which carry the
    company's tenant name inside their encoded state). A page for another posting on the
    same tenant (a different opportunityId) belongs to that posting's run."""
    job_url = meta.get("application_url") or meta.get("url") or ""
    t = _tenant(job_url)
    if not url or not t:
        return False
    if _tenant(url) == t:
        mine, theirs = _opportunity(job_url), _opportunity(url)
        return not (mine and theirs and mine != theirs)
    return bool(re.search(r"signin[\w-]*\.ultipro\.com/", url, re.I))


def open_form(page):
    frame = find_form(page, timeout_s=5)
    if frame is None:
        btn = page.locator("[data-automation='apply-now-button']").filter(visible=True)
        if not btn.count():
            btn = page.get_by_text(re.compile(r"^\s*apply now\s*$", re.I)).filter(visible=True)
        if btn.count():
            btn.first.click()
            pause(1.0, 2.0)
            frame = find_form(page, timeout_s=25)
    return frame


# ---------------------------------------------------------------- reading and filling

def read_values(frame) -> list[dict]:
    return frame.evaluate(EXTRACT_JS)


def extract(frame) -> list[dict]:
    return read_values(frame)


def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:  # noqa: BLE001
        return ""


def _upload(frame, field: dict, path: str) -> str:
    """UKG hides the file input behind a visible "Upload ..." label: click it, as a person
    would, and hand the file to the file chooser that opens."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    inp = frame.locator(field["selector"]).first
    if inp.is_visible():
        inp.set_input_files(path)
    else:
        label = frame.locator(f'label[for="{field["key"]}"]').filter(visible=True)
        if not label.count():
            raise FillError("the upload button isn't visible")
        with frame.page.expect_file_chooser(timeout=10000) as chooser:
            label.first.click()
        chooser.value.set_files(path)
    deadline = time.time() + 90
    while time.time() < deadline:
        frame.wait_for_timeout(700)
        if name.lower() in _body_text(frame).lower():
            return f"uploaded {name}"
        errs = _errors(frame)
        if errs:
            raise FillError(f"upload of {name} shows an error: {errs[:3]}")
    raise FillError(f"uploaded {name}, but the page doesn't show the file name")


def _visible_now(frame, field: dict) -> bool:
    """Checked live: sections open and close (Edit Contact Information), so the fields file
    can be out of date in either direction."""
    kind, sel = field["kind"], field["selector"]
    try:
        if kind in ("radio_group", "checkbox_group"):
            boxes = frame.locator(f'input{sel}')
            return any(boxes.nth(i).is_visible() or boxes.nth(i).locator("xpath=ancestor::label[1]").is_visible()
                       for i in range(boxes.count()))
        if kind == "file":
            return frame.locator(sel).first.is_visible() or frame.locator(f'label[for="{field["key"]}"]').first.is_visible()
        if kind == "action":
            return frame.locator(sel).filter(visible=True).count() > 0
        return frame.locator(sel).first.is_visible()
    except Exception:  # noqa: BLE001
        return False


def _set_ukg_checkbox(frame, field: dict, on: bool) -> str:
    """Click a <ukg-checkbox> host (the box a person sees) until its state matches."""
    host = frame.locator(field["selector"]).filter(visible=True).first
    if bool(host.evaluate("e => !!e.checked")) != on:
        host.scroll_into_view_if_needed()
        host.click(timeout=6000)
        frame.wait_for_timeout(300)
    if bool(host.evaluate("e => !!e.checked")) != on:
        raise FillError(f"checkbox didn't change to {on} after clicking it")
    return "checked" if on else "unchecked"


def _set_ukg_date(frame, field: dict, value: str) -> str:
    d = _parse_date(value)
    host = frame.locator(field["selector"]).first
    # Year first: typing May into a picker still on 2026 makes a past date, which the
    # picker can refuse, leaving the old year (Starkey).
    for part, text in (("year", f"{d.year}"), ("month", f"{d.month:02d}"), ("day", f"{d.day:02d}")):
        box = host.locator(f'[data-automation="ukg-date-input-text-{part}"]').first
        box.click()
        box.press("Control+A")
        box.press_sequentially(text, delay=60)
        pause(0.1, 0.25)
    host.locator('[data-automation="ukg-date-input-text-year"]').first.press("Tab")
    frame.wait_for_timeout(400)
    got = host.get_attribute("data-date-value") or host.get_attribute("value") or ""
    if got != d.isoformat():
        raise FillError(f"date shows {got!r} after typing {d:%m/%d/%Y}")
    return f"{d:%m/%d/%Y}"


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if not _visible_now(frame, field):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    if kind == "action":
        if not answer.get("click"):
            raise FillError("an action needs {\"click\": true} in the plan")
        frame.locator(field["selector"]).filter(visible=True).first.click()
        frame.wait_for_timeout(1500)
        return f"clicked {field['label']!r}"
    if kind == "date" and field.get("picker") == "ukg":
        return _set_ukg_date(frame, field, str(answer.get("value", "")))
    if kind == "checkbox" and field.get("picker") == "ukg":
        return _set_ukg_checkbox(frame, field, bool(answer.get("check", True)))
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
    loc.click()
    loc.fill(value)
    loc.blur()
    got = loc.input_value()
    if kind == "password":
        if got != value:
            raise FillError("password field didn't take the value")
        return "(secret entered)"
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


def _primary_button(frame):
    """The step's main button: visible, enabled, labelled like Next/Continue/Sign up or
    Submit. Social sign-ins, Cancel/Back, and anything else are never pressed."""
    buttons = [b for b in frame.evaluate(BUTTONS_JS) if not b["header"]]
    seen = [b["text"] for b in buttons]
    # The form's own submit-type button first, then any other button with a step label.
    ordered = [b for b in buttons if b["submit"]] + [b for b in buttons if not b["submit"]]
    for want in (NEXT_LABEL, FINAL_LABEL):
        for b in ordered:
            text = re.sub(r"^[^\w]+|[^\w]+$", "", b["text"])
            if b["disabled"] or NOT_PRESSED.search(text):
                continue
            if want.match(text):
                return frame.evaluate_handle(BUTTON_BY_INDEX_JS, b["i"]).as_element(), text
    raise FillError(f"couldn't find a Next/Submit button on this step (buttons: {seen[:12]})")


def _press(btn) -> None:
    pause(0.6, 1.4)
    try:
        btn.click(timeout=8000)
    except Exception:  # noqa: BLE001
        btn.focus()
        btn.press("Enter")


def _confirm_texts(page) -> set[str]:
    return {m.group(0).lower() for m in CONFIRM.finditer(_body_text(page.main_frame))}


def _confirmation(page, baseline=frozenset()) -> dict | None:
    for m in CONFIRM.finditer(_body_text(page.main_frame)):
        if m.group(0).lower() not in baseline:
            return {"status": "confirmed", "detail": m.group(0)}
    return None


SAVE_PROMPT = re.compile(r"save these changes to your presence", re.I)


def _answer_save_prompt(page) -> bool:
    """Submit can stop on "You've made changes to your documents. Would you like to save
    these changes to your presence? Yes / No". "Yes" keeps the documents as filled (the
    candidate profile then holds them too); the submit goes on after it."""
    modal = page.locator(".modal.in, .modal.show").filter(has_text=SAVE_PROMPT).filter(visible=True)
    if not modal.count():
        return False
    yes = modal.first.locator("button, a.btn").filter(has_text=re.compile(r"^\s*yes\s*$", re.I)).filter(visible=True)
    if not yes.count():
        return False
    pause(0.4, 0.9)
    yes.first.click()
    return True


def wait_step(page, before: str, baseline=frozenset(), timeout_s: float = 45) -> dict:
    """After pressing a step's button: moved | errors | captcha | needs_code | confirmed | unknown."""
    deadline, errors_seen_at = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        if _answer_save_prompt(page):
            deadline = max(deadline, time.time() + 45)
            continue
        if _captcha_visible(page):
            reveal_challenge(page)
            return {"status": "captcha", "detail": "a CAPTCHA challenge is showing; the user has to solve it"}
        done = _confirmation(page, baseline)
        if done:
            return done
        frame = page.main_frame
        try:
            ready = frame.evaluate("() => document.readyState === 'complete'")
        except Exception:  # noqa: BLE001  (navigating)
            continue
        if not ready:
            continue
        if CODE_TEXT.search(_body_text(frame)) and frame.evaluate(CODE_INPUTS_JS):
            return {"status": "needs_code", "detail": "the page asks for a code sent by email"}
        errs = _errors(frame)
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": errs}
            continue
        errors_seen_at = None
        sig = _signature(frame)
        if sig and sig != before and _form_shown(frame):
            time.sleep(1.5)  # let the new step finish rendering
            return {"status": "moved", "detail": _step_info(frame), "url": page.url}
        if sig and sig != before and CODE_TEXT.search(_body_text(frame)):
            return {"status": "needs_code", "detail": "the page asks to verify the email (link or code)"}
    return {"status": "unknown", "detail": {"note": "no new step, confirmation, or error appeared; check the screenshot",
                                            **_step_info(page.main_frame)}}


def next_step(page, frame) -> dict:
    btn, label = _primary_button(frame)
    if FINAL_LABEL.match(label):
        raise FillError(f"this step's button ({label!r}) sends the application: use `fill.py submit`")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(btn)
    return wait_step(page, before, baseline)


def submit(page, frame) -> dict:
    btn, label = _primary_button(frame)
    if not FINAL_LABEL.match(label):
        raise FillError(f"this isn't the last step (its button is {label!r}); use `fill.py next` first")
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(btn)
    result = wait_step(page, before, baseline, timeout_s=60)
    if result["status"] == "moved":
        return {"status": "unknown", "detail": f"a new step opened instead of a confirmation: {result['detail']}"}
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
    sels = frame.evaluate(CODE_INPUTS_JS)
    if not sels or not all(sels):
        raise FillError("couldn't find the code box")
    if len(sels) == 1:
        frame.locator(sels[0]).fill(code)
    else:
        if len(code) != len(sels):
            raise FillError(f"code has {len(code)} characters but the page has {len(sels)} boxes")
        for sel, ch in zip(sels, code):
            frame.locator(sel).fill(ch)
            pause(0.08, 0.2)
    btn, _text = _primary_button(frame)
    before, baseline = _signature(frame), _confirm_texts(page)
    _press(btn)
    return wait_step(page, before, baseline)
