# helper

Local job-application assistant for Windows. Claude Code (this session) does all the
judgment work: eligibility checks, resume tailoring, deciding form answers. The Python
scripts only do mechanical work: browser control, LaTeX builds, files, logging.
**No Python code may call an LLM API.**

## Read first
Decisions that override the spec (private, gitignored):
@profile/helper_decisions.md

- Full build spec: `profile/helper-claude-code-prompt.md` (read before building a phase).
- Resume sources of truth: `profile/resume_rules.md`, `profile/master_resume.md`,
  `profile/resume_format.md`, `profile/examples.md`.
- Form answers: `profile/answers.yaml`. Never invent an answer that isn't there.

## Layout
- `src/` scripts. `src/creds.py` (secrets), `src/doctor.py` (health check),
  `src/setup_templates.py` (builds `templates/` from `resume_format.md`).
- `profile/` personal data and rules. `profile/past_resumes/` + `index.csv` hold prior
  tailored resumes to start from.
- `templates/` LaTeX templates (generated, gitignored).
- `jobs/<job_id>/` per-application files. `tracker/` offline backup of tracker rows.
- `browser_profile/` Chrome profile that keeps job sites logged in.

## Conventions
- Give the user PowerShell commands. Use `pathlib` for paths.
- Run scripts as `.venv\Scripts\python src\<script>.py` (auto-approved in
  `.claude/settings.json`).
- Secrets only through `creds.get_secret()`. Never print, log, or write a secret value.
- The repo is public. Never commit `profile/`, `jobs/`, `templates/`, `tracker/`,
  `browser_profile/`. The pre-commit hook (`.githooks/`, enabled with
  `git config core.hooksPath .githooks`) blocks secrets and personal details.
- Commit and push at the end of each phase, after the user OKs it.

## Status
- Phase 0 (setup): built and verified (MiKTeX 25.12 per-user install, template compiles
  to 1 page with no errors/Overfull, ligature words extract intact). Waiting on the
  user's OK to commit and push.
- PDF QA uses PyMuPDF (pip) instead of Poppler: page count, `get_text()` for wrapping and
  ATS checks, `get_pixmap(dpi=90)` for `preview.png`.
