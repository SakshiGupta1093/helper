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
    `browser_profile/`). `attach()` is the context manager other scripts use; it shows
    tabs Chrome's Memory Saver discarded (a connection can't see them) and reconnects.
    `browser.py close <url text>` closes matching tabs. A confirmed `fill.py submit` closes
    its own tab, so the tabs left open are only the ones that need the user.
  - `scrape.py` saves a posting to `jobs/<job_id>/` (jd.md, meta.json, page_text.txt,
    posting.png); JSON-LD first, then scored page sections; flags duplicates and
    closed postings (redirect to the job list or "no longer accepting"; exit code 1). A
    company careers page with `?icims=1` or a link to exactly one iCIMS job is platform
    `icims`, with that link as `application_url` and the iCIMS job id as `job_req_id`.
    `jobvite.com` URLs are platform `jobvite`; `applytojob.com` URLs are `jazzhr`;
    `recruiting.ultipro.com` URLs are `ukg` (the first path part is the company's tenant);
    `*.oraclecloud.com/hcmUI/CandidateExperience/` URLs are `oracle`.
  - `build_resume.py` compiles + QA (FAIL = must fix, WARN = layout hints; a wrapped skill
    row is only noted, since one page is what matters); private rules in
    `profile/qa_rules.yaml`.
  - `past_resumes.py` add/list for `profile/past_resumes/index.csv`. `build_resume.py
    --cover` builds cover letters.
  - `fill.py` open/extract/apply/check/next/submit/code/outcome/runs; per-platform handlers
    in `platforms/` (`greenhouse.py`, `icims.py`, `jobvite.py`, `jazzhr.py`, `ukg.py`, `oracle.py`). Plans are
    `jobs/<id>/plan_pageN.json`,
    one per step on multi-step forms (`next` presses a step's Next, never the final
    Submit). Never fills hidden fields; a `secret` answer types a creds.py secret into a
    password field only, never printed or saved. Submit refuses without `--approved` for a
    platform's first 3 runs (counts in `tracker/platform_runs.json`; platforms the user
    cleared early are listed there under `auto_ok`). Accounts it creates
    are listed (no passwords) in `profile/<platform>_accounts.txt`.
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
- Phase 4, iCIMS part (started early while Workday was down): `platforms/icims.py`,
  `fill.py next`, secret answers, account list, iCIMS detection in `scrape.py`. All 3
  review runs submitted and confirmed, so iCIMS runs now auto-submit; two auto runs done.
  Committed and pushed. Open item: one portal's Major dropdown
  showed "Computer Science" but stored "Computer Science (Embedded Focus)"; check review
  pages for stored values.
- Phase 4, Jobvite part: `platforms/jobvite.py`. 2 review runs submitted and confirmed;
  the user cleared Jobvite to auto-submit without a third (`auto_ok` in
  `tracker/platform_runs.json`). Committed and pushed.
- Phase 4, JazzHR part: `platforms/jazzhr.py`. Review run 1 of 3 submitted and confirmed.
  Committed and pushed.
- Phase 4, UKG part: `platforms/ukg.py`. Review run 1 of 3 (NCEMC) submitted and
  confirmed. Committed and pushed.
- Phase 4, Oracle part: `platforms/oracle.py` (Oracle Recruiting Cloud Candidate
  Experience). Review run 1 of 3 (Ralliant) submitted and confirmed. Committed and pushed.
  No hand-fill forms are waiting now.
- Greenhouse notes: pages with smooth scrolling or shifting layout stall Playwright clicks,
  so dropdowns, checkboxes, and submit use the keyboard; cross-site form iframes need
  scroll-and-stitch screenshots. Company career sites with `?gh_jid=` links count as
  Greenhouse: `fill.py` follows the visible Apply button and refuses a form that is still
  collapsed or hidden on the page. Multi-select dropdowns are verified after filling. `fill.py apply` re-reads the form (up to
  twice) when planned fields appear only after earlier answers (race after Hispanic = No).
- iCIMS notes: the portal runs inside the `icims_content_iframe` frame, and a step's form
  can sit in a further nested frame (`icims_formFrame`); the handler uses whichever frame
  shows fields. Uploading the resume posts the step and reloads it with parsed data, so
  plans list the resume first. Country/State use iCIMS's own dropdown (hidden `<select>`,
  visible `_icimsDropdown` proxy with a search box). Steps also carry "Finish Later" /
  "Save & Return Later" submit buttons before Next, which the handler never presses. Login
  and step 1's Next are behind hCaptcha: a showing puzzle returns `captcha`, the tab is
  brought forward with the puzzle in view, and the user solves it (a refresh clears the
  step). After the final Submit a blank page shows before the confirmation, so `moved`
  needs a page with fields and confirmations are read from every frame. The handler only
  presses buttons labelled Next / Continue / Submit / Update Profile / Log in (never Show
  More/Less, which add or delete entries), prefers plain "Submit" over "Submit & Print"
  (that one stops on a print-options page; its "return to iForms" link continues), and
  reads "Step X of Y" plus "(1/2)" sub-forms to tell `next` from the final submit. Some
  portals email a verification link before the profile ("Start Your Application" behind a
  `tracking.icims.com/f/` redirect). "Add More (Education)" etc. reveal a hidden
  `-2_` entry on the same page (no reload). Some portals rename the uploaded resume
  (`Resume<timestamp>.pdf`). An expired hCaptcha can leave Submit spinning with no
  puzzle: reload the page and refill (files first, then Add More, then the rest). Logins
  can time out (redirect to the jobs list) and a passkey prompt is dismissed with "Remind
  me later".
