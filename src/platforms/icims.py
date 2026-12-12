"""iCIMS application forms (careers-<company>.icims.com, often behind a company careers site).

The portal shows its pages inside an iframe named `icims_content_iframe`. A run is several
steps: an email login (new candidates then create a password on the profile step), the
profile (resume upload, contact, address), pre-screening questions, EEO, and a final submit.
Each step is one "page" for fill.py (extract -> plan -> apply -> check -> next).

Field kinds: text, textarea, tel, date, password, select (native), dropdown (iCIMS's own
searchable dropdown: the real <select> is hidden and a visible proxy opens a search list),
file, checkbox, checkbox_group, radio_group.

Notes:
- Uploading a resume submits the step and reloads it with the parsed resume ("existing data
  in the form will be replaced"), so a plan lists the resume first.
- Login and some steps are protected by hCaptcha. A visible challenge is reported as
  `captcha` for the user to solve; helper never works around it.
- Hidden fields are never filled.
"""

from __future__ import annotations

import random
import re
import time

from platforms import FillError
# Generic helpers shared with the Greenhouse handler (kept there so that working handler is unchanged).
from platforms.greenhouse import best_match, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.greenhouse import norm as _norm
from platforms.greenhouse import _check as check_box

NAME = "icims"
ICIMS_URL = re.compile(r"\.icims\.com/", re.I)
CONFIRM = re.compile(r"thank you for (applying|your application|submitting)|thanks for applying"
                     r"|(application|resume) (has been |was )?(successfully )?(submitted|received|completed?)"
                     r"|you have (successfully )?applied|successfully (applied|submitted)", re.I)
CODE_TEXT = re.compile(r"(verification|security|one[- ]time) (code|passcode)|enter the code|code (was |has been )?sent", re.I)
# The application's final button. Step buttons can also say "submit" ("Submit Profile" on
# step 1 of 4), so only a bare "Submit" or "Submit (my) Application" counts as final.
FINAL_BUTTON = re.compile(r"^\s*submit( (my |this |your )?application)?\s*$|submit (my |this |your )?application", re.I)

