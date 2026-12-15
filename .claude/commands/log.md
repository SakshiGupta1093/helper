---
description: Log an application the user submitted herself (Easy Apply, a CAPTCHA form, Handshake, ...)
argument-hint: <job URL or job_id> [where, date, resume file]
---

Log this application: $ARGUMENTS

The user submitted it herself (LinkedIn or Dice Easy Apply, a CAPTCHA form helper filled,
Handshake, a form she filled by hand). Record it in the tracker; never open or submit a form.
Follow `CLAUDE.md` and `profile/helper_decisions.md`. Notes stay in the local CSV; the only
Notion text is the `--need` line, which an Applied status clears. Scripts run as
`.venv\Scripts\python src\<script>.py`. Several applications in one message: do each one.

## 1. Find the job folder
- A job_id, or a URL that a `jobs/*/meta.json` already has as `url`, `final_url`, or
  `application_url` (grep for it; for a LinkedIn link, grep the numeric job id): use
  that folder. This is the usual case for postings helper prepared and handed over.
- Otherwise, with a URL: run `scrape.py "<url>"`. It saves LinkedIn and Dice links in one
  form (`linkedin.com/jobs/view/<id>/`). A closed posting is fine here (exit code 1, the
  folder is still made). Fix company, role, and location in `meta.json` as `/tailor` step 1
  does; if the page was blocked or behind a login, use what she said or ask.
- No URL: `scrape.py --manual --company "<Company>" --role "<Role>" [--location "..."]`.
  Ask for the company and role if she didn't give them.

## 2. Check the tracker
- Run `notion.py find --company "<Company>" --url "<url>"`.
- If the same role is already tracked under another job folder, use that folder instead
  of the new one (delete the new folder). A row with no folder (she added it in Notion by
  hand) and another URL: put its page id in the new `meta.json` as `notion_page_id`, so the
  row is updated, not duplicated. Get the id from `possible_duplicates` or ask her.
- Already Applied: say so and update only what she added (date, resume).

## 3. Resume
- If she says which file she used, use it. A path outside the project is fine: `notion.py`
  copies it into the job folder.
- Otherwise, if helper tailored a resume for this job (a PDF named
  `*_Resume_*.pdf` in the folder), use that.
- Otherwise ask her which file she used, or log it without a resume if she says so.

## 4. Record it
Run `notion.py upsert <job_id> --status applied --applied-date <today|YYYY-MM-DD>
[--resume <pdf>] [--applied-at <where>] --add-note "logged: submitted by her via <where>"`.
- `--applied-date`: the date she gives ("yesterday" is a date too); otherwise today.
- `--applied-at`: where she submitted it, if not the form's own platform. Options are
  keys in `profile/tracker.yaml` (`applied_at_values`): `linkedin` (LinkedIn Easy
  Apply), `handshake`, `nuworks`, `indeed`, `jobright`, `website`, `greenhouse`. Dice
  Easy Apply has no option of its own: use `website`. Never add Notion options.
- The Applied status clears the row's "what I need from you" note.

## 5. Tidy up
- If helper left this job's tab open for her, close it (`browser.py close <url text>`),
  and move the job to "Done since saved" in `tracker/resume_state/open_tabs.md`.
- Reply in one line per application: company, role, date, where, resume file.
