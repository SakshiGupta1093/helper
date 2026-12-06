# helper

A local job-application assistant for Windows, driven by Claude Code. You give it a job
link; it tailors a one-page LaTeX resume, fills the application form in a visible Chrome
window, tracks the application in Notion, and handles email verification codes.

Claude Code does the thinking (tailoring, deciding answers). The Python scripts here only
do mechanical work, and none of them call an LLM API.

> Status: `/tailor` and `/apply` work on Greenhouse (embedded or hosted forms), iCIMS
> (multi-step, with account creation), and Jobvite. JazzHR, UKG (UltiPro), and
> Oracle Cloud are in testing. Workday and other sites arrive in later phases.

## Setup

All commands are PowerShell, run from the project folder.

### 1. LaTeX (MiKTeX)

```powershell
winget install --id MiKTeX.MiKTeX -e
```

Close and reopen PowerShell (and VS Code) so the new PATH loads, then turn on automatic
package installs and update the package list:

```powershell
initexmf --set-config-value="[MPM]AutoInstall=1"
miktex packages update
pdflatex --version
```

If `miktex packages update` isn't recognized, open **MiKTeX Console** from the Start menu
and click **Check for updates**, then **Update now**.

### 2. Python environment

Needs Python 3.11 and Google Chrome. Playwright attaches to your installed Chrome, so
`playwright install` isn't needed. PDF checks (page count, text extraction, PNG
preview) use the PyMuPDF package, so no Poppler install is needed either.

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 3. Profile files and templates

Put your private files in `profile/` (gitignored): `resume_rules.md`,
`master_resume.md`, `resume_format.md`, `examples.md`, `answers.yaml`. Then build the
LaTeX templates and turn on the commit safety check:

```powershell
.venv\Scripts\python src\setup_templates.py
git config core.hooksPath .githooks
```

### 4. Secrets

Secrets live in Windows Credential Manager, never in files. `creds.py` prompts for each
value without showing it. Don't paste secrets into the Claude Code chat.

**Notion token**

1. Go to `notion.so/profile/integrations` and click **New integration**. Name it
   `helper`, pick the workspace your tracker is in, set the type to **Internal**, and
   save. You must own that workspace.
2. On the **Configuration** tab, turn on **Read content**, **Update content**, and
   **Insert content**, and choose **No user information**. Save.
3. Open your tracker as a full page, click **•••** (top right) → **Connections**, search
   for `helper`, and confirm.
4. Copy the tracker's link (**Share → Copy link**) and give it to Claude Code. The link
   alone can't access anything.
5. Back on the Configuration tab, click **Show** on the Internal Integration Secret
   (starts with `ntn_`), copy it, and run:

   ```powershell
   .venv\Scripts\python src\creds.py set notion_token
   ```

**Gmail app password** (for verification codes)

1. Turn on 2-Step Verification at `myaccount.google.com/signinoptions/twosv`.
2. Go to `myaccount.google.com/apppasswords`, name it `helper`, and click **Create**.
   Copy the 16-character password (Google shows it once) and run:

   ```powershell
   .venv\Scripts\python src\creds.py set gmail_app_password
   ```

   Gmail has no IMAP on/off setting anymore, so nothing else needs turning on. You can
   revoke the app password on that same page at any time.

**Job-site account password**

```powershell
.venv\Scripts\python src\creds.py set account_password
```

See what's saved (values are never shown):

```powershell
.venv\Scripts\python src\creds.py check
```

### 5. Check everything

```powershell
.venv\Scripts\python src\doctor.py
```

## Usage

In Claude Code, from this folder:

```text
/tailor <job URL>            scrape the posting, check eligibility, build a tailored resume
/tailor <pasted description> same, from text you paste
/apply <job URL>             all of the above, then fill the form, submit, and track it
```

`/apply` checks your tracker for duplicates, tailors the resume, fills every field from
`profile/answers.yaml`, uploads the PDF, and submits. The first 3 runs on each platform
stop for your OK on the resume and again before submit; after that it submits on its
own. It stops for CAPTCHAs, sign-ins, questions your files can't answer, and anything
unexpected. Emailed security codes are read from Gmail automatically.

The first time a site needs a login, sign in once in the helper Chrome window; the
`browser_profile/` folder keeps you signed in. Sites that need an account (iCIMS, UKG) get one
made with your email and the saved `account_password`; the password is filled from
Windows Credential Manager and never written to a file. The companies are listed in
`profile/<platform>_accounts.txt`.

When a CAPTCHA appears, helper brings its tab to the front with the puzzle in view.
Solve it in the helper Chrome window (a separate window from your everyday Chrome) and
don't refresh the page, since that clears the step.

The scripts behind it can also run on their own:

```powershell
.venv\Scripts\python src\browser.py start                 # open helper's Chrome window
.venv\Scripts\python src\scrape.py "<job URL>"            # save a posting into jobs\<job_id>\
.venv\Scripts\python src\build_resume.py jobs\<job_id>\<file>.tex   # compile + QA report
.venv\Scripts\python src\past_resumes.py list             # resumes available to start from
.venv\Scripts\python src\fill.py extract <job_id>         # list the form's fields
.venv\Scripts\python src\fill.py next <job_id> --page N   # multi-step forms: go to the next step
.venv\Scripts\python src\fill.py outcome <job_id>         # check for a confirmation (clicks nothing)
.venv\Scripts\python src\fill.py runs                     # submitted runs per platform
.venv\Scripts\python src\notion.py check                  # tracker connection and columns
.venv\Scripts\python src\notion.py find --company "Acme"  # what's already tracked
.venv\Scripts\python src\notion.py sync                   # push rows saved while offline
.venv\Scripts\python src\inbox.py check                   # Gmail connection (read-only)
```

`build_resume.py` reads optional private rules from `profile/qa_rules.yaml`
(`required_text`, `forbidden_sections`, `published_papers`, `max_gap_spread_pt`).
`notion.py` maps onto your tracker through `profile/tracker.yaml` (database id, column
names, status and "Applied At" values), and keeps a backup in `tracker/applications.csv`.

## Privacy

This repo is public. `profile/`, `jobs/`, `templates/`, `tracker/`, and
`browser_profile/` are gitignored, and the pre-commit hook blocks any commit that
contains a saved secret, your contact details, or files from those folders.
