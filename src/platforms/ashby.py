"""Ashby application forms: jobs.ashbyhq.com/<org>/<job id>/application, and the same form
embedded in a company careers page (an iframe from jobs.ashbyhq.com; `?ashby_jid=` links).

One page, no account. Each question is a block with a stable `data-field-path` (the
question id, or a system name such as `_systemfield_name`, `_systemfield_email`,
`_systemfield_resume`, `_systemfield_location`, `_systemfield_eeoc_gender`); that is the
field key. The ids of radio and checkbox inputs carry a per-load prefix, so they are never
used as keys. Field kinds: text (text/email/url/number), tel, textarea, date (typed
MM/DD/YYYY; plans may say "today"), file, yesno (a Yes and a No button), radio_group,
checkbox_group (a one-option group is a consent box: {"check": true} ticks it), combobox
(type-ahead lists such as Location and School: options appear after typing, so plans give
{"value": "<option>"} and may add {"search": "<text to type>"}; School options read
"Name | Country | domain", so "<School> | United States" picks one when the name alone
matches schools in several countries), select,
and action ({"click": true}; "Add Education" takes {"entries": N} to stop at N entries, and
"Delete Education N" removes entry N). Education entries are sub-fields keyed
`<path>:<label>`, and `<path>#2:<label>` for a second entry.

Safety: hidden fields are never filled, and the "Autofill from resume" box is never used
(it overwrites answers). Ashby checks nothing in the browser before sending: Submit posts the
form at once, even with required fields empty, so submit() refuses while one is empty.
Submit first asks reCAPTCHA Enterprise for an invisible token; a challenge that shows goes
to the user. Ashby never emails a code.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urljoin

from platforms import FillError
from platforms.greenhouse import best_match, norm, pause  # noqa: F401  (fill.py calls handler.pause)
from platforms.icims import _captcha_visible, reveal_challenge  # noqa: F401
from platforms.jobvite import _parse_date, _set_box

NAME = "ashby"
ASHBY_FRAME = re.compile(r"ashbyhq\.com", re.I)
FORM_MARKER = "[data-field-path]"
SUBMIT_BUTTON = ".ashby-application-form-submit-button"
SUCCESS = ".ashby-application-form-success-container"
FAILURE = ".ashby-application-form-failure-container"
# A posting page (Overview tab): /<org>/<uuid>; the form is on /<org>/<uuid>/application.
POSTING_PATH = re.compile(r"^(/[^/]+/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(/application)?/?$", re.I)
APPLY_BUTTON = re.compile(r"^[^a-z0-9]*apply( now| here| for this (job|role|position))?[^a-z0-9]*$", re.I)
CONFIRM = re.compile(r"thank you for (applying|your (interest|application))|successfully submitted"
                     r"|application (has been |was )?(submitted|received)", re.I)
TRAP = re.compile(r"robots only|honey ?pot|beecatcher", re.I)
# Wording a person or an LLM planner must not act on blindly: human-check words and
# instructions addressed to AI. extract() flags them; the plan decides (and may stop to ask).
FLAG_WORDS = re.compile(r"so (that )?we know you('| a)re (a )?human|prove (that )?you('| a)re (a )?human"
                        r"|if you are an? (ai|llm|language model|bot)|if you('| a)re an? (ai|llm|language model|bot)"
                        r"|(ai|llm|language model)s? (should|must|may)( not)? answer|ignore (all )?previous instructions", re.I)

# Runs inside the form's frame. Returns every field on the form.
EXTRACT_JS = r"""
() => {
  const T = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const shown = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !el.closest('[aria-hidden=true]');
  };
  const esc = v => CSS.escape(v);
  const TITLE = '.ashby-application-form-question-title';
  const DESC = '.ashby-application-form-question-description';
  const isReq = t => !!t && /(^|\s)_required_/.test(t.className);
  const errorOf = b => {
    const n = [...b.querySelectorAll('[class*="error" i]')].find(e => shown(e) && !e.matches('input, textarea, select'));
    return n ? T(n).slice(0, 300) : '';
  };
  const sectionOf = b => {
    const s = b.closest('.ashby-application-form-section-container');
    return s ? T(s.querySelector('.ashby-application-form-section-header-title')).slice(0, 80) : '';
  };
  const out = [], seen = {};
  const TEXTISH = 'input:not([type=file]):not([type=checkbox]):not([type=radio]):not([type=hidden]), textarea, select';
  const kindOf = el => {
    if (el.tagName === 'TEXTAREA') return 'textarea';
    if (el.tagName === 'SELECT') return 'select';
    if (el.getAttribute('role') === 'combobox' || el.classList.contains('ashby-application-form-input-autocomplete')) return 'combobox';
    if (el.classList.contains('ashby-application-form-input-date')) return 'date';
    if (el.type === 'tel') return 'tel';
    return 'text';
  };
  const describe = (el, kind) => {
    const o = { kind, value: el.value || '' };
    if (el.maxLength > 0) o.max_length = el.maxLength;
    if (el.placeholder) o.placeholder = el.placeholder;
    if (kind === 'select') { o.options = [...el.options].map(x => T(x) || x.value).filter(Boolean);
                             o.value = [...el.selectedOptions].map(x => T(x)).join(', '); }
    return o;
  };
  for (const b of document.querySelectorAll('[data-field-path]')) {
    let path = b.getAttribute('data-field-path');
    seen[path] = (seen[path] || 0) + 1;
    if (seen[path] > 1) path = `${path}~${seen[path]}`;
    const title = b.querySelector(TITLE), desc = b.querySelector(DESC);
    const tText = T(title), dText = T(desc);
    const label = tText || dText;
    const help = tText ? dText.slice(0, 800) : '';
    const sel = `[data-field-path="${b.getAttribute('data-field-path')}"]`;
    const base = { key: path, selector: sel, nth_block: seen[b.getAttribute('data-field-path')] - 1,
                   label, required: isReq(title), help, error: errorOf(b), section: sectionOf(b), visible: shown(b) };
    if (/robots only|honey ?pot|beecatcher/i.test(`${label} ${path}`)) continue;

    const yesno = b.querySelector('.ashby-application-form-input-yesno');
    if (yesno) {
      const btns = [...yesno.querySelectorAll('button')];
      out.push({ ...base, kind: 'yesno', options: btns.map(T),
                 value: T(btns.find(x => x.getAttribute('aria-pressed') === 'true')) });
      continue;
    }
    const radios = [...b.querySelectorAll('input[type=radio]')], boxes = [...b.querySelectorAll('input[type=checkbox]')];
    const optLabel = i => T(i.id && b.querySelector(`label[for="${esc(i.id)}"]`)) || i.name || i.value;
    if (radios.length) {
      out.push({ ...base, kind: 'radio_group', options: radios.map(optLabel), value: radios.filter(i => i.checked).map(optLabel) });
      continue;
    }
    if (b.querySelector('.ashby-application-form-input-checkbox-group') && boxes.length) {
      out.push({ ...base, kind: 'checkbox_group', options: boxes.map(optLabel), value: boxes.filter(i => i.checked).map(optLabel) });
      continue;
    }
    const file = b.querySelector('input[type=file]');
    if (file) {
      out.push({ ...base, kind: 'file', accept: file.accept || '',
                 value: [...b.querySelectorAll('.ashby-application-form-input-file-item-name')].map(T).join(', ') });
      continue;
    }
    const entries = [...b.querySelectorAll('[class]')]
      .filter(e => [...e.classList].some(c => /^ashby-application-form-input-[a-z]+-entry$/.test(c)));
    if (entries.length) {
      // Repeating entries (Education): one sub-field per box, keyed <path>:<label> / <path>#N:<label>.
      const all = [...b.querySelectorAll(TEXTISH)];
      entries.forEach((en, ei) => {
        for (const el of en.querySelectorAll(TEXTISH)) {
          const holder = el.closest('[class*="stack"]') || el.parentElement;
          const l = (el.id && b.querySelector(`label[for="${esc(el.id)}"]`)) || (holder && holder.querySelector('label'));
          const sub = T(l) || el.placeholder || `box ${all.indexOf(el) + 1}`;
          out.push({ ...base, ...describe(el, kindOf(el)), key: `${path}${ei ? '#' + (ei + 1) : ''}:${sub}`,
                     label: `${label}: ${sub}`, required: isReq(l), inner: TEXTISH, nth: all.indexOf(el),
                     entry: ei + 1, visible: shown(el) });
        }
      });
      entries.forEach((en, ei) => {
        const del = [...en.querySelectorAll('button')].find(x => /^delete$/i.test(T(x)));
        const what = T(en.querySelector('[class*="Label"], [class*="label"]')) || 'entry';
        if (del && shown(del) && !del.disabled)
          out.push({ ...base, key: `action:Delete ${what} ${ei + 1}`, kind: 'action', label: `Delete ${what} ${ei + 1}`,
                     required: false, value: '', button: 'Delete', entry: ei + 1 });
      });
      for (const btn of b.querySelectorAll('button')) {
        const name = T(btn).replace(/^\+\s*/, '');
        if (/^add\b/i.test(name) && shown(btn) && !btn.disabled)
          out.push({ ...base, key: `action:${name}`, kind: 'action', label: name, required: false, value: '',
                     button: T(btn), entries: entries.length });
      }
      continue;
    }
    const ctl = b.querySelector(TEXTISH);
    if (ctl) {
      out.push({ ...base, ...describe(ctl, kindOf(ctl)), inner: TEXTISH, nth: 0 });
      continue;
    }
    out.push({ ...base, kind: 'unknown', value: '',
               help: (help + ' [controls: ' + [...b.querySelectorAll('input, button, [role]')]
                 .map(e => e.tagName.toLowerCase() + (e.type ? ':' + e.type : '') + (e.getAttribute('role') ? '[' + e.getAttribute('role') + ']' : '')).join(' ') + ']').trim() });
  }
  return out;
}
"""
# Option texts. School results hold a name, a country, and a web domain in separate spans:
# they read "<School> | <Country> | <domain>".
OPTIONS_JS = r"""(id) => { const box = document.getElementById(id);
  const T = e => (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
  return box ? [...box.querySelectorAll('[role=option]')].map(o => {
    const leaves = [...o.querySelectorAll('*')].filter(e => !e.children.length && T(e));
    return leaves.length > 1 ? leaves.map(T).join(' | ') : T(o); }) : []; }"""
FAILURE_JS = r"""(sel) => [...document.querySelectorAll(sel)]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
  .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | ')"""
SEARCH_BOX = re.compile(r"_systemfield_location|location|\bcity\b|school|university|college", re.I)


def _flag(field: dict) -> str:
    text = f"{field.get('label', '')} {field.get('help', '')}".replace("\u2019", "'").replace("\u2018", "'")
    m = FLAG_WORDS.search(text)
    return f"wording addressed to AI or a human check ({m.group(0)!r}); decide before answering" if m else ""


# ---------------------------------------------------------------- finding the form

def _has_form(frame) -> bool:
    try:
        return frame.locator(FORM_MARKER).count() > 0
    except Exception:  # noqa: BLE001  (detached frame)
        return False


def _frames(page) -> list:
    return [page.main_frame] + [f for f in page.frames if f != page.main_frame and f.url and ASHBY_FRAME.search(f.url)]


def find_form(page, timeout_s: float = 15):
    deadline, scrolled = time.time() + timeout_s, False
    while time.time() < deadline:
        for f in _frames(page):
            if _has_form(f):
                return f
        if not scrolled:  # embedded forms often load lazily near the bottom of a careers page
            try:
                page.mouse.wheel(0, 30000)
            except Exception:  # noqa: BLE001
                pass
            scrolled = True
        time.sleep(0.5)
    return None


def _application_url(url: str) -> str | None:
    """jobs.ashbyhq.com/<org>/<uuid> (the Overview tab) -> .../<uuid>/application."""
    from urllib.parse import urlparse, urlunparse
    u = urlparse(url)
    if "ashbyhq.com" not in u.netloc:
        return None
    m = POSTING_PATH.match(u.path)
    if not m or m.group(2):
        return None
    return urlunparse(u._replace(path=m.group(1) + "/application"))


def _closed(page) -> bool:
    """A closed Ashby posting shows "Job not found" (the URL stays) or redirects to the
    company's job list (/<org> only)."""
    from urllib.parse import urlparse
    u = urlparse(page.url)
    if "ashbyhq.com" in u.netloc and len([p for p in u.path.split("/") if p]) <= 1:
        return True
    return bool(re.search(r"job not found|job you requested was not found", _body_text(page.main_frame), re.I))


def _follow_apply(page):
    """Careers pages may show the Ashby form only after an Apply button."""
    for sel in ("a", "button, [role=button]"):
        loc = page.locator(sel).filter(has_text=APPLY_BUTTON)
        for i in range(min(loc.count(), 6)):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                href = el.get_attribute("href") if sel == "a" else None
                if href and not href.startswith(("#", "javascript:")):
                    page.goto(urljoin(page.url, href), wait_until="domcontentloaded", timeout=60000)
                else:
                    el.click(timeout=8000)
            except Exception:  # noqa: BLE001
                continue
            pause(1.0, 2.0)
            frame = find_form(page, timeout_s=15)
            if frame:
                return frame
    return None


def open_form(page):
    target = _application_url(page.url)
    if target:
        page.goto(target, wait_until="domcontentloaded", timeout=60000)
    frame = find_form(page, timeout_s=10)
    if frame is None and _closed(page):
        raise FillError("the posting is closed (Ashby shows 'Job not found' or the company's job list)")
    if frame is None:
        frame = _follow_apply(page)
    if frame is not None:
        try:
            if not frame.locator(FORM_MARKER).first.is_visible():
                raise FillError("the application form is on the page but hidden; helper never fills a form "
                                "a person can't see")
        except FillError:
            raise
        except Exception:  # noqa: BLE001
            pass
    return frame


# ---------------------------------------------------------------- reading fields

def read_values(frame) -> list[dict]:
    fields = frame.evaluate(EXTRACT_JS)
    for f in fields:
        flag = _flag(f)
        if flag:
            f["flag"] = flag
    return fields


def _block(frame, field):
    return frame.locator(field["selector"]).nth(field.get("nth_block", 0))


def _control(frame, field):
    return _block(frame, field).locator(field.get("inner", "input, textarea")).nth(field.get("nth", 0))


def _listbox_options(frame, inp, seconds: float) -> list[str]:
    deadline, texts = time.time() + seconds, []
    while time.time() < deadline:
        box = inp.get_attribute("aria-controls")
        if box and inp.get_attribute("aria-expanded") == "true":
            texts = frame.evaluate(OPTIONS_JS, box)
            if texts:
                break
        frame.wait_for_timeout(250)
    return texts


def extract(frame) -> list[dict]:
    fields = read_values(frame)
    for f in fields:
        if f["kind"] != "combobox" or not f["visible"]:
            continue
        if SEARCH_BOX.search(f"{f['key']} {f['label']} {f.get('placeholder', '')}"):
            f["options"], f["async"], f["menu_notice"] = [], True, "type to search"
            continue
        # A fixed list behind a type-ahead box: open it to read the options, then close it.
        inp = _control(frame, f)
        try:
            inp.click(timeout=4000)
            opts = _listbox_options(frame, inp, 2.5)
            inp.press("Escape")
        except Exception:  # noqa: BLE001
            opts = []
        f["options"] = opts
        if not opts:
            f["async"], f["menu_notice"] = True, "options appear after typing"
    return fields


# ---------------------------------------------------------------- filling

def _choose(frame, field: dict, answer: dict) -> str:
    want = str(answer.get("value", "")).strip()
    if not want:
        raise FillError("a list needs 'value' (the option to pick); 'search' is optional")
    inp = _control(frame, field)
    # Always type and pick: text typed without picking a suggestion looks the same in the box
    # but isn't a choice.
    search = str(answer.get("search") or want.split(" | ")[0])
    inp.click(timeout=6000)
    if inp.input_value():
        inp.fill("")
    inp.press_sequentially(search, delay=60)
    texts = _listbox_options(frame, inp, 8)
    idx = best_match(texts, want) if texts else None
    if idx is None:
        inp.press("Escape")
        raise FillError(f"no option matches {want!r} after typing {search!r}; options: {texts[:15]}")
    box = inp.get_attribute("aria-controls")
    frame.locator(f'[id="{box}"] [role=option]').nth(idx).click(timeout=6000)
    frame.wait_for_timeout(500)
    got = inp.input_value()
    if norm(got) != norm(texts[idx].split(" | ")[0]):  # a school box keeps only the name
        raise FillError(f"list shows {got!r} after picking {texts[idx]!r}")
    return texts[idx]


def _upload(frame, field: dict, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    block = _block(frame, field)
    block.locator("input[type=file]").first.set_input_files(path)
    deadline = time.time() + 20
    while time.time() < deadline:  # the dropzone shows a file chip with the name once uploaded
        chips = [c.strip() for c in block.locator(".ashby-application-form-input-file-item-name").all_inner_texts()]
        if name in chips:
            return f"uploaded {name}"
        frame.wait_for_timeout(400)
    raise FillError(f"uploaded {name}, but the form doesn't show the file yet")


def _yesno(frame, field: dict, answer: dict) -> str:
    raw = answer.get("value", answer.get("check"))
    want = {"true": "yes", "false": "no"}.get(str(raw).strip().lower(), str(raw).strip().lower())
    if want not in ("yes", "no"):
        raise FillError("a Yes/No question needs 'value': 'Yes' or 'No'")
    btn = _block(frame, field).locator(f'.ashby-application-form-input-yesno button[data-option="{want}"]')
    if btn.get_attribute("aria-pressed") != "true":
        btn.scroll_into_view_if_needed()
        btn.click(timeout=6000)
        frame.wait_for_timeout(300)
    if btn.get_attribute("aria-pressed") != "true":
        raise FillError(f"{want.title()} didn't stay pressed")
    return want.title()


def _group(frame, field: dict, answer: dict) -> str:
    kind = "radio" if field["kind"] == "radio_group" else "checkbox"
    boxes = _block(frame, field).locator(f"input[type={kind}]")
    labels = field["options"]
    if "values" in answer or "value" in answer:
        wants = answer.get("values") or [answer["value"]]
    elif "check" in answer and kind == "checkbox" and len(labels) == 1:
        wants = labels if answer["check"] else []  # a consent box ("I agree")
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


ENTRY_COUNT_JS = r"""(b) => [...b.querySelectorAll('[class]')]
  .filter(e => [...e.classList].some(c => /^ashby-application-form-input-[a-z]+-entry$/.test(c))).length"""
ENTRY_CLASS_JS = r"""(b) => { for (const e of b.querySelectorAll('[class]'))
  for (const c of e.classList) if (/^ashby-application-form-input-[a-z]+-entry$/.test(c)) return c; return ''; }"""


def _action(frame, field: dict, answer: dict) -> str:
    """"Add Education" adds an entry; {"entries": N} clicks only while there are fewer than N
    (so a re-run doesn't add more). "Delete Education N" removes entry N."""
    if not answer.get("click"):
        raise FillError("an action needs {\"click\": true} in the plan")
    block = _block(frame, field)
    count = lambda: block.evaluate(ENTRY_COUNT_JS)  # noqa: E731
    if field.get("button") == "Delete":
        cls = block.evaluate(ENTRY_CLASS_JS)
        before = count()
        if not cls or field["entry"] > before:
            raise FillError(f"entry {field['entry']} isn't on the form; run extract again")
        block.locator(f".{cls}").nth(field["entry"] - 1).locator("button", has_text="Delete").first.click(timeout=6000)
        frame.wait_for_timeout(800)
        if count() != before - 1:
            raise FillError(f"{field['label']!r} didn't remove the entry")
        return f"clicked {field['label']!r}; {count()} entries left"
    want = int(answer.get("entries") or 0)
    if want and count() >= want:
        return f"{count()} entries already; not clicked"
    btn = block.locator("button").filter(has_text=field["button"]).filter(visible=True).first
    for _ in range(max(1, want - count()) if want else 1):
        before = count()
        btn.click(timeout=6000)
        frame.wait_for_timeout(800)
        if count() <= before:
            raise FillError(f"{field['label']!r} didn't add an entry")
    return f"clicked {field['label']!r}; {count()} entries now"


def _date(frame, field: dict, value: str) -> str:
    text = _parse_date(str(value)).strftime("%m/%d/%Y")
    inp = _control(frame, field)
    inp.click(timeout=6000)
    inp.fill(text)
    inp.press("Tab")  # closes the calendar; the typed date stays
    frame.wait_for_timeout(300)
    got = inp.input_value()
    if got != text:
        raise FillError(f"date box shows {got!r} after typing {text!r}")
    return text


def apply_answer(frame, field: dict, answer: dict) -> str:
    """Fill one field. Returns a short description of what was entered."""
    if TRAP.search(f"{field.get('key', '')} {field.get('label', '')}"):
        raise FillError("this is a bot trap; helper never fills it")
    if not field.get("visible", True) or not _block(frame, field).is_visible():
        raise FillError("field is hidden from people; helper never fills hidden fields")
    kind = field["kind"]
    if kind == "action":
        return _action(frame, field, answer)
    if kind == "file":
        if not answer.get("file"):
            raise FillError("file field needs 'file' in the plan")
        return _upload(frame, field, answer["file"])
    if kind == "yesno":
        return _yesno(frame, field, answer)
    if kind in ("radio_group", "checkbox_group"):
        return _group(frame, field, answer)
    if kind == "combobox":
        return _choose(frame, field, answer)
    if kind == "date":
        return _date(frame, field, answer.get("value", ""))
    if kind == "select":
        idx = best_match(field.get("options", []), str(answer.get("value", "")))
        if idx is None:
            raise FillError(f"no option matches {answer.get('value')!r}; options: {field.get('options', [])[:15]}")
        _control(frame, field).select_option(label=field["options"][idx])
        return field["options"][idx]
    if kind in ("text", "tel", "textarea"):
        value = str(answer.get("value", ""))
        if field.get("max_length") and len(value) > field["max_length"]:
            raise FillError(f"answer is {len(value)} characters; the box takes {field['max_length']}")
        loc = _control(frame, field)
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

def _text(frame, sel: str) -> str:
    try:
        return frame.evaluate(FAILURE_JS, sel)
    except Exception:  # noqa: BLE001
        return ""


def _body_text(frame) -> str:
    try:
        return frame.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:  # noqa: BLE001
        return ""


def wait_outcome(page, baseline: str = "", timeout_s: float = 60) -> dict:
    """After a submit click: confirmed | captcha | errors | unknown. The form is replaced by
    a success box whose wording each company writes, so the box itself is the signal."""
    deadline, same_since = time.time() + timeout_s, None
    while time.time() < deadline:
        time.sleep(1.0)
        for f in _frames(page):
            ok = _text(f, SUCCESS)
            if ok:
                return {"status": "confirmed", "detail": ok[:300]}
            try:
                form_gone = not _has_form(f) and f.locator(SUBMIT_BUTTON).count() == 0
            except Exception:  # noqa: BLE001  (a frame detached while the page changed)
                continue
            m = CONFIRM.search(_body_text(f)) if form_gone else None
            if m:
                return {"status": "confirmed", "detail": m.group(0)}
        if _captcha_visible(page):
            return {"status": "captcha", "detail": "a CAPTCHA challenge is showing; the user has to solve it"}
        frame = find_form(page, timeout_s=1)
        failure = _text(frame, FAILURE) if frame else ""
        if failure and failure != baseline:
            return {"status": "errors", "detail": [failure[:600]]}
        if failure:  # the same message as before the click: Ashby may be re-showing it
            same_since = same_since or time.time()
            if time.time() - same_since > 12:
                return {"status": "errors", "detail": [failure[:600]]}
    return {"status": "unknown", "detail": "no success box, CAPTCHA, or error appeared; check the screenshot"}


def outcome(page) -> dict:
    """Look for a result without clicking anything (e.g. after the user pressed Submit)."""
    return wait_outcome(page, "", timeout_s=6)


def submit(page, frame) -> dict:
    fields = read_values(frame)
    empty = [f["label"][:60] or f["key"] for f in fields if f["required"] and f.get("visible", True)
             and f["kind"] != "action" and f.get("value") in ("", [], None, False)]
    if empty:
        raise FillError("not submitted: Ashby sends the form without checking it, and these required "
                        f"fields are empty: {empty}")
    flagged = [f["label"][:60] for f in fields if f.get("flag")]
    btn = frame.locator(SUBMIT_BUTTON).filter(visible=True)
    if btn.count() != 1:
        raise FillError(f"expected one visible Submit Application button, found {btn.count()}")
    baseline = _text(frame, FAILURE)
    pause(0.6, 1.4)
    btn.first.scroll_into_view_if_needed()
    btn.first.click(timeout=8000)
    result = wait_outcome(page, baseline)
    if flagged:
        result["flagged_fields"] = flagged
    return result


def enter_code(page, frame, code: str) -> dict:
    raise FillError("Ashby forms don't ask for emailed codes; check the browser window")