EXTRACT_JS = r"""
() => {
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const esc = v => CSS.escape(v);
  const byId = id => (id ? document.getElementById(id) : null);
  const tidy = t => (t || '').replace(/\(opens new window\)/ig, '').replace(/\s+/g, ' ').trim();
  const star = /\*\s*$/;
  const wrapperOf = el => el.closest('.iCIMS_TableRow, .iCIMS_InfoData, .form-group, fieldset, li') || el.parentElement;
  const rawLabel = el => {
    let t = '';
    if (el.id) t = T(byId('label_' + el.id)) || T(document.querySelector(`label[for="${esc(el.id)}"]`));
    if (!t) t = (el.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => T(byId(i))).join(' ').trim();
    if (!t) t = el.getAttribute('data-label') || el.getAttribute('aria-label') || el.placeholder || '';
    return tidy(t);
  };
  const textById = ids => ids.split(/\s+/).filter(Boolean).map(i => T(byId(i))).filter(Boolean).join(' ');
  const errorOf = el => {
    let e = textById([el.id ? el.id + '_error' : '', ...(el.getAttribute('aria-describedby') || '').split(/\s+/)
                      .filter(x => /error/i.test(x))].join(' '));
    if (!e) {
      const w = wrapperOf(el);
      const n = w && [...w.querySelectorAll('.iCIMS_Error, .iCIMS_ErrorMessage, .error-message, .field-error')].find(shown);
      if (n) e = T(n);
    }
    return e;
  };
  const helpOf = el => textById((el.getAttribute('aria-describedby') || '').split(/\s+/)
                                 .filter(x => !/error/i.test(x)).join(' ')).slice(0, 600);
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
  const isPlaceholder = o => o.value === '' || /^\s*(—|-{1,2})?\s*(make a selection|please select\b.*)\s*(—|-{1,2})?\s*$/i.test(T(o));
  const optLabel = b => { const l = b.id && document.querySelector(`label[for="${esc(b.id)}"]`);
                          return T(l || b.closest('label')) || b.value; };
  const out = [], groups = new Set();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (/captcha/i.test(`${el.id} ${el.name} ${el.className}`)) continue;
    if (el.classList.contains('dropdown-search') || el.closest('.dropdown-container')) continue;
    if (!el.id && !el.name) continue;
    const label = rawLabel(el);
    const base = { key: el.id || el.name, selector: el.id ? `[id="${el.id}"]` : `[name="${el.name}"]`,
                   label: label.replace(star, '').trim(),
                   required: !!(el.required || el.getAttribute('aria-required') === 'true' ||
                                el.getAttribute('i_required') === 'true' || star.test(label)),
                   help: helpOf(el), error: errorOf(el), section: sectionOf(el) };
    const sameName = el.name ? document.querySelectorAll(`input[type="${type}"][name="${esc(el.name)}"]`) : [];
    if (type === 'radio' || (type === 'checkbox' && sameName.length > 1)) {
      if (groups.has(el.name)) continue;
      groups.add(el.name);
      const boxes = [...sameName], fs = el.closest('fieldset');
      const gl = tidy((fs && T(fs.querySelector('legend'))) || T(byId('label_' + el.name)) || base.section || base.label);
      out.push({ ...base, key: el.name, selector: `[name="${el.name}"]`, kind: type === 'radio' ? 'radio_group' : 'checkbox_group',
                 label: gl.replace(star, '').trim(), required: boxes.some(b => b.required || b.getAttribute('i_required') === 'true') || star.test(gl) || base.required,
                 options: boxes.map(optLabel), value: boxes.filter(b => b.checked).map(optLabel),
                 visible: boxes.some(b => shown(b) || shown(b.closest('label')) ||
                                          shown(b.id && document.querySelector(`label[for="${esc(b.id)}"]`))) });
      continue;
    }
    if (type === 'checkbox') {
      const l = el.id && document.querySelector(`label[for="${esc(el.id)}"]`);
      out.push({ ...base, kind: 'checkbox', label: (tidy(T(l || el.closest('label'))) || base.label).replace(star, '').trim(),
                 value: el.checked, visible: shown(el) || shown(l) || shown(el.closest('label')) });
      continue;
    }
    if (type === 'file') {
      const w = el.closest('.iCIMS_FileUploadButtonBlock') || el.parentElement;
      const row = wrapperOf(w) || w;
      const m = T(row).match(/[^\s/\\]+\.(pdf|docx?|txt|rtf|odt)\b/i);
      out.push({ ...base, kind: 'file', accept: el.getAttribute('validtypes') || el.accept || '', value: m ? m[0] : '',
                 visible: shown(el) || shown(w) });
      continue;
    }
    if (el.tagName === 'SELECT') {
      const proxy = byId(el.id + '_icimsDropdown');
      const opts = [...el.options].filter(o => !isPlaceholder(o)).map(o => T(o));
      const sel = [...el.selectedOptions].filter(o => !isPlaceholder(o)).map(o => T(o)).join(', ');
      out.push({ ...base, kind: proxy ? 'dropdown' : 'select', multi: el.multiple, options: opts, value: sel,
                 async: !!(proxy && !opts.length && el.getAttribute('icimsdropdown-ajax') === '1'),
                 menu_notice: proxy && !opts.length ? T(proxy) : '',
                 visible: proxy ? shown(proxy) : shown(el) });
      continue;
    }
    if (type === 'password') {
      out.push({ ...base, kind: 'password', value: el.value ? '(filled)' : '', visible: shown(el) });
      continue;
    }
    const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['tel', 'date'].includes(type) ? type : 'text');
    out.push({ ...base, kind, value: el.value || '', max_length: el.maxLength > 0 ? el.maxLength : null, visible: shown(el) });
  }
  return out;
}
"""
FORM_SHOWN_JS = r"""() => [...document.querySelectorAll('input, select, textarea')].some(el => {
  if (['hidden', 'submit', 'button'].includes((el.type || '').toLowerCase())) return false;
  if (el.classList.contains('dropdown-search') || /captcha/i.test(el.name + el.id)) return false;
  const t = el.tagName === 'SELECT' && document.getElementById(el.id + '_icimsDropdown') || el;
  const r = t.getBoundingClientRect(), s = getComputedStyle(t);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
})"""
ERRORS_JS = r"""() => [...document.querySelectorAll('.iCIMS_Error, .iCIMS_ErrorMessage, [id$="_error"], [role=alert], .alert-danger, .error-message, .field-error')]
    .filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                   return r.width > 0 && r.height > 0 && s.visibility !== 'hidden'; })
    .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean)"""
