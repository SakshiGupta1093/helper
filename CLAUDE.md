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
    `*.oraclecloud.com/hcmUI/CandidateExperience/` URLs are `oracle`; `jobs.ashbyhq.com`
    URLs and careers pages with `?ashby_jid=` are `ashby`. LinkedIn job links (search,
    collection, tracking) are saved as `linkedin.com/jobs/view/<id>/`; Dice links lose
    their query.
  - `build_resume.py` compiles + QA (FAIL = must fix, WARN = layout hints; a wrapped skill
    row is only noted, since one page is what matters); private rules in
    `profile/qa_rules.yaml`.
  - `past_resumes.py` add/list for `profile/past_resumes/index.csv`. `build_resume.py
    --cover` builds cover letters.
  - `fill.py` open/extract/apply/check/next/submit/code/outcome/runs; per-platform handlers
    in `platforms/` (`greenhouse.py`, `icims.py`, `jobvite.py`, `jazzhr.py`, `ukg.py`, `oracle.py`, `workday.py`,
    `ashby.py`, `lever.py`). Plans are
    `jobs/<id>/plan_pageN.json`,
    one per step on multi-step forms (`next` presses a step's Next, never the final
    Submit). Never fills hidden fields; a `secret` answer types a creds.py secret into a
    password field only, never printed or saved. Submit refuses without `--approved` for a
    platform's first 3 runs (counts in `tracker/platform_runs.json`; `review_runs` there sets a
    smaller number per platform, and platforms the user cleared early are listed under
    `auto_ok`). A handler with `USER_SUBMITS` (Lever) never presses the final Submit: its
    `submit` checks the form and hands it over, and `outcome` reads the result. Accounts it creates
    are listed (no passwords) in `profile/<platform>_accounts.txt`.
  - `notion.py` check/find/upsert/sync against the tracker mapped in
    `profile/tracker.yaml`; CSV backup in `tracker/applications.csv`. `upsert
    --applied-at linkedin|handshake|...` records where she applied when it isn't the form's
    platform (kept in `meta.json`); a `--resume` outside the project is copied into the
    job folder. `set-status --page|--job <oa|interview|offer|rejected>` changes only the
    Status, moving a row forward or to Rejected (it refuses to move one back or to change an
    Offer/Rejected row without `--force`); `find --json` gives page ids for it.
  - `inbox.py` (Gmail INBOX, read-only; nothing is marked read): `code`/`link` print only a
    verification code or link. `scan` lists the job-application mail since the last `done`
    (`tracker/inbox_state.json`): application, assessment, and job-board senders, tracked
    companies, application words in the subject; alerts, newsletters, and sign-in codes left
    out. Mail with news wording (unfortunately, interview, assessment, offer...) comes with its
    first lines plus those sentences, the rest with 200 characters; `--signals-only` drops the
    rest and `--until` ends a date range (catch-up runs). `show <uid>` prints one mail, `done --uid` moves the start point.
  - `status_task.ps1` runs `claude -p "/status"` headless and appends its report to
    `tracker/status/STATUS_<date>.md`; `-Install` registers the Windows scheduled task
    (09:00 and 18:00, only while she is signed in, catches up after a missed time), `-Remove`
    deletes it.
  - `creds.py` (secrets), `doctor.py` (health check), `tools.py` (finds pdflatex),
    `setup_templates.py` (builds `templates/` from `resume_format.md`).
- `.claude/commands/tailor.md` is the `/tailor` workflow; `apply.md` is `/apply`; `log.md`
  is `/log` (records an application she submitted herself: Easy Apply, a CAPTCHA form);
  `status.md` is `/status` (reads her job mail and sets OA / Interview / Offer / Rejected).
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
- Phase 3 (tracker): Notion + CSV (`notion.py`), duplicate checks (`notion.py find`,
  `scrape.py` possible_duplicates), past-resume index, and `/log` (2026-12-14). `/log` was
  tested on a throwaway row (LinkedIn link, Applied At LinkedIn kept on later updates, an
  outside resume copied and uploaded, an unknown Applied At refused), then the row was
  archived. Committed and pushed.
