"""Oracle Recruiting Cloud "Candidate Experience" application forms
(<pod>.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<SITE>/job/<id>).

"APPLY NOW" opens the apply flow at .../job/<id>/apply/email: the candidate gives an email
(no password), Oracle emails a one-time code, and then the application form follows, one
section page at a time. Each page is one "page" for fill.py.

The email page carries a box labelled "honeypot": a trap for bots. It is never filled.

Field kinds: text, textarea, tel, email, date, select (native), combobox (type, then pick
from the suggestion list), pills (a row of option buttons, one pressed), file, checkbox,
checkbox_group, radio_group, and action (a section button such as "Add Education",
pressed only when a plan says {"click": true}).
"""

from __future__ import annotations

import re
import time

from platforms import FillError
from platforms.greenhouse import best_match, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.icims import _captcha_visible, reveal_challenge
from platforms.jobvite import _choose_select, _parse_date, _set_box
from platforms.ukg import ROOTS_JS

NAME = "oracle"
ORACLE_URL = re.compile(r"\.oraclecloud\.com/hcmUI/CandidateExperience/", re.I)
CONFIRM = re.compile(r"thank you for (applying|your (job )?application|your interest|submitting)|thanks for applying"
                     r"|you're all set|application received"
                     r"|(application|resume) (has been |was )?(successfully )?(submitted|received|sent|complete)\b"
                     r"|you have (successfully )?applied|successfully (applied|submitted)", re.I)
CODE_TEXT = re.compile(r"(verification|security|one[- ]time|confirmation) (code|passcode|pin)|enter the code"
                       r"|code (was |has been )?sent|we sent|verify your (email|identity)|confirm your identity", re.I)
NEXT_LABEL = re.compile(r"^(next|continue|verify|confirm|save (and|&) continue)$", re.I)
FINAL_LABEL = re.compile(r"^submit( (my |your )?application)?$", re.I)
NOT_PRESSED = re.compile(r"google|linkedin|indeed|facebook|apple|cancel|back|previous|close|withdraw|delete|"
                         r"remove|sign out|log out|copy link|zoom", re.I)
HONEYPOT = re.compile(r"honey-?pot", re.I)

