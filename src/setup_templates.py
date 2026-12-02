"""Build templates/ from profile/resume_format.md.

templates/ is gitignored because it holds your contact details, so run this once after
cloning (and again with --force whenever resume_format.md changes).

    .venv\\Scripts\\python src\\setup_templates.py [--force]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORMAT_FILE = ROOT / "profile" / "resume_format.md"
TEMPLATES = ROOT / "templates"

# (heading in resume_format.md, output file)
SOURCES = [
    ("## Full resume template", "resume_template.tex"),
    ("## Cover letters", "cover_letter_template.tex"),
]


def first_latex_block_after(text: str, heading: str) -> str:
    start = text.find(heading)
    if start == -1:
        raise ValueError(f"Heading not found in resume_format.md: {heading!r}")
    m = re.search(r"```latex\n(.*?)```", text[start:], flags=re.DOTALL)
    if not m:
        raise ValueError(f"No ```latex block after {heading!r}")
    return m.group(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="overwrite existing templates")
    args = parser.parse_args()

    if not FORMAT_FILE.exists():
        print(f"Missing {FORMAT_FILE.relative_to(ROOT)}. Put your profile files in profile/ first.")
        return 1
    text = FORMAT_FILE.read_text(encoding="utf-8")
    TEMPLATES.mkdir(exist_ok=True)

    for heading, filename in SOURCES:
        out = TEMPLATES / filename
        if out.exists() and not args.force:
            print(f"  kept     templates/{filename} (use --force to rebuild)")
            continue
        out.write_text(first_latex_block_after(text, heading), encoding="utf-8")
        print(f"  wrote    templates/{filename}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