- Jobvite notes: an AngularJS page (`/job/<id>/apply`; the handler clicks the posting's
  own Apply, never "Apply with LinkedIn/Indeed"). Two steps so far: personal info and
  questions (native selects), then Voluntary Self Identification; the last step's button
  is "Send Application", which `next` refuses. Steps swap in place, so `moved` means the
  visible fields changed. Files go in through attachment buttons (resume "Select", "Add
  Cover Letter") whose menu holds a "File" input; the resume is parsed and pre-fills name,
  email, and phone, so upload it first and re-extract. Radio inputs are hidden behind
  drawn icons, so the handler clicks the option's label. Date boxes are native (plans can
  say "today"; Chrome may show them day-first). There's no Back button: to change an
  earlier step, reload the page and refill. Confirmation reads "Application Sent!".
- JazzHR notes: one page on `<company>.applytojob.com/apply/<code>/<slug>`; labels are
  `.resumator-label` divs inside `.resumator-field-wrapper` (no `<label for>`); "Location"
  is one label over Address/City/State/Postal boxes. The resume is a plain file input,
  sometimes behind an "Attach resume" link. The paste-resume and `resumator-xml-value`
  boxes are hidden and never filled. A reCAPTCHA checkbox is required: `submit` refuses
  until the user has ticked it. Problems can come as browser alerts, which `submit`
  captures as `errors`. A cookie banner sits over the bottom of the page. Confirmation
  reads "Application received / Thanks for applying".
- UKG notes: `recruiting.ultipro.com/<TENANT>/JobBoard/...`; "Apply now" goes to UKG's
  sign-in (`signin-us.ultipro.com`, page 1: email + password, Sign up), then "Almost
  there" (page 2: name, phone, Create account), then `OpportunityApply`. Accounts are per
  tenant, so `ukg_accounts.txt` lists host/tenant. Pages mix Knockout and web components
  (`ukg-input`, `ukg-button`) with shadow roots; a `ukg-input` host carries the same name as
  its inner input, so selectors are tag-qualified. Uploading the resume (label + file
  chooser; the input is hidden) opens a parse-review screen (contact, work, education,
  skills) that hides the questions until its "Save and continue" (a `next` step). Its
  boxes repeat per entry without ids, so keys are `<panel>:<data-automation>` (e.g.
  `Education 1:to-month-dropdown`). The parser makes mistakes (title "AI Intern, Amdocs"
  with no company, Jan as every month, junk skills such as the surname): fix them there;
  `action:Remove <skill>` drops a skill. Then the main page holds documents (each has a
  Document Type dropdown, keyed `FileNameN DocumentType`, default Resume, so set the cover
  letter's), Questions (radio groups), and a date picker (`ukg` picker, month/day/year
  boxes; it defaults to tomorrow). Submit can stop on "save these changes to your
  presence? Yes/No"; the handler answers Yes and keeps waiting. Confirmation: "Thank you!
  Your application was submitted" (`.../ApplicationSubmitted`).
- Oracle notes: `<pod>.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<SITE>/job/<id>`.
  "APPLY NOW" opens `/apply/email` (page 1: email only, no password; a code may be emailed,
  though Ralliant asked none). That page has a visible box labelled "honeypot", a bot trap
  the handler never extracts or fills. The form follows at `/apply/section/N`; Ralliant's
  is one page whose only button is SUBMIT. Widgets: pills (`button[role=radio]` in a
  `.input-row__control-container[data-qa=<question id>]`, key = data-qa), type-ahead
  dropdowns (`input[role=combobox]`, options are gridcells in the `aria-controls` list;
  the full list shows before the typed search returns, so the handler waits for a match;
  `{"pick": false}` keeps typed text, as for Address Line 1), check boxes and radios
  hidden behind labels, and file inputs for resume and cover letter. The phone box has
  only an aria-label (key "Phone Number"). Typing the ZIP and picking its suggestion fills
  city, state, and county. Notices ("Saved", "Saving job application info") are not
  errors. After Submit the tab goes to `/my-profile`: "Thank you for your job
  application", status "Application Received".
- PDF QA uses PyMuPDF (pip) instead of Poppler: page count, `get_text()` for wrapping and
  ATS checks, `get_pixmap(dpi=90)` for `preview.png`.