# The emailed code goes in one box per digit (ids pin-code-1..6, no maxlength), or one box.
CODE_INPUTS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const ins = [...document.querySelectorAll('input')].filter(vis);
  const boxes = ins.filter(i => i.maxLength === 1 || /^pin-code-\d+$/.test(i.id) || /pin-code-input__input/.test(i.className));
  if (boxes.length >= 4) return boxes.map(i => i.id ? `[id="${i.id}"]` : null);
  const one = ins.find(i => /code|otp|passcode|verif/i.test(`${i.id} ${i.name} ${i.getAttribute('aria-label') || ''} ${i.placeholder}`));
  return one ? [one.id ? `[id="${one.id}"]` : `[name="${one.name}"]`] : [];
}"""

EXTRACT_JS = r"""
() => {
""" + ROOTS_JS + r"""
  const esc = v => CSS.escape(v);
  const star = /\*\s*$/;
  const labelOf = el => {
    const root = el.getRootNode();
    let t = '';
    if (el.id) { const l = root.querySelector(`label[for="${esc(el.id)}"]`); if (l) t = T(l); }
    if (!t) t = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
                  .map(i => T(root.querySelector('#' + esc(i)))).join(' ').trim();
    if (!t) { const l = el.closest('label'); if (l) t = T(l); }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { const w = el.closest('.input-row, [class*="field"], [class*="question"], fieldset, li');
              const l = w && w.querySelector('label, legend, [class*="label"]'); if (l) t = T(l); }
    if (!t) t = el.placeholder || '';
    return t.trim();
  };
  const helpOf = el => {
    const w = el.closest('.input-row');
    const h = w && w.querySelector('.input-row__hint, [class*="description"], [class*="hint"]');
    return h ? T(h).slice(0, 300) : '';
  };
  const errorOf = el => {
    const w = el.closest('.input-row, [class*="field"], fieldset, li') || el.parentElement;
    const n = w && [...w.querySelectorAll('[class*="error"], [role=alert], .input-row__validation')]
                      .find(x => shown(x) && T(x) && !x.querySelector('input, select, textarea'));
    return n ? T(n) : '';
  };
  const requiredOf = (el, raw) => !!(el.required || el.getAttribute('aria-required') === 'true' || star.test(raw) ||
    (el.id && el.getRootNode().querySelector(`label[for="${esc(el.id)}"][class*="required"]`)));
  const idCount = {};
  for (const el of all('[id]')) idCount[el.id] = (idCount[el.id] || 0) + 1;
  const selectorOf = el => {
    const tag = el.tagName.toLowerCase();
    if (el.id && idCount[el.id] === 1) return [`${tag}[id="${el.id}"]`, el.id];
    if (el.name && all(`${tag}[name="${esc(el.name)}"]`).length === 1) return [`${tag}[name="${el.name}"]`, el.name];
    // The phone number box has neither: only an aria-label.
    const al = el.getAttribute('aria-label');
    if (al && all(`${tag}[aria-label="${esc(al)}"]`).length === 1) return [`${tag}[aria-label="${al}"]`, al];
    return [null, null];
  };
  const optLabel = b => { const root = b.getRootNode(); const l = b.id && root.querySelector(`label[for="${esc(b.id)}"]`);
                          return T(l || b.closest('label')) || b.value; };
  const isPlaceholder = o => o.value === '' || /^\s*(-+\s*)?(select|choose|please select)\b/i.test(T(o));
  const out = [], groups = new Set();
  for (const el of all('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (/captcha|honey-?pot/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    const raw = labelOf(el);
    if (/honey-?pot/i.test(raw)) continue;
    const base = { label: raw.replace(star, '').trim(), required: requiredOf(el, raw), help: helpOf(el),
                   error: errorOf(el), section: '' };
    if (type === 'radio' || type === 'checkbox') {
      const sameName = el.name ? all(`input[type="${type}"][name="${esc(el.name)}"]`) : [el];
      if (type === 'radio' || sameName.length > 1) {
        if (!el.name || groups.has(el.name)) continue;
        groups.add(el.name);
        const grp = el.closest('[role=group], [role=radiogroup], fieldset');
        const gid = grp && grp.getAttribute('aria-labelledby');
        const gl = (gid && T(el.getRootNode().querySelector('#' + esc(gid)))) ||
                   (grp && T(grp.querySelector('legend'))) || base.label;
        out.push({ ...base, key: el.name, selector: `[name="${el.name}"]`, kind: type === 'radio' ? 'radio_group' : 'checkbox_group',
                   label: gl.replace(star, '').trim(), required: base.required || sameName.some(b => b.required),
                   options: sameName.map(optLabel), value: sameName.filter(b => b.checked).map(optLabel),
                   visible: sameName.some(b => shown(b) || shown(b.closest('label')) || (b.id && shown(el.getRootNode().querySelector(`label[for="${esc(b.id)}"]`)))) });
        continue;
      }
    }
    const [selector, key] = selectorOf(el);
    if (!selector) continue;
    if (type === 'checkbox') {
      const l = el.id && el.getRootNode().querySelector(`label[for="${esc(el.id)}"]`);
      out.push({ ...base, key, selector, kind: 'checkbox', value: el.checked, visible: shown(el) || shown(l) || shown(el.closest('label')) });
      continue;
    }
    if (type === 'file') {
      const w = el.closest('[class*="upload"], [class*="attach"], [class*="file"]') || el.parentElement;
      out.push({ ...base, key, selector, kind: 'file', accept: el.accept || '', value: el.files && el.files[0] ? el.files[0].name : '',
                 visible: shown(el) || shown(w) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      out.push({ ...base, key, selector, kind: 'select', multi: el.multiple,
                 options: [...el.options].filter(o => !isPlaceholder(o)).map(o => T(o)),
                 value: [...el.selectedOptions].filter(o => !isPlaceholder(o)).map(o => T(o)).join(', '),
                 visible: shown(el) });
      continue;
    }
    if (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete')) {
      out.push({ ...base, key, selector, kind: 'combobox', value: el.value || '', visible: shown(el) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date', 'email'].includes(type) ? type : 'text');
    out.push({ ...base, key, selector, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  // Pills: a row of <button role=radio> (Yes / No, Title) in a control container whose
  // data-qa is the question's id; the question's label sits in the same .input-row.
  for (const ul of all('ul.cx-select-pills-container')) {
    const box = ul.closest('.input-row__control-container[data-qa]');
    if (!box) continue;
    const qa = box.getAttribute('data-qa');
    const row = box.closest('.input-row');
    const l = row && row.querySelector('label');
    const raw = l ? T(l) : qa;
    const btns = [...ul.querySelectorAll('button[role=radio]')];
    out.push({ key: qa, selector: `.input-row__control-container[data-qa="${qa}"] button[role=radio]`, kind: 'pills',
               label: raw.replace(star, '').trim(), required: !!(l && /required/.test(l.className)) || star.test(raw),
               help: '', error: errorOf(ul), section: '', options: btns.map(T),
               value: btns.filter(b => b.getAttribute('aria-checked') === 'true').map(T).join(', '),
               visible: btns.some(shown) });
  }
  // Buttons that add an entry or a link ("Add Another Link", "Add Education"), and the
  // attachment buttons that drop a file kept from an earlier application ("REMOVE RESUME").
  const seenActions = new Set();
  for (const b of all('button')) {
    const name = T(b) || b.getAttribute('aria-label') || '';
    if (!/^(add\b|remove (resume|cover letter)$)/i.test(name) || seenActions.has(name) || !shown(b)) continue;
    seenActions.add(name);
    out.push({ key: 'action:' + name, selector: `button:has-text("${name}")`, kind: 'action', label: name,
               required: false, help: '', error: '', section: '', value: '', visible: true });
  }
  return out;
}
"""
FORM_SHOWN_JS = r"""() => {
""" + ROOTS_JS + r"""
  // A step can hold only pills (Ascension's questions), which are buttons, not inputs.
  return all('input, select, textarea').some(el => !['hidden', 'submit', 'button'].includes((el.type || '').toLowerCase())
                                                  && !/honey-?pot/i.test(el.id + ' ' + el.name) && shown(el))
         || all('button[role=radio]').some(shown)
         // or only "ADD EDUCATION" / "ADD EXPERIENCE" buttons until an entry is opened
         || all('button').some(b => shown(b) && /^\s*add\s+\w/i.test(b.textContent || ''));
}"""
SIGNATURE_JS = r"""() => {
""" + ROOTS_JS + r"""
  const ids = all('input, select, textarea').filter(shown).map(e => e.id || e.name).filter(Boolean);
  // Submit progress ("You're all set, <name>!") shows as a heading above the still-visible
  // form before the redirect to my-profile; it is not a new step.
  const heads = all('h1, h2, h3').filter(shown).map(T)
    .filter(h => !/^you[’']re all set\b|^(creating|saving) (candidate|job application) info/i.test(h));
  return location.pathname + ' # ' + ids.join('|') + ' # ' + heads.join('|');
}"""
ERRORS_JS = r"""() => {
""" + ROOTS_JS + r"""
  // (Oracle's notification area says "Saved" after uploads, "Your resume was changed." after
  // a file replaces one kept from an earlier application, and "Saving job application
  // info" while submitting: progress, not errors, so it is left out.)
  return all('[class*="error"], [role=alert], .input-row__validation')
    .filter(e => shown(e) && !e.querySelector('input, select, textarea') && !/^(error|alert)$/i.test(T(e)) &&
                 !/^(saved|uploaded|success\w*|your (resume|cover letter) was changed)\.?$/i.test(T(e)) &&
                 // submit progress: "Creating/Saving candidate info", "Saving job application info",
                 // "You're all set, <name>!"
                 !/^(((creating|saving) candidate info|saving job application info)\s*)+$|^you're all set\b/i.test(T(e)))
    .map(T).filter(Boolean);
}"""
BUTTONS_JS = r"""() => {
""" + ROOTS_JS + r"""
  const out = [];
  all('button, input[type=submit], input[type=button], [role=button]').forEach((b, i) => {
    if (!shown(b)) return;
    const text = (T(b) || b.getAttribute('aria-label') || b.value || '').trim();
    const header = !!b.closest('header, nav, [role=banner], .app-header');
    out.push({ i, text, header, submit: (b.getAttribute('type') || '').toLowerCase() === 'submit',
               disabled: b.disabled || b.getAttribute('aria-disabled') === 'true' || b.hasAttribute('disabled') });
  });
  return out;
}"""
BUTTON_BY_INDEX_JS = r"""(i) => {
""" + ROOTS_JS + r"""
  return all('button, input[type=submit], input[type=button], [role=button]')[i] || null;
}"""
STEP_JS = r"""() => {
""" + ROOTS_JS + r"""
  return { title: document.title, url: location.href.slice(0, 140),
           headings: all('h1, h2, h3, legend').filter(shown).map(T).filter(Boolean).slice(0, 14) };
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
    m = re.search(r"//([^/]+)/hcmUI/CandidateExperience/[^/]+/sites/([^/?#]+)", url or "", re.I)
    return (m.group(1).lower(), m.group(2).lower()) if m else None


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab: the same Candidate Experience site (pod + site), whatever page it
    shows (the apply flow, or the candidate profile that opens after Submit)."""
    want = _job(meta.get("application_url") or meta.get("url") or "")
    return bool(want and url and _job(url) == want)


def open_form(page):
    frame = find_form(page, timeout_s=5)
    if frame is None:
        btn = page.get_by_role("button", name=re.compile(r"^\s*apply now\s*$", re.I)).filter(visible=True)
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


def _visible_now(frame, field: dict) -> bool:
    kind, sel = field["kind"], field["selector"]
    try:
        if kind in ("radio_group", "checkbox_group"):
            boxes = frame.locator(f'input{sel}')
            for i in range(boxes.count()):
                b = boxes.nth(i)
                bid = b.get_attribute("id")
                if b.is_visible() or b.locator("xpath=ancestor::label[1]").is_visible() or \
                        (bid and frame.locator(f'label[for="{bid}"]').first.is_visible()):
                    return True
            return False
        if kind == "file":
            return True  # Oracle hides file inputs behind an upload button; checked in _upload
        if kind == "action":
            return frame.locator(sel).filter(visible=True).count() > 0
        if kind == "checkbox":
            fid = field["key"]
            return frame.locator(sel).first.is_visible() or frame.locator(f'label[for="{fid}"]').first.is_visible()
        return frame.locator(sel).first.is_visible()
    except Exception:  # noqa: BLE001
        return False


def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    inp = frame.locator(field["selector"]).first
    inp.set_input_files(path)
    deadline = time.time() + 90
    while time.time() < deadline:
        frame.wait_for_timeout(700)
        if name.lower() in _body_text(frame).lower():
            return f"uploaded {name}"
        errs = _errors(frame)
        if errs:
            raise FillError(f"upload of {name} shows an error: {errs[:3]}")
    raise FillError(f"uploaded {name}, but the page doesn't show the file name")


def _fill_text(loc, kind: str, value: str) -> str:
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


def _choose_pill(frame, field: dict, want: str) -> str:
    btns = frame.locator(field["selector"])
    texts = [re.sub(r"\s+", " ", btns.nth(i).inner_text()).strip() for i in range(btns.count())]
    idx = best_match(texts, want)
    if idx is None:
        raise FillError(f"no option matches {want!r}; options: {texts}")
    btn = btns.nth(idx)
    if btn.get_attribute("aria-checked") != "true":
        btn.scroll_into_view_if_needed()
        btn.click()
        frame.wait_for_timeout(400)
    if btn.get_attribute("aria-checked") != "true":
        raise FillError(f"{texts[idx]!r} didn't stay selected")
    return texts[idx]


COMBO_OPTIONS_JS = r"""(id) => {
  const lb = document.getElementById(id);
  if (!lb) return [];
  return [...lb.querySelectorAll('[role=gridcell], [role=option]')].map(c => (c.innerText || '').replace(/\s+/g, ' ').trim());
}"""


def _combo_options(frame, list_id: str, want: str = "", wait_s: float = 8) -> list[str]:
    """The list opens with every option before the typed search comes back (ZIP codes are
    looked up on the server), so wait until it offers a match for `want`, or settles."""
    deadline, last, stable_since = time.time() + wait_s, None, time.time()
    frame.wait_for_timeout(600)
    while True:
        opts = [o for o in frame.evaluate(COMBO_OPTIONS_JS, list_id) if o]
        if opts != last:
            last, stable_since = opts, time.time()
        if opts and want and best_match(opts, want) is not None:
            return opts
        if time.time() >= deadline or (opts and not want and time.time() - stable_since > 1.0):
            return opts
        frame.wait_for_timeout(300)


def _choose_combo(frame, field: dict, answer: dict) -> str:
    """Oracle's type-ahead dropdowns: type the value (or `type`, a search text), then click
    the best-matching suggestion. With {"pick": false} the typed text is kept as it is
    (address line 1 offers street suggestions but takes any text)."""
    want = str(answer.get("value", ""))
    if not want:
        raise FillError("dropdown needs 'value'")
    inp = frame.locator(field["selector"]).first
    list_id = inp.get_attribute("aria-controls") or f'{field["key"]}-listbox'
    inp.scroll_into_view_if_needed()
    inp.click()
    inp.press("Control+A")
    inp.press("Backspace")
    inp.press_sequentially(str(answer.get("type", want)), delay=70)
    if answer.get("pick") is False:
        frame.wait_for_timeout(800)
        inp.press("Escape")
        inp.blur()
        got = inp.input_value()
        if got.strip() != want.strip():
            raise FillError(f"field shows {got!r} after typing")
        return want
    opts = _combo_options(frame, list_id, want)
    if not opts:  # nothing matched the typed text: show the whole list instead
        inp.press("Control+A")
        inp.press("Backspace")
        tog = frame.locator(f'[id="{field["key"]}-toggle-button"]')
        if tog.count():
            tog.first.click()
        opts = _combo_options(frame, list_id, want, wait_s=4)
    idx = best_match(opts, want)
    if idx is None:
        inp.press("Escape")
        raise FillError(f"no option matches {want!r}; options: {opts[:20]}")
    cell = frame.locator(f'[id="{list_id}"] [role=gridcell], [id="{list_id}"] [role=option]').nth(idx)
    cell.click()
    frame.wait_for_timeout(700)
    got = inp.input_value().strip()
    if not got or (best_match([got], opts[idx]) is None and best_match([opts[idx]], got) is None):
        raise FillError(f"dropdown shows {got!r} after choosing {opts[idx]!r}")
    return opts[idx]


def _close_link_dialog(frame) -> None:
    """Close a text dialog (e.g. "Terms and Conditions") left open by an earlier click on a
    link inside a checkbox label, with its X button."""
    for d in frame.locator("[role=dialog]").all():
        close = d.locator("button.app-dialog__close")
        if d.is_visible() and close.count() and close.first.is_visible():
            close.first.click(timeout=4000)
            frame.wait_for_timeout(400)


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if HONEYPOT.search(f"{field.get('key', '')} {field.get('label', '')}"):
        raise FillError("this is a bot trap (honeypot); helper never fills it")
    if not _visible_now(frame, field):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    if kind == "action":
        if not answer.get("click"):
            raise FillError("an action needs {\"click\": true} in the plan")
        frame.locator(field["selector"]).filter(visible=True).first.click()
        frame.wait_for_timeout(1500)
        return f"clicked {field['label']!r}"
    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])

    if kind == "pills":
        return _choose_pill(frame, field, str(answer.get("value", "")))
    if kind == "combobox":
        return _choose_combo(frame, field, answer)

    loc = frame.locator(field["selector"]).first
    if kind == "checkbox":
        on = bool(answer.get("check", True))
        _close_link_dialog(frame)
        # The terms box's label holds a "terms and conditions" link: a click on the label's
        # middle opens that dialog instead of ticking. Click the drawn box itself.
        drawn = loc.locator("xpath=ancestor::label[1]").locator(".apply-flow-input-checkbox__button")
        if loc.is_checked() != on and drawn.count() and drawn.first.is_visible():
            drawn.first.scroll_into_view_if_needed()
            drawn.first.click(timeout=6000)
            frame.wait_for_timeout(300)
        _set_box(frame, loc, on)
        return "checked" if on else "unchecked"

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
    return _fill_text(loc, kind, value)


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
    """The step's main button: visible, enabled, labelled Next/Verify or Submit. Cancel,
    Back, and anything else are never pressed."""
    buttons = [b for b in frame.evaluate(BUTTONS_JS) if not b["header"]]
    seen = [b["text"] for b in buttons]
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
    # A step can open with "Thank you for your interest ..." above its questions (Ascension),
    # so text on a page that still shows an application step is not a confirmation.
    if "/apply/" in page.url and _form_shown(page.main_frame):
        return None
    for m in CONFIRM.finditer(_body_text(page.main_frame)):
        if m.group(0).lower() not in baseline:
            return {"status": "confirmed", "detail": m.group(0)}
    return None


def _code_boxes(frame) -> list:
    try:
        return frame.evaluate(CODE_INPUTS_JS)
    except Exception:  # noqa: BLE001
        return []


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
            ready = frame.evaluate("() => document.readyState === 'complete'")
        except Exception:  # noqa: BLE001  (navigating)
            continue
        if not ready:
            continue
        sig = _signature(frame)
        if sig and sig != before and CODE_TEXT.search(_body_text(frame)) and _code_boxes(frame):
            return {"status": "needs_code", "detail": "the page asks for a code sent by email"}
        errs = _errors(frame)
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": errs}
            continue
        errors_seen_at = None
        if sig and sig != before and _form_shown(frame):
            time.sleep(1.5)  # let the new step finish rendering
            return {"status": "moved", "detail": _step_info(frame), "url": page.url}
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
    # "You're all set, <name>!" can show above the old form before the redirect to
    # my-profile, which looks like a new step: keep waiting for the confirmation.
    for _ in range(2):
        heads = (result.get("detail") or {}).get("headings", []) if isinstance(result.get("detail"), dict) else []
        if result["status"] != "moved" or not any(re.match(r"you[’']re all set\b", h, re.I) for h in heads):
            break
        result = wait_step(page, _signature(page.main_frame), baseline, timeout_s=60)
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
    sels = _code_boxes(frame)
    if not sels or not all(sels):
        raise FillError("couldn't find the code box")
    if len(sels) == 1:
        frame.locator(sels[0]).fill(code)
    else:
        if len(code) != len(sels):
            raise FillError(f"code has {len(code)} characters but the page has {len(sels)} boxes")
        for sel, ch in zip(sels, code):
            box = frame.locator(sel)
            box.click()
            box.press_sequentially(ch, delay=50)
            pause(0.08, 0.2)
    before, baseline = _signature(frame), _confirm_texts(page)
    try:
        btn, _text = _primary_button(frame)
        _press(btn)
    except FillError:
        pass  # some code pages go on by themselves once every box is filled
    return wait_step(page, before, baseline)