STEP_JS = r"""() => {
  const T = el => (el ? (el.innerText || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return { title: document.title,
           headings: [...document.querySelectorAll('h1, h2, h3, legend')].filter(shown).map(T).filter(Boolean).slice(0, 12) };
}"""
CHALLENGE_SHOWN_JS = r"""(el) => {
  for (let p = el; p; p = p.parentElement) {
    const s = getComputedStyle(p);
    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
  }
  const r = el.getBoundingClientRect();
  return r.width > 100 && r.height > 100 && r.bottom > 0 && r.right > 0;
}"""
CODE_INPUTS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const ins = [...document.querySelectorAll('input')].filter(vis);
  const boxes = ins.filter(i => i.maxLength === 1);
  if (boxes.length >= 4) return boxes.map(i => i.id ? `[id="${i.id}"]` : null);
  const one = ins.find(i => /code|otp|passcode|verif/i.test(`${i.id} ${i.name} ${i.getAttribute('aria-label') || ''} ${i.placeholder}`));
  return one ? [one.id ? `[id="${one.id}"]` : `[name="${one.name}"]`] : [];
}"""


# ---------------------------------------------------------------- finding the form

def _content_frames(page) -> list:
    named = [f for f in page.frames if f.name == "icims_content_iframe"
             or (f.url and ICIMS_URL.search(f.url) and "in_iframe=1" in f.url)]
    rest = [f for f in page.frames if f.url and ICIMS_URL.search(f.url) and f not in named]
    return named + rest


def _form_shown(frame) -> bool:
    try:
        return bool(frame.evaluate(FORM_SHOWN_JS))
    except Exception:  # noqa: BLE001  (detached or navigating frame)
        return False


def find_form(page, timeout_s: float = 15):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for f in _content_frames(page):
            if _form_shown(f):
                return f
        time.sleep(0.5)
    return None


def owns_tab(url: str, meta: dict) -> bool:
    """The run's tab, even after the portal changed its URL (login codes, step pages)."""
    req = str(meta.get("job_req_id") or "")
    return bool(url and ICIMS_URL.search(url) and req and re.search(rf"/jobs/{re.escape(req)}(/|\?|$)", url))


def _click_apply(page) -> bool:
    """On an iCIMS job page, click "Apply for this job online"."""
    for f in [*_content_frames(page), page.main_frame]:
        loc = f.locator("a.iCIMS_ApplyOnlineButton, a[href*='/login'], a[href*='mode=apply'], button").filter(
            has_text=re.compile(r"apply( for this job)?( online)?", re.I))
        try:
            n = min(loc.count(), 5)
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


def _follow_icims_link(page) -> bool:
    """A company careers site that links to one iCIMS job: go to that link. Several
    different iCIMS jobs on the page means it's a list page, so nothing is clicked. On the
    iCIMS portal itself the links point back at the same job, so the Apply button is used."""
    if re.search(r"\.icims\.com/", page.url, re.I):
        return False
    hrefs = page.main_frame.evaluate(r"""() => [...document.querySelectorAll('a[href]')]
        .map(a => a.href).filter(h => /\.icims\.com\/jobs\/\d+/i.test(h))""")
    ids = {m.group(1) for h in hrefs if (m := re.search(r"/jobs/(\d+)", h))}
    if len(ids) != 1:
        return False
    target = next((h for h in hrefs if "/login" in h), hrefs[0])
    page.goto(target, wait_until="domcontentloaded", timeout=60000)
    return True


