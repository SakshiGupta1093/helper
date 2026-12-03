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
- Roles to look for when scanning postings: `profile/target_roles.md`.

## Layout
- `src/` scripts:
  - `browser.py` opens/attaches to helper's Chrome (CDP on 127.0.0.1:9333, profile in
    `browser_profile/`). `attach()` is the context manager other scripts use.
    `browser.py close <url text>` closes matching tabs. A confirmed `fill.py submit` closes
    its own tab, so the tabs left open are only the ones that need the user.
  - `scrape.py` saves a posting to `jobs/<job_id>/` (jd.md, meta.json, page_text.txt,
    posting.png); JSON-LD first, then scored page sections; flags duplicates and
    closed postings (redirect to the job list or "no longer accepting"; exit code 1).
  - `build_resume.py` compiles + QA (FAIL = must fix, WARN = layout hints); private rules
    in `profile/qa_rules.yaml`.
  - `past_resumes.py` add/list for `profile/past_resumes/index.csv`. `build_resume.py
    --cover` builds cover letters.
  - `fill.py` open/extract/apply/check/submit/code/outcome/runs; per-platform handlers in
    `platforms/` (only `greenhouse.py` so far). Plans are `jobs/<id>/plan_pageN.json`.
    Never fills hidden fields; submit refuses without `--approved` for a platform's first
    3 runs (counts in `tracker/platform_runs.json`).
  - `notion.py` check/find/upsert/sync against the tracker mapped in
    `profile/tracker.yaml`; CSV backup in `tracker/applications.csv`.
  - `inbox.py` check/code/link: Gmail INBOX read-only, prints only the code or link.
  - `creds.py` (secrets), `doctor.py` (health check), `tools.py` (finds pdflatex),
    `setup_templates.py` (builds `templates/` from `resume_format.md`).
- `.claude/commands/tailor.md` is the `/tailor` workflow; `apply.md` is `/apply`.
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
- Phase 0 (setup): done and pushed.
- Phase 1 (`/tailor`): done and pushed. Ran on 3 real postings (SWE, ML, Data; two
  Greenhouse, one Workday); the user approved all three resumes.
- Phase 2a (Greenhouse `/apply`, Notion, Gmail codes): built. Tested: field extraction and
  a full sandbox fill (all field kinds, stitched screenshot) on a form that was never
  submitted, the submit guard, Notion create/update/upload on a throwaway row, Gmail
  login, code parsing. The 3 review runs on real Greenhouse postings (one embedded form,
  two hosted) all submitted and confirmed, so Greenhouse runs now auto-submit. Notes stay
  in the local CSV. The only Notion note is `notion.py upsert --need`: one line on what the
  user must give or do, shown while a row is "Complete it" and cleared once it is Applied.
  Next: Phase 2b (Workday).
- Greenhouse notes: pages with smooth scrolling or shifting layout stall Playwright clicks,
  so dropdowns, checkboxes, and submit use the keyboard; cross-site form iframes need
  scroll-and-stitch screenshots. Company career sites with `?gh_jid=` links count as
  Greenhouse: `fill.py` follows the visible Apply button and refuses a form that is still
  collapsed or hidden on the page. Multi-select dropdowns are verified after filling. `fill.py apply` re-reads the form (up to
  twice) when planned fields appear only after earlier answers (race after Hispanic = No).
- PDF QA uses PyMuPDF (pip) instead of Poppler: page count, `get_text()` for wrapping and
  ATS checks, `get_pixmap(dpi=90)` for `preview.png`.
