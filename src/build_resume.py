"""Compile a resume .tex and run the QA checks.

    .venv\\Scripts\\python src\\build_resume.py jobs\\<job_id>\\<file>.tex
    .venv\\Scripts\\python src\\build_resume.py --cover jobs\\<job_id>\\<cover>.tex

Writes next to the .tex: <file>.pdf, build.log, resume_text.txt, preview.png, qa.json.
--cover (cover letters): only compile errors, one page, and no em dashes are checked;
files are named cover_build.log, cover_text.txt, cover_preview.png, cover_qa.json.
Prints a report: FAIL lines must be fixed; WARN lines are layout hints to review (with
preview.png). Exit code 0 = no FAILs.

Hard checks: compiles without errors, exactly one page, no Overfull boxes, no em dashes,
exactly two bullets per project, no forbidden sections, published papers not repeated as
projects, required text present. Layout hints: project headers or skill rows wrapping to
a second line, uneven gaps between projects, bullets ending in a 1-2 word line, "~"
before numbers.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from tools import find_tool  # noqa: E402

RULES_FILE = ROOT / "profile" / "qa_rules.yaml"
SECTION_NAMES = ("education", "work experience", "technical skills", "projects", "publications")
BULLET = "\u2013"  # "--" bullet label renders as an en dash


# ---------------------------------------------------------------- LaTeX helpers

def strip_comments(tex: str) -> str:
    return "\n".join(re.sub(r"(?<!\\)%.*$", "", line) for line in tex.splitlines())


def braced(s: str, start: int) -> tuple[str, int]:
    """Return the contents of the {...} group opening at s[start] and the index after it."""
    depth, i = 0, start
    while i < len(s):
        if s[i] == "{" and (i == 0 or s[i - 1] != "\\"):
            depth += 1
        elif s[i] == "}" and s[i - 1] != "\\":
            depth -= 1
            if depth == 0:
                return s[start + 1:i], i + 1
        i += 1
    return s[start + 1:], len(s)


def plain(latex: str) -> str:
    """Rough LaTeX -> text, enough to match against the rendered PDF."""
    s = re.sub(r"\\href\{[^}]*\}", "", latex)
    s = s.replace("$|$", "|").replace("$\\sim$", "~").replace("---", "\u2014").replace("--", "\u2013")
    s = re.sub(r"\\([&%$#_])", r"\1", s)
    s = re.sub(r"\\[a-zA-Z]+\*?", "", s)
    s = s.replace("{", "").replace("}", "").replace("$", "")
    return re.sub(r"\s+", " ", s).strip()


def section_body(tex: str, name: str) -> str | None:
    m = re.search(r"\\section\*?\{" + re.escape(name) + r"\}", tex)
    if not m:
        return None
    rest = tex[m.end():]
    end = re.search(r"\\section\*?\{|\\end\{document\}", rest)
    return rest[: end.start()] if end else rest


def parse_projects(tex: str) -> list[dict]:
    body = section_body(tex, "Projects") or ""
    projects: list[dict] = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("\\textbf{"):
            name, after = braced(s, len("\\textbf"))
            stack = ""
            m = re.search(r"\\textit\{", s[after:])
            if m:
                stack, _ = braced(s, after + m.end() - 1)
            projects.append({"name": plain(name), "stack": plain(stack), "items": 0})
        elif projects:
            projects[-1]["items"] += len(re.findall(r"\\item\b", s))
    return projects


def parse_skill_rows(tex: str) -> list[dict]:
    body = section_body(tex, "Technical Skills") or ""
    rows = []
    for m in re.finditer(r"\\textbf\{([^}]*)\}(.*?)(?:\\\\\[\d+pt\]|\\vspace|$)", body, re.M):
        items = plain(m.group(2))
        if items:
            rows.append({"label": plain(m.group(1)), "last": items.split(",")[-1].strip()})
    return rows


# ---------------------------------------------------------------- PDF helpers

def rendered_rows(page) -> list[dict]:
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            text = "".join(sp["text"] for sp in ln["spans"]).strip()
            if text:
                x0, y0, x1, y1 = ln["bbox"]
                lines.append({"x0": x0, "y0": y0, "y1": y1, "text": text})
    lines.sort(key=lambda l: (round(l["y0"]), l["x0"]))
    rows: list[dict] = []
    for ln in lines:
        if rows and abs(rows[-1]["y0"] - ln["y0"]) < 1.5:
            rows[-1]["text"] += " " + ln["text"]
            rows[-1]["y1"] = max(rows[-1]["y1"], ln["y1"])
        else:
            rows.append(dict(ln))
    return rows


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u2019", "'")).strip().lower()


def ends_with_item(row_text: str, item: str) -> bool:
    """True if the rendered row ends with the whole item (not just its last letters)."""
    row, item = norm(row_text), norm(item)
    return row.endswith(item) and (len(row) == len(item) or row[-len(item) - 1] in " ,:|")


# ---------------------------------------------------------------- main

def load_rules() -> dict:
    rules = {"required_text": [], "forbidden_sections": ["Summary", "Leadership"],
             "published_papers": [], "max_gap_spread_pt": 2.0}
    if RULES_FILE.exists():
        import yaml

        rules.update(yaml.safe_load(RULES_FILE.read_text(encoding="utf-8")) or {})
    return rules


def build(tex_path: Path, cover: bool = False) -> dict:
    rules = load_rules()
    folder, stem = tex_path.parent, tex_path.stem
    prefix = "cover_" if cover else ""
    fails: list[str] = []
    warns: list[str] = []
    info: dict = {}

    # 1. Compile
    pdflatex = find_tool("pdflatex")
    if not pdflatex:
        return {"passed": False, "fails": ["pdflatex not found (run src\\doctor.py)"], "warns": [], "info": {}}
    proc = subprocess.run([pdflatex, "-interaction=nonstopmode", tex_path.name], cwd=folder,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    log_file = folder / f"{stem}.log"
    log = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else proc.stdout
    (folder / f"{prefix}build.log").write_text(log, encoding="utf-8")
    for ext in (".aux", ".out", ".log"):
        (folder / f"{stem}{ext}").unlink(missing_ok=True)

    log_lines = log.splitlines()
    errors = [f"{l} {log_lines[i + 1].strip() if i + 1 < len(log_lines) else ''}".strip()
              for i, l in enumerate(log_lines) if l.startswith("!")]
    overfull = [l.strip() for l in log_lines if l.startswith("Overfull")]
    if errors:
        fails.append("LaTeX errors: " + " | ".join(errors[:3]))
    if overfull:
        fails.append(f"{len(overfull)} Overfull box(es), text runs past the margin: " + " | ".join(overfull[:3]))

    # 2. Source checks
    raw = tex_path.read_text(encoding="utf-8")
    tex = strip_comments(raw)
    em = tex.count("\u2014") + len(re.findall(r"(?<!-)---(?!-)", tex))
    if em:
        fails.append(f"{em} em dash(es) in the .tex (D1): reword with commas, semicolons, or colons")
    if cover:
        return cover_pdf_checks(folder, stem, fails, warns, info)
    for name in rules["forbidden_sections"]:
        if re.search(r"\\section\*?\{" + re.escape(name) + r"\}", tex):
            fails.append(f"forbidden section \\section{{{name}}} (C3)")
    projects = parse_projects(tex)
    info["projects"] = [p["name"] for p in projects]
    if not 3 <= len(projects) <= 5:
        warns.append(f"{len(projects)} projects; rules expect 3 to 5 (E1.5)")
    for p in projects:
        if p["items"] != 2:
            fails.append(f"project '{p['name'][:50]}' has {p['items']} bullets, needs exactly 2 (C2)")
    if section_body(tex, "Publications") is not None:
        for p in projects:
            hit = next((k for k in rules["published_papers"] if k.lower() in p["name"].lower()), None)
            if hit:
                fails.append(f"'{p['name'][:50]}' is a published paper but Publications is included (C13)")
    for text in rules["required_text"]:
        if text not in tex:
            fails.append(f"missing required text: {text}")
    for m in re.finditer(r"(?<!\\)~(?=\s*\d)", tex):
        line_no = tex.count("\n", 0, m.start()) + 1
        warns.append(f"line {line_no}: '~' before a number; use $\\sim$ (C9)")

    # 3. PDF checks
    pdf_path = folder / f"{stem}.pdf"
    if not pdf_path.exists():
        fails.append("no PDF produced")
        return {"passed": False, "fails": fails, "warns": warns, "info": info}
    import pymupdf

    doc = pymupdf.open(pdf_path)
    info["pages"] = doc.page_count
    if doc.page_count != 1:
        fails.append(f"{doc.page_count} pages; must be exactly 1 (C1). Trim wording, never margins or font size")
    page = doc[0]
    (folder / "resume_text.txt").write_text(page.get_text("text", sort=True), encoding="utf-8")
    page.get_pixmap(dpi=90).save(folder / "preview.png")

    rows = rendered_rows(page)
    info["space_left_at_bottom_pt"] = round(page.rect.height - 21.6 - max(r["y1"] for r in rows), 1)

    def section_of(i: int) -> str:
        for j in range(i, -1, -1):
            if norm(rows[j]["text"]) in SECTION_NAMES:
                return norm(rows[j]["text"])
        return ""

    # C8: project headers on one line. Skill rows may wrap (the user's call: one page is
    # what matters), so a wrapped row is only noted.
    header_idx = []
    for p in projects:
        key = norm(p["name"])[:30]
        idx = next((i for i, r in enumerate(rows) if norm(r["text"]).startswith(key)), None)
        if idx is None:
            warns.append(f"couldn't find project header '{p['name'][:40]}' in the PDF to check its layout")
            continue
        header_idx.append(idx)
        if p["stack"] and not ends_with_item(rows[idx]["text"], p["stack"].split(",")[-1]):
            warns.append(f"project header wraps to a second line: '{p['name'][:40]}' (C8). Shorten the name or stack")
    wrapped = []
    for s in parse_skill_rows(tex):
        idx = next((i for i, r in enumerate(rows) if norm(r["text"]).startswith(norm(s["label"]))), None)
        if idx is not None and not ends_with_item(rows[idx]["text"], s["last"]):
            wrapped.append(s["label"])
    if wrapped:
        info["skill_rows_wrapped"] = wrapped

    # C6: even gaps between projects
    gaps = [round(rows[i]["y0"] - rows[i - 1]["y1"], 1) for i in header_idx[1:] if i > 0]
    info["gaps_between_projects_pt"] = gaps
    if len(gaps) > 1 and max(gaps) - min(gaps) > rules["max_gap_spread_pt"]:
        worst = header_idx[1:][gaps.index(max(gaps))]
        warns.append(f"uneven gaps between projects {gaps} (C6): extra space above '{rows[worst]['text'][:40]}'. "
                     "Usually the bullet before it fills its last line completely; shorten that bullet slightly")

    # Widows: bullets whose last line holds only 1-2 words
    i = 0
    while i < len(rows):
        if rows[i]["text"].startswith(BULLET) and section_of(i) in ("work experience", "projects"):
            j = i + 1
            while j < len(rows) and not rows[j]["text"].startswith(BULLET) and j not in header_idx \
                    and norm(rows[j]["text"]) not in SECTION_NAMES and rows[j]["y0"] - rows[j - 1]["y1"] < 4:
                j += 1
            if j - i >= 2 and len(rows[j - 1]["text"].split()) <= 2:
                warns.append(f"bullet ends with a short last line '{rows[j - 1]['text']}' "
                             f"(bullet starts '{rows[i]['text'][2:42]}...'): trim a few words to save a line")
            i = j
        else:
            i += 1

    return {"passed": not fails, "fails": fails, "warns": warns, "info": info}


def cover_pdf_checks(folder: Path, stem: str, fails: list, warns: list, info: dict) -> dict:
    pdf_path = folder / f"{stem}.pdf"
    if not pdf_path.exists():
        fails.append("no PDF produced")
        return {"passed": False, "fails": fails, "warns": warns, "info": info}
    import pymupdf

    doc = pymupdf.open(pdf_path)
    info["pages"] = doc.page_count
    if doc.page_count != 1:
        fails.append(f"{doc.page_count} pages; a cover letter must fit on 1 page. Trim wording")
    page = doc[0]
    (folder / "cover_text.txt").write_text(page.get_text("text", sort=True), encoding="utf-8")
    page.get_pixmap(dpi=90).save(folder / "cover_preview.png")
    return {"passed": not fails, "fails": fails, "warns": warns, "info": info}


def main() -> int:
    args = sys.argv[1:]
    cover = "--cover" in args
    args = [a for a in args if a != "--cover"]
    if len(args) != 1:
        print(__doc__)
        return 2
    tex_path = Path(args[0]).resolve()
    if not tex_path.exists():
        print(f"File not found: {tex_path}")
        return 2
    result = build(tex_path, cover=cover)
    prefix = "cover_" if cover else ""
    (tex_path.parent / f"{prefix}qa.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"{'PASS' if result['passed'] else 'FAIL'}: {tex_path.name}")
    for f in result["fails"]:
        print(f"  FAIL  {f}")
    for w in result["warns"]:
        print(f"  WARN  {w}")
    for k, v in result["info"].items():
        print(f"  info  {k}: {v}")
    print(f"  files {tex_path.with_suffix('.pdf').name}, {prefix}preview.png, {prefix or 'resume_'}text.txt, "
          f"{prefix}build.log, {prefix}qa.json")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