def open_form(page):
    frame = find_form(page, timeout_s=8)
    # Following the careers site's single iCIMS link keeps the run in this tab (an Apply
    # button there may open a new one); on the portal's own job page, click Apply.
    if frame is None and (_follow_icims_link(page) or _click_apply(page)):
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


def _wait_new_document(frame, timeout_s: float) -> bool:
    """True once the frame shows a new, fully loaded document (after a form post)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(0.5)
        try:
            if frame.evaluate("() => !window.__helperMark && document.readyState === 'complete'"):
                return True
        except Exception:  # noqa: BLE001  (mid-navigation)
            continue
    return False


def _mark(frame) -> None:
    frame.evaluate("() => { window.__helperMark = 1; }")


FILE_NAME = re.compile(r"[\w.()-][\w.() -]*\.(?:pdf|docx?|rtf|txt)\b", re.I)


def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    files_before = set(FILE_NAME.findall(_body_text(frame)))
    _mark(frame)
    frame.locator(field["selector"]).first.set_input_files(path)
    # The resume input posts the step and reloads it with the parsed resume.
    reloaded = _wait_new_document(frame, 60)
    note = " (form reloaded with parsed resume)" if reloaded else ""
    deadline = time.time() + 15
    while time.time() < deadline:
        text = _body_text(frame)
        if name.lower() in text.lower():
            return f"uploaded {name}" + note
        # Some portals rename the upload ("Resume<timestamp>.pdf"); a new file
        # name next to a Replace/Delete control after the reload counts as attached.
        renamed = set(FILE_NAME.findall(text)) - files_before
        if reloaded and renamed and re.search(r"replace resume|delete file|replace", text, re.I):
            return f"uploaded {name} (the portal shows it as {sorted(renamed)[0]})" + note
        frame.wait_for_timeout(500)
    raise FillError(f"uploaded {name}, but the form doesn't show the file name")


DROPDOWN_OPTIONS_JS = r"""(key) => {
  const c = document.getElementById(key + '_icimsDropdown_ctnr');
  if (!c) return [];
  return [...c.querySelectorAll('li.dropdown-result.result-selectable')]
    .filter(li => li.getAttribute('dropdown-index') !== '-1')
    .map(li => (li.getAttribute('title') || li.innerText || '').replace(/\s+/g, ' ').trim());
}"""
SELECTED_JS = r"""(key) => { const s = document.getElementById(key);
  return s ? [...s.selectedOptions].map(o => (o.innerText || o.text || '').replace(/\s+/g, ' ').trim()).join(', ') : ''; }"""


def _choose_dropdown(frame, field: dict, want: str) -> str:
    key = field["key"]
    proxy = frame.locator(f'[id="{key}_icimsDropdown"]')
    ctnr = frame.locator(f'[id="{key}_icimsDropdown_ctnr"]')
    proxy.scroll_into_view_if_needed()
    proxy.click()
    pause(0.2, 0.5)
    search = ctnr.locator("input.dropdown-search")
    texts: list[str] = []
    typed = ""
    if search.count() and search.first.is_visible():
        search.first.fill("")
        typed = want[:25]
        search.first.press_sequentially(typed, delay=random.randint(40, 90))
    deadline = time.time() + 10
    idx = None
    while time.time() < deadline:
        frame.wait_for_timeout(300)
        texts = frame.evaluate(DROPDOWN_OPTIONS_JS, key)
        # The search is answered by the server: until then the list still shows the
        # unfiltered (or a partial search's) options, and a loose match there picks a
        # wrong entry ("Applied Mathematics with Computer Science" for "Computer
        # Science"). Match only once every option contains the typed text.
        if typed and not all(_norm(typed) in _norm(t) for t in texts):
            continue
        idx = best_match(texts, want) if texts else None
        # A searched list holds every entry that merely contains the text, so a lone
        # "contains" hit is not proof ("None" -> "Accademia ... di Frosinone"): accept
        # only an exact or starts-with match there.
        if typed and idx is not None and not _norm(texts[idx]).startswith(_norm(want)):
            idx = None
        if idx is not None:
            break
    if idx is None:
        try:
            frame.press(f'[id="{key}_icimsDropdown"]', "Escape")
        except Exception:  # noqa: BLE001
            pass
        raise FillError(f"no option matches {want!r}; options: {texts[:15]}")
    option = ctnr.locator("li.dropdown-result.result-selectable:not([dropdown-index='-1'])").nth(idx)
    option.scroll_into_view_if_needed()
    option.click()
    pause(0.3, 0.6)
    got = frame.evaluate(SELECTED_JS, key)
    if best_match([got], texts[idx]) is None:
        raise FillError(f"dropdown shows {got!r} after choosing {texts[idx]!r}")
    return texts[idx]


def _choose_select(frame, field: dict, want) -> str:
    """`want` is one label, or a list of labels for a multi-select (e.g. Pronouns)."""
    # Read the options live: dependent lists (e.g. "additional source details") fill in only
    # after their parent is answered.
    loc = frame.locator(field["selector"]).first
    opts = [o for o in loc.evaluate("s => [...s.options].filter(o => o.value !== '').map(o => o.text.trim())")]
    wants = want if isinstance(want, list) else [want]
    labels = []
    for w in wants:
        idx = best_match(opts, str(w))
        if idx is None:
            raise FillError(f"no option matches {w!r}; options: {opts[:15]}")
        labels.append(opts[idx])
    if len(labels) > 1 and not loc.evaluate("s => s.multiple"):
        raise FillError(f"several values {labels} for a single-choice list")
    loc.select_option(label=labels if isinstance(want, list) else labels[0])
    pause(0.3, 0.7)  # onchange can load a dependent list
    return ", ".join(labels)


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if not field.get("visible", True):
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    loc = frame.locator(field["selector"]).first

    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])

    if kind == "checkbox":
        check_box(frame, loc, bool(answer.get("check", True)))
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
            check_box(frame, box, i in picked)
            pause(0.1, 0.3)
        return ", ".join(pairs[i][1] for i in picked)

    if kind == "dropdown":
        want = answer.get("value", "")
        if not want:
            raise FillError("dropdown needs 'value'")
        return _choose_dropdown(frame, field, want)

    if kind == "select":
        want = answer.get("values") or answer.get("value", "")
        if not want:
            raise FillError("dropdown needs 'value' (or 'values' for a multi-select)")
        return _choose_select(frame, field, want)

    value = str(answer.get("value", ""))
    loc.scroll_into_view_if_needed()
    loc.focus()
    loc.fill(value)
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

def _captcha_visible(page) -> bool:
    for f in page.frames:
        if f.url and re.search(r"hcaptcha.*frame=challenge|recaptcha/.*bframe|challenges\.cloudflare", f.url):
            try:
                if f.frame_element().evaluate(CHALLENGE_SHOWN_JS):
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def reveal_challenge(page) -> None:
    """Put a showing CAPTCHA where the user will see it: bring the tab to the front and
    scroll the puzzle to the middle of the window. (Nothing is clicked or solved.)"""
    try:
        page.bring_to_front()
    except Exception:  # noqa: BLE001
        pass
    for f in page.frames:
        if f.url and re.search(r"hcaptcha.*frame=challenge|recaptcha/.*bframe|challenges\.cloudflare", f.url):
            try:
                el = f.frame_element()
                if not el.evaluate(CHALLENGE_SHOWN_JS):
                    continue
                owner = el.owner_frame()
                if owner is not None and owner.parent_frame is not None:
                    # The puzzle sits inside the form's iframe, which the page scrolls as a whole:
                    # scroll the page so the puzzle's top is near the top of the window.
                    top = el.evaluate("e => e.getBoundingClientRect().top")
                    top += owner.frame_element().evaluate("e => e.getBoundingClientRect().top")
                    page.evaluate(f"() => window.scrollBy(0, {top} - 60)")
                else:
                    el.evaluate("e => e.scrollIntoView({block: 'center'})")
                return
            except Exception:  # noqa: BLE001
                continue


# Other submit buttons on a step that must never be pressed as "Next" ("Finish Later" is a
# submit input placed before "Next" in the page).
# Forms also carry other submit-type buttons: "Finish Later" / "Save & Return Later" / "Save as
# Draft", and "Show More / Show Less (Professional Experience)", which add or delete an entry.
NOT_NEXT = re.compile(r"later\b|draft|show (more|less)|add (more|another)|remove|delete|"
                      r"^(save|back|previous|cancel)$|keep me logged in|log ?out|replace resume", re.I)
# A button helper presses must say what it does.
GO_LABEL = re.compile(r"^(next|continue|submit\b.*|update profile|save (and|&) continue|log ?in|sign ?in)$", re.I)
# Most specific first: iCIMS names a step's own button <form>_form_submit_i (cp_, quesp_, ...).
BUTTON_SELECTORS = ('[id$="_form_submit_i"]', "input[type=submit].iCIMS_PrimaryButton",
                    "button[type=submit].iCIMS_PrimaryButton", "input[type=submit]", "button[type=submit]",
                    "button", "input[type=button]")


def _primary_button(frame):
    """The step's Next/Submit button: the first visible button, most specific selector first,
    whose label says next/continue/submit/log in. Anything else is never pressed. A plain
    "Submit" beats "Submit & Print" (that one stops on a print-options page)."""
    seen, print_buttons = [], []
    for sel in BUTTON_SELECTORS:
        loc = frame.locator(sel).filter(visible=True)
        for i in range(loc.count()):
            el = loc.nth(i)
            text = _button_text(el)
            seen.append(text)
            if text and not NOT_NEXT.search(text) and GO_LABEL.match(text):
                if re.search(r"\bprint\b", text, re.I):
                    print_buttons.append(el)
                    continue
                return el
    if print_buttons:
        return print_buttons[0]
    raise FillError(f"couldn't find a Next/Submit button on this step (buttons: {sorted(set(seen))[:10]})")


STEP_POSITION_JS = r"""() => {
  const li = document.querySelector('li.iCIMS_Steps_Current');
  const m = li && (li.textContent || '').match(/Step\s+(\d+)\s+of\s+(\d+)/i);
  if (!m) return null;
  // A step can hold several forms: "Portal Specific Forms (1/2)".
  const t = document.querySelector('.iCIMS_PageStepText');
  const s = t && (t.textContent || '').match(/\((\d+)\s*\/\s*(\d+)\)/);
  return s ? [parseInt(m[1]), parseInt(m[2]), parseInt(s[1]), parseInt(s[2])]
           : [parseInt(m[1]), parseInt(m[2])];
}"""


def _step_position(page):
    """(current step, total steps) from the portal's step list, if it shows one."""
    for f in _content_frames(page):
        try:
            pos = f.evaluate(STEP_POSITION_JS)
        except Exception:  # noqa: BLE001
            continue
        if pos:
            return tuple(pos)
    return None