- Phase 5, `/status` part (2026-12-24): `inbox.py scan/show/done`, `notion.py set-status`,
  `/status`, `status_task.ps1` (scheduled twice a day). The user added an "OA" Status option
  in Notion (it replaced "Followed-up"). First scheduled-style run (mail since 12-21) set 22 rows
  to Rejected; a catch-up from 12-01 ran the same day. Committed and pushed.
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
- Phase 4, UKG part: `platforms/ukg.py`. Review runs done (7 confirmed by 2026-12-14), so
  UKG runs now auto-submit. Committed and pushed.
- Phase 4, Oracle part: `platforms/oracle.py` (Oracle Recruiting Cloud Candidate
  Experience). Review runs done (12 confirmed by 2026-12-14), so Oracle runs now
  auto-submit. Committed and pushed.
- Phase 4, Ashby part: `platforms/ashby.py` (2026-12-14). Ashby forms were hand-filled 13
  times before. Tested on live forms without submitting: extract on 5 forms (Absci,
  Netic, Podium Automation, Hypercubic, Basecamp) and a closed posting; a full fill on
  Absci (files, location, Yes/No, two education entries, demographic groups), re-run
  safe. A Submit click with Ashby's request blocked showed the failure box. The user set
  Ashby to one review run (`review_runs: {"ashby": 1}`); that run (Aevius Labs) submitted
  and confirmed, so Ashby runs now auto-submit. Full-page screenshots scroll to the top
  first (a pinned header was painted over the form where the window was scrolled).
  Committed and pushed.
- Phase 4, Lever part: `platforms/lever.py` (2026-12-14). Extract tested on 6 live forms
  (Tahoe, Emerson Collective (60 fields: cards, references, work-authorization checkboxes),
  Zoox, Woven, HRL, Humble); a full fill on Zoox with test values (file, location pick, select,
  pronoun checkboxes, radios, textarea, EEO), re-run safe; `submit` hands over without
  clicking (button in view, nothing sent) and refuses while a required field is empty;
  `outcome` reads "not submitted yet". The user presses Submit on each, then `fill.py
  outcome` confirms it; first real run (Cirrus Logic, `jobs.eu.lever.co`, 34 fields) submitted
  and confirmed 2026-12-14. Committed and pushed.
- Phase 2b (Workday): `platforms/workday.py`. Built on Capital One (account,
  My Information, My Experience, Application Questions 1 of 2), which then proved
  ineligible (its form counts F-1 CPT/OPT as sponsorship), so nothing was submitted.
  Review runs 1-3 (T-Mobile, First Financial Bank, RaceTrac) submitted and confirmed, so
  Workday runs now auto-submit. Committed and pushed.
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
  (`Resume<timestamp>.pdf`). On a second application to the same portal the profile
  carries over with its files: the resume and attachment inputs are hidden until the
  visible "Replace Resume" / "Delete File" link is clicked (then re-extract and upload);
  replace an earlier posting's cover letter this way. The review form can leave
  employment month/day/state/country selects blank: fill them. An expired hCaptcha can leave Submit spinning with no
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
  Your application was submitted" (`.../ApplicationSubmitted`). A new account's first
  OpportunityApply page can look signed in while uploads silently do nothing (MarshBerry):
  reload, sign in, then upload. The sign-up page is the login URL with `/u/signup?`. A
  tenant keeps the profile from an earlier application (contact, work, education, skills);
  the next resume upload re-parses over it. With several postings from one tenant open,
  a tab only counts as this run's when its `opportunityId` matches (or it has none).
- Oracle notes: `<pod>.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<SITE>/job/<id>`.
  "APPLY NOW" opens `/apply/email` (page 1: email only, no password). A returning email
  gets a 6-digit code in six boxes (`pin-code-1..6`; `inbox.py code --sender oraclecloud`),
  then the form keeps the earlier application's profile and files: `action:REMOVE RESUME` /
  `action:REMOVE COVER LETTER` drop the old files before the new uploads ("Your resume was
  changed." is a notice). That page has a visible box labelled "honeypot", a bot trap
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
  application", status "Application Received". Some forms run over several sections
  (Ascension: 4) where a step can hold only pills or only "ADD EDUCATION" / "ADD
  EXPERIENCE" buttons (each entry opens inline; its own ADD button saves it), and a step
  can open with "Thank you for your interest", which is not a confirmation while a step is
  showing. A new email's Submit can ask for an emailed code (sender is the company, e.g.
  `inbox.py code --sender ascension`; then `fill.py code`). The site id in the URL can
  change on the way in (CX_1 -> CX_1004); keep `meta.json`'s URL on the tab's site.
