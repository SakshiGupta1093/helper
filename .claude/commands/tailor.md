---
description: Tailor a one-page resume for a job posting (no form filling)
argument-hint: <job URL, or the pasted job description>
---

Tailor a resume for: $ARGUMENTS

Follow `CLAUDE.md` and `profile/helper_decisions.md` (they override the spec). Work without
narrating each step. Stop only where a step says to.

## 1. Get the job description
- **URL:** run `.venv\Scripts\python src\scrape.py "<url>"`. Read the printed meta, then
  `jobs/<job_id>/jd.md`. Also read `jobs/<job_id>/page_text.txt`, since eligibility rules,
  locations, and pay ranges often sit outside the description.
  - If `company`, `role`, or `location` is wrong or missing, fix it in `meta.json`.
  - If the scrape failed or `warnings` say the page is blocked, empty, or behind a login,
    look at `posting.png` and stop: tell the user what you saw.
  - If `warnings` say the posting looks closed, delete that `jobs/<job_id>/` folder and
    stop: tell the user the job is no longer open.
- **Pasted text:** pick the company and role from it, run
  `.venv\Scripts\python src\scrape.py --manual --company "<Company>" --role "<Role>"`,
  then save the pasted text as `jobs/<job_id>/jd.md`.

## 2. Duplicates
Run `.venv\Scripts\python src\notion.py find --company "<Company>" --url "<url>"` and check
`possible_duplicates` in the meta. If the same role or req ID is already tracked, or a
posting rule (such as "apply once") would be broken, say what matched and ask whether to
continue.

## 3. Eligibility blockers (rule A2)
Check the full posting for: citizenship, security clearance, U.S. Person / ITAR / export
control, sponsorship restrictions, graduation-date windows, degree level, required years of
experience, on-site location. Judge each one against `profile/answers.yaml`
(work authorization, sponsorship, clearance, relocation, graduation) and the eligibility
section of `profile/helper_decisions.md`.
- Any blocker: list each one with the quoted line from the posting, and **stop until the
  user decides**.
- None: continue without asking.

## 4. Tailor (spec Section 7)
1. Read in full: `profile/resume_rules.md` (Part 2 wins over Part 1; ask if still unclear),
   `profile/master_resume.md` (the only content source; never add anything not in it),
   `profile/resume_format.md`, `profile/examples.md`.
2. Starting point: run `.venv\Scripts\python src\past_resumes.py list` and pick the most
   similar prior resume: same company first, then same track and similar role. Rows whose
   notes say "Partial" hold only the lower sections; take the preamble, header, and
   Education from `templates/resume_template.tex` and fill missing sections from
   `master_resume.md`. If nothing fits, start from `templates/resume_template.tex`.
   Newer rules beat anything an old resume did.
3. Read the JD as a recruiter for that exact role. Pick the track, the 3 to 5 most relevant
   projects, mirror the JD's exact terms, regroup the skill rows, decide Publications and
   the optional Work Experience role per the rules. Apply the "Open items" in
   `profile/helper_decisions.md`.
4. Write `jobs/<job_id>/<file>.tex`, named per `resume_format.md`. Never change the
   preamble, margins, or font size.

## 5. Build and QA (loop until clean)
Run `.venv\Scripts\python src\build_resume.py jobs\<job_id>\<file>.tex`.
- Fix every **FAIL**, then rebuild.
- Then handle every **WARN**: open `jobs/<job_id>/preview.png` and check uneven gaps
  between projects (C6), project headers or skill rows wrapping (C8), and bullets ending
  in a 1-2 word line. Fix by trimming or rewording (C7), never by layout changes.
- Edit with exact find-and-replace (the Edit tool), not by rewriting the whole file.
- If it still fails after about 6 rebuilds, stop and report what's stuck.

## 6. Summary for the user (5 to 8 lines)
Track picked; projects chosen and why; Publications in or out; JD keywords matched; gaps
left out; any WARN you chose to keep; the PDF path. Then ask: **"OK to use this resume?"**
Accept `ok` or edits. Apply edits, rebuild, and show the summary again.

## 7. On ok
- Save it for reuse: `.venv\Scripts\python src\past_resumes.py add jobs\<job_id>\<file>.tex
  --company "<Company>" --role "<Role>" --track <SWE|ML|Data|Systems|Other>`.
- If the user's edits sound like a standing rule, ask whether to add it to
  `profile/resume_rules.md`.