def _is_final(page, label: str) -> bool:
    """Whether pressing this step's main button sends the application. Step buttons are
    often labelled "Submit" too, so the step list decides: before the last step, never;
    on the last step, always (whatever the label). Without a step list, the label decides."""
    pos = _step_position(page)
    if pos:
        last_form = len(pos) < 4 or pos[2] >= pos[3]
        return pos[0] >= pos[1] and last_form
    return bool(FINAL_BUTTON.search(label))


def _button_text(btn) -> str:
    return (btn.evaluate("b => (b.innerText || b.value || '').trim()") or "").strip()


def _press(btn) -> None:
    pause(0.6, 1.4)
    try:
        btn.click(timeout=8000)
    except Exception:  # noqa: BLE001  (layout never settles; press it from the keyboard)
        btn.focus()
        btn.press("Enter")


def _errors(frame) -> list[str]:
    try:
        return sorted(set(frame.evaluate(ERRORS_JS)))[:12]
    except Exception:  # noqa: BLE001
        return []


def _step_info(frame) -> dict:
    try:
        return frame.evaluate(STEP_JS)
    except Exception:  # noqa: BLE001
        return {}


def _current_frame(page, frame):
    try:
        frame.evaluate("() => 1")
        return frame
    except Exception:  # noqa: BLE001  (the page replaced the iframe)
        return find_form(page, timeout_s=10) or (_content_frames(page) or [page.main_frame])[0]


