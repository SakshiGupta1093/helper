"""Find external tools (pdflatex, MiKTeX helpers) consistently across scripts.

PDF checks (page count, text extraction, PNG preview) use PyMuPDF, a Python package,
so no Poppler install is needed.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# MiKTeX's default install folders. Checked when a tool isn't on PATH yet, so scripts
# work right after installing MiKTeX, before a restart refreshes PATH.
MIKTEX_BINS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64",
    Path(r"C:\Program Files\MiKTeX\miktex\bin\x64"),
]


def find_tool(name: str) -> str | None:
    """Return the full path to a tool, or None if it isn't installed."""
    found = shutil.which(name)
    if found:
        return found
    for folder in MIKTEX_BINS:
        candidate = folder / f"{name}.exe"
        if candidate.exists():
            return str(candidate)
    return None