- Workday notes: `<tenant>.wdN.myworkdayjobs.com/<lang>/<site>/job/<loc>/<slug>_<req>`.
  Apply -> "Apply Manually" (never Autofill / Use My Last Application / LinkedIn). Steps
  show in a progress bar; `next` presses Create Account / Sign In / Save and Continue, and
  the Review step's Submit is `submit`. Account step: Create Account emails an activation
  link, sometimes from the company's own address (`inbox.py link --sender capitalone`),
  sometimes from a Workday sender without the company name (Samsung, TransUnion:
  `--sender workday`; check the link's host). Sign-in before that shows "Verify your
  account" with a "Resend Account Verification" link. After opening the link the flow
  shows Create Account again, so plan `action:Sign In instead` +
  email + secret password. The account page's "beecatcher" box ("for robots only") is a
  bot trap, never filled. Input ids change per load, so keys are `formField-<name>` names,
  `<Entry N>:<name>` inside repeating entries ("Work Experience 2:startDate"). Widgets:
  list buttons (options in a popup at the end of the body), search lists with chips
  (`selectedItem`; Enter picks a search's only hit by itself; only an exact hit is taken,
  so plans use the catalog's wording, e.g. "Java (Programming Language)", "Microsoft
  Power BI", and a miss lists the hits; a list left open shows the previous search's hits
  until Enter; Ctrl+A doesn't select a search box's text, so it is cleared with fill("");
  a chip's DELETE_charm removes it), dates whose real inputs are 0x0 under "MM"/"YYYY" displays (click the display,
  then type; education dates are year-only), Add / Add Another (<section>) and trash
  Delete buttons per entry. A sticky footer covers the bottom of the window, so controls
  are scrolled to the middle before clicks. Uploading the resume on My Experience does
  not prefill anything (Capital One). Read each form's own notes (Capital One: "add only
  your most recent college", not both degrees). Later steps: Voluntary Disclosures
  (gender/race/veteran lists + terms checkbox), Self Identify (disability form: name, date,
  checkbox group), Review (read-only), then Submit; confirmation is a Candidate Home popup
  "Application Submitted". Sessions can time out on Save and Continue (tab returns to the
  sign-in page): sign in again; finished steps are kept, only the current one is refilled.
  An existing account (T-Mobile) signs in with the shared password.
- Ashby notes: `jobs.ashbyhq.com/<org>/<uuid>` is the Overview tab; `open` goes to
  `.../application`. A closed posting keeps its URL and shows "Job not found". Each question
  is a `[data-field-path]` block (key = that id; `_systemfield_*` for name, email, resume,
  location, EEOC, data-consent). Radio/checkbox ids carry a per-load prefix, so they are not
  keys. Required = `_required_` class on the question title; a consent box has no title (its
  question is the description, option "I agree"). There is no `<form>` element; the Yes/No
  buttons (`data-option`, chosen = `aria-pressed="true"`) are plain buttons. Location and
  School are type-ahead comboboxes whose list is the `aria-controls` listbox; School options
  hold name, country, and domain (one name can match schools in several countries).
  Typed text that was never picked looks the same in the box, so the handler always types
  and picks. Dates are react-datepicker boxes that take typed MM/DD/YYYY. The Resume field's
  upload shows a file chip with "Replace" and prefills nothing; the separate "Autofill from
  resume" box rewrites answers and is never used. Education entries
  (`ashby-application-form-input-education-entry`) each have a Delete; "+ Add Education"
  adds one. Ashby checks nothing in the browser: Submit asks reCAPTCHA Enterprise for an
  invisible token, then posts at once (empty required fields included), and problems come
  back in `.ashby-application-form-failure-container` ("We couldn't submit your
  application ..."). Success replaces the form with `.ashby-application-form-success-container`,
  worded by each company ("Your application was successfully submitted", Basecamp's long
  thank-you). Some forms ask for a word "so we know you're a human" (Podium Automation):
  `extract` flags it and `submit` needs `--approved`.
- Lever notes: `jobs.lever.co/<company>/<uuid>` is the posting; `open` goes to `.../apply`.
  One `form#application-form`; every control has a stable `name`, which is the key
  (`resume`, `name`, `email`, `phone`, `location`, `org`, `urls[LinkedIn]`, `pronouns`,
  `opportunityLocationId`, custom cards `cards[<card id>][fieldN]`, `eeo[gender|race|veteran|
  disability]`). A text box can share a name with a checkbox group (Pronouns' hidden
  "Custom" box: key `pronouns~text`). Questions sit in `.application-question` blocks;
  required = a `.required` star in `.application-label` or a `.required-field` box. Card
  questions are text, textarea, dropdown (`select`, School lists run to ~3,000 options),
  multiple-choice (radios), and multiple-select (checkboxes; a one-box "Check Here" or
  consent). The resume upload is read by Lever ("Analyzing resume...", then "Success!") and
  can fill name, email, and phone, so it goes first; the file name shows in capitals.
  Current location is a type-ahead box whose suggestions are `.dropdown-location` items
  ("Seattle, WA, USA"); picking one fills the hidden `selectedLocation`. EEO race can be a
  select or radios, and a disability answer reveals signature name/date boxes. Submit
  (`#btn-submit`, a plain button) runs a hidden hCaptcha: from helper's Chrome a click
  brought up a picture puzzle at once (Tahoe, 2026-12-14, with the request blocked), and a
  helper Submit on Humble (2026-12-11) failed with "There was an error verifying your
  application", so the user always presses Submit. Success goes to `.../thanks`
  ("Application submitted!").
- Sites with no handler yet (filled with the local helpers in `tracker/resume_state/helpers/`:
  `form_dump.py`, `form_fill.py` JSON steps, `form_submit.py`):
  - SAP SuccessFactors (`career8.successfactors.com/portalcareer`, e.g. Grainger): account =
    email, password, name, country, privacy Accept, then an emailed passcode ("Passcode for
    account verification is N"). One page of sections (Expand all sections). Ids are juic
    numbers that shift after re-renders (resume upload, Add, picks): re-dump before filling.
    Dropdowns: `[id="N:_selectButton"]` then a visible `li.sf-list-item` with the exact text
    (lists can open slowly; retry). Text `N:_txtFld`, textareas `N:_txtArea`, radios: click
    `N:_radiolabel`. Resume: the (+) `N:_attachIcon` reveals a file input; the upload parses
    jobs and schools into entries (check them; "Delete Row" removes extras). The profile
    carries over to the next posting on the same tenant. Confirmation: "Your application has
    been sent. Thank you!". Some tenants cap passwords at 18 characters (use
    `account_password_short`) and word the sign-up code as a "one-time password" (inbox.py
    reads it). Tenants on one host (`career5.successfactors.eu`) share Chrome's saved login,
    so an autofilled sign-in does not mean this tenant has an account. One tenant (Allianz)
    rejected the LaTeX PDFs as "active contents": an upload copy whose catalog keeps only
    /Type and /Pages, with the link annotations removed, went through. Dates are ui5
    date widgets (MM/DD/YYYY typed into the inner input). Never press Apply on a review run;
    "Save" keeps a draft.
  - SmartRecruiters (oneclick-ui, spl-* web components with open shadow roots): "I'm
    interested" -> page 1 -> Next -> `/screening` -> Submit -> `/success`. Options are
    `spl-dropdown-item > spl-truncate[title]`; State takes 2-letter codes; dates type as
    YYYY-MM-DD; Title/Company/Institution clear unless a suggestion is picked; the message box
    rejects ";". Expired postings show no apply button.
  - Tesla (`tesla.com/careers/search/job/apply/<req>`): 4 steps, no sign-in, no saved draft;
    the start-date box is read-only (pick it in the calendar); step 4's EEO checkbox enables
    only after its text box is scrolled to the end; an hCaptcha guards Submit. Submit from
    helper's Chrome returned "An error has occurred" twice, so Tesla forms go to the user.
- `inbox.py` tells "no mail from the sender" apart from "mail found, no code recognized".
- PDF QA uses PyMuPDF (pip) instead of Poppler: page count, `get_text()` for wrapping and
  ATS checks, `get_pixmap(dpi=90)` for `preview.png`.