def _confirm_texts(page) -> set[str]:
    return {m.group(0).lower() for f in [*_content_frames(page), page.main_frame]
            for m in CONFIRM.finditer(_body_text(f))}


def _confirmation(page, baseline=frozenset()) -> dict | None:
    """The confirmation can land in any of the portal's frames (a nested form's frame is
    removed after its Submit, and the job page then shows the message). Wording that was
    already on the page before the click (the baseline) doesn't count."""
    for f in [*_content_frames(page), page.main_frame]:
        for m in CONFIRM.finditer(_body_text(f)):
            if m.group(0).lower() not in baseline:
                return {"status": "confirmed", "detail": m.group(0)}
    return None


def wait_step(page, frame, timeout_s: float = 45, baseline=frozenset()) -> dict:
    """After pressing Next/Submit: moved | errors | captcha | needs_code | confirmed | unknown.
    A blank in-between page is not a step: "moved" needs a new page that shows form fields."""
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
        if "mfa-webauthn-platform-enrollment" in (page.url or ""):
            # iCIMS's optional "Log in faster on this device?" passkey offer after sign-in:
            # decline for now (changes nothing on the account) and keep waiting.
            try:
                page.get_by_role("button", name="Remind me later").click(timeout=5000)
            except Exception:  # noqa: BLE001
                pass
            continue
        frame = _current_frame(page, frame)
        try:
            new_doc = frame.evaluate("() => !window.__helperMark && document.readyState === 'complete'")
        except Exception:  # noqa: BLE001
            continue
        text = _body_text(frame)
        if new_doc:
            if CODE_TEXT.search(text) and frame.evaluate(CODE_INPUTS_JS):
                return {"status": "needs_code", "detail": "the portal asks for a code sent by email"}
            errs = _errors(frame)
            if errs:
                return {"status": "errors", "detail": errs}
            # The next step's fields can sit in a nested form frame.
            shown = frame if _form_shown(frame) else next((f for f in _content_frames(page) if _form_shown(f)), None)
            if shown is not None:
                return {"status": "moved", "detail": _step_info(shown), "url": shown.url}
            continue  # still loading, or a page without fields: keep watching
        errs = _errors(frame)  # client-side validation shows errors without leaving the step
        if errs:
            errors_seen_at = errors_seen_at or time.time()
            if time.time() - errors_seen_at > 3:
                return {"status": "errors", "detail": errs}
    return {"status": "unknown", "detail": "no new step, confirmation, or error appeared; check the screenshot"}


