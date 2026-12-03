"""Check that helper's tools, files, and secrets are ready.

    .venv\\Scripts\\python src\\doctor.py
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

CHROME_PATHS = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe",
]

failures = 0


def line(ok: bool, label: str, detail: str = "", required: bool = True) -> None:
    global failures
    status = "OK     " if ok else ("MISSING" if required else "LATER  ")
    if not ok and required:
        failures += 1
    print(f"  {status}  {label:<28} {detail}")


def tool_version(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0] if text else ""
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def main() -> int:
    print("Python")
    in_venv = sys.prefix != sys.base_prefix
    line(in_venv, "project .venv", sys.executable if in_venv else "run with .venv\\Scripts\\python")
    for mod in ("playwright", "yaml", "keyring", "pymupdf"):
        try:
            importlib.import_module(mod)
            line(True, f"package {mod}")
        except ImportError:
            line(False, f"package {mod}", "pip install -r requirements.txt")

    print("\nLaTeX")
    from tools import find_tool

    pdflatex = find_tool("pdflatex")
    line(bool(pdflatex), "pdflatex",
         f"{pdflatex}  ({tool_version([pdflatex, '--version'])})" if pdflatex else "not installed (README step 1)")
    initexmf = find_tool("initexmf")
    if initexmf:
        value = tool_version([initexmf, "--show-config-value=[MPM]AutoInstall"])
        line(value == "1", "MiKTeX auto-install packages", f"AutoInstall={value or 'unset'}")

    print("\nBrowser")
    chrome = next((p for p in CHROME_PATHS if p.exists()), None)
    line(chrome is not None, "Google Chrome", str(chrome) if chrome else "install Chrome")

    print("\nProfile files")
    for name in ("resume_rules.md", "master_resume.md", "resume_format.md", "examples.md", "answers.yaml"):
        line((ROOT / "profile" / name).exists(), f"profile/{name}")
    line((ROOT / "profile" / "past_resumes" / "index.csv").exists(), "profile/past_resumes/index.csv")
    for name in ("resume_template.tex", "cover_letter_template.tex"):
        exists = (ROOT / "templates" / name).exists()
        line(exists, f"templates/{name}", "" if exists else "run src\\setup_templates.py")

    answers = ROOT / "profile" / "answers.yaml"
    if answers.exists():
        import yaml

        data = yaml.safe_load(answers.read_text(encoding="utf-8")) or {}
        nulls = [f"{sec}.{k}" for sec, vals in data.items() if isinstance(vals, dict) for k, v in vals.items() if v is None]
        line(not nulls, "answers.yaml filled in", ", ".join(nulls) if nulls else "", required=False)

    print("\nSecrets")
    try:
        from creds import SECRETS, get_secret

        for name in SECRETS:
            saved = get_secret(name) is not None
            line(saved, name, "" if saved else "creds.py set " + name)
    except Exception as exc:  # noqa: BLE001
        line(False, "Credential Manager", f"error: {exc}")
    tracker_cfg = ROOT / "profile" / "tracker.yaml"
    line(tracker_cfg.exists(), "profile/tracker.yaml (Notion database + columns)",
         "" if tracker_cfg.exists() else "copy the database id and column names into it")
    print("  Online checks: notion.py check, inbox.py check")

    print("\n" + ("All required checks passed." if failures == 0 else f"{failures} required item(s) missing."))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
