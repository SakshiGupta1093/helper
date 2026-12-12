"""Save and check helper's secrets in Windows Credential Manager (via keyring).

Secret values are never printed, logged, or written to files.

Usage (PowerShell, from the project folder):
    .venv\\Scripts\\python src\\creds.py set notion_token
    .venv\\Scripts\\python src\\creds.py set gmail_app_password
    .venv\\Scripts\\python src\\creds.py set account_password
    .venv\\Scripts\\python src\\creds.py check
    .venv\\Scripts\\python src\\creds.py delete <name>
    .venv\\Scripts\\python src\\creds.py scan-staged   (run by the git pre-commit hook)
"""

from __future__ import annotations

import argparse
import getpass
import re
import subprocess
import sys
from pathlib import Path

import keyring

SERVICE = "helper"
ROOT = Path(__file__).resolve().parent.parent

SECRETS = {
    "notion_token": "Notion internal integration secret (starts with ntn_)",
    "gmail_app_password": "Gmail app password (16 characters)",
    "account_password": "Shared password for job-site accounts",
    "account_password_short": "Second job-site password for sites that cap length (e.g. 18 characters)",
}

# Folders that hold personal data and must never be committed (the repo is public).
PROTECTED_DIRS = ("profile/", "jobs/", "templates/", "tracker/", "browser_profile/")


def get_secret(name: str) -> str | None:
    """Return a saved secret for use inside a script. Never print the result."""
    if name not in SECRETS:
        raise KeyError(f"Unknown secret name: {name}")
    return keyring.get_password(SERVICE, name)


def cmd_set(name: str) -> int:
    if name not in SECRETS:
        print(f"Unknown name '{name}'. Choose one of: {', '.join(SECRETS)}")
        return 2
    value = getpass.getpass(f"Paste {SECRETS[name]} (hidden, press Enter when done): ").strip()
    if not value:
        print("Nothing entered; nothing saved.")
        return 1
    if name == "gmail_app_password":
        value = value.replace(" ", "")  # Google shows it as four groups of four
    keyring.set_password(SERVICE, name, value)
    print(f"Saved {name} to Windows Credential Manager.")
    return 0


def cmd_check() -> int:
    missing = 0
    for name, desc in SECRETS.items():
        is_set = keyring.get_password(SERVICE, name) is not None
        missing += not is_set
        print(f"  {'SAVED  ' if is_set else 'MISSING'}  {name:<20} {desc}")
    return 0 if missing == 0 else 1


def cmd_delete(name: str) -> int:
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        print(f"{name} was not saved.")
        return 1
    print(f"Deleted {name}.")
    return 0


def _personal_strings() -> dict[str, str]:
    """Personal details from profile/answers.yaml that must not appear in commits."""
    path = ROOT / "profile" / "answers.yaml"
    if not path.exists():
        return {}
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    personal = data.get("personal") or {}
    address = personal.get("address") or {}
    found: dict[str, str] = {}
    if personal.get("email"):
        found["email address"] = personal["email"]
    if personal.get("phone"):
        digits = re.sub(r"\D", "", personal["phone"])
        found["phone number"] = digits[-10:]
    if address.get("street"):
        found["street address"] = address["street"]
    return found


def cmd_scan_staged() -> int:
    """Block a commit if staged changes contain a saved secret or personal detail."""
    problems: list[str] = []

    names = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    for n in names:
        if n.replace("\\", "/").startswith(PROTECTED_DIRS):
            problems.append(f"staged file in a private folder: {n}")

    diff = subprocess.run(
        ["git", "diff", "--cached", "-U0", "--no-color"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout
    added = "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    added_digits = re.sub(r"\D", "", added)
    added_lower = added.lower()

    for name in SECRETS:
        value = keyring.get_password(SERVICE, name)
        if value and len(value) >= 6 and value in added:
            problems.append(f"saved secret '{name}' appears in the staged changes")

    for label, value in _personal_strings().items():
        if label == "phone number":
            if value and value in added_digits:
                problems.append("your phone number appears in the staged changes")
        elif value.lower() in added_lower:
            problems.append(f"your {label} appears in the staged changes")

    if problems:
        print("Commit blocked by helper's secret scan:")
        for p in problems:
            print(f"  - {p}")
        print("Remove these from the staged files, then commit again.")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage helper's secrets in Windows Credential Manager.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_set = sub.add_parser("set", help="save a secret (you'll be prompted; input is hidden)")
    p_set.add_argument("name", choices=list(SECRETS))
    sub.add_parser("check", help="list which secrets are saved, without showing them")
    p_del = sub.add_parser("delete", help="remove a saved secret")
    p_del.add_argument("name", choices=list(SECRETS))
    sub.add_parser("scan-staged", help="used by the git pre-commit hook")
    args = parser.parse_args()

    if args.cmd == "set":
        return cmd_set(args.name)
    if args.cmd == "check":
        return cmd_check()
    if args.cmd == "delete":
        return cmd_delete(args.name)
    return cmd_scan_staged()


if __name__ == "__main__":
    sys.exit(main())