def next_step(page, frame) -> dict:
    """Press this step's Next button (never the final Submit)."""
    btn = _primary_button(frame)
    label = _button_text(btn)
    if _is_final(page, label):
        raise FillError(f"this is the last step and its button ({label!r}) sends the application: "
                        "use `fill.py submit`")
    baseline = _confirm_texts(page)
    _mark(frame)
    _press(btn)
    return wait_step(page, frame, baseline=baseline)


def submit(page, frame) -> dict:
    btn = _primary_button(frame)
    label = _button_text(btn)
    if not _is_final(page, label):
        pos = _step_position(page)
        where = f"step {pos[0]} of {pos[1]}" if pos else f"its button is {label!r}"
        raise FillError(f"this isn't the last step ({where}); use `fill.py next` first")
    baseline = _confirm_texts(page)
    _mark(frame)
    _press(btn)
    result = wait_step(page, frame, timeout_s=60, baseline=baseline)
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
    return {"status": "not_submitted", "detail": _step_info((_content_frames(page) or [page.main_frame])[0])}


def enter_code(page, frame, code: str) -> dict:
    for f in _content_frames(page) or [page.main_frame]:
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
            time.sleep(random.uniform(0.08, 0.2))
    baseline = _confirm_texts(page)
    _mark(f)
    _press(_primary_button(f))
    return wait_step(page, f, baseline=baseline)
