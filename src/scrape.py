"""Save a job posting into jobs/<job_id>/.

    .venv\\Scripts\\python src\\scrape.py <url>
    .venv\\Scripts\\python src\\scrape.py --manual --company "Acme" --role "Data Science Intern"
                                        [--location "Seattle, WA"] [--url <url>]

URL mode opens the posting in helper's Chrome window and writes:
    jd.md          the job description (Markdown)
    meta.json      company, role, location, platform, job ID, salary, warnings, duplicates
    page_text.txt  all visible text on the page (eligibility details often sit outside the JD)
    posting.png    screenshot of the posting
Manual mode (for a pasted JD) creates the folder and meta.json only; jd.md is written by Claude.

Prints meta.json. Exit code 0 = saved, 1 = failed or looks empty (see "warnings").
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import time
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "jobs"
INDEX = ROOT / "profile" / "past_resumes" / "index.csv"

PLATFORMS = [
    # gh_jid is Greenhouse's job id: company career sites that link it embed a Greenhouse
    # form, sometimes one page further on (fill.py clicks "Apply" to reach it).
    ("greenhouse", r"greenhouse\.io|[?&]gh_jid=\d"),
    ("workday", r"myworkdayjobs\.com|myworkdaysite\.com|\.workday\.com"),
    # icims=1 marks a company careers site (e.g. Jibe) whose Apply goes to an iCIMS portal.
    ("icims", r"icims\.com|[?&]icims=1\b"),
    ("jobvite", r"jobvite\.com"),
    ("jazzhr", r"applytojob\.com"),
    ("ukg", r"recruiting\d*\.ultipro\.com|\.ukg\.(com|net)/"),
    ("oracle", r"\.oraclecloud\.com/hcmUI/CandidateExperience/"),
    ("lever", r"lever\.co"),
    # ashby_jid marks a company careers page that embeds an Ashby form (an iframe from
    # jobs.ashbyhq.com).
    ("ashby", r"ashbyhq\.com|[?&]ashby_jid="),
    ("linkedin", r"linkedin\.com"),
]

DESCRIPTION_SELECTORS = {
    "greenhouse": [".job__description", "#content", "#app_body", ".job-post"],
    "workday": ['[data-automation-id="jobPostingDescription"]'],
    "lever": [".section-wrapper.page-full-width", ".posting-page", ".content"],
    "ashby": ['[class*="descriptionText"]', "main"],
    "icims": [".iCIMS_JobContent", "#jobDescription", ".iCIMS_InfoMsg_Job"],
    "linkedin": [".show-more-less-html__markup", ".jobs-description__content", ".description__text"],
    "generic": ['[class*="job-description"]', '[id*="job-description"]', '[class*="jobDescription"]',
                '[id*="jobDescription"]', "article", "main"],
}
TITLE_SELECTORS = ['[data-automation-id="jobPostingHeader"]', ".posting-headline h2", "h1"]
LOCATION_SELECTORS = ['[data-automation-id="locations"]', ".job__location", ".location",
                      ".posting-categories .location", '[class*="location"]']
BLOCK_SIGNS = ("access denied", "verify you are human", "unusual traffic", "captcha", "are you a robot")
CLOSED_SIGNS = ("no longer accepting applications", "no longer available", "position has been filled",
                "job you are looking for", "job has expired", "posting has closed", "job is closed",
                "page you are looking for doesn't exist", "job you requested was not found")
CLOSED_WARNING = "posting looks closed"
# Words that mark real job-description text vs. an application form.
JD_WORDS = ("responsibilit", "qualification", "requirement", "you will", "you'll", "about the role",
            "about you", "what we", "experience with", "preferred", "minimum", "benefits",
            "we are looking", "impact", "skills")
FORM_WORDS = ("first name", "last name", "resume/cv", "attach", "required field", "submit application",
              "enter manually", "locate me", "upload")
APPLICATION_FRAME = re.compile(r"job_app|/apply\b|/application", re.I)
ICIMS_JOB_LINKS_JS = r"""() => [...document.querySelectorAll('a[href]')].map(a => a.href)
    .filter(h => /\.icims\.com\/jobs\/\d+/i.test(h))"""


def icims_apply_link(links: list[str]) -> tuple[str | None, str | None]:
    """A careers page that links to exactly one iCIMS job: (apply URL, iCIMS job id). Links
    to several different jobs (a list page) give nothing."""
    ids = {m.group(1) for h in links if (m := re.search(r"/jobs/(\d+)", h))}
    if len(ids) != 1:
        return None, None
    return next((h for h in links if "/login" in h), links[0]), ids.pop()
LOCATION_LINE = re.compile(
    r"^(?:(?:[A-Z][A-Za-z.'\- ]+, (?:[A-Z]{2}|[A-Z][a-z]+(?: [A-Z][a-z]+)*)(?:, [A-Z][A-Za-z ]+)?|Remote[^\n]{0,30})"
    r"(?:\s*[;|/]\s*|\s+or\s+|\s*$))+$")
SALARY = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?\s?[kK]?\s*(?:-|–|—|to)\s*\$?\s?\d[\d,]*(?:\.\d+)?\s?[kK]?"
                    r"(?:\s*(?:USD|per\s+\w+|/\s?\w+|an hour|a year|hourly|annually))?")


# ---------------------------------------------------------------- helpers

def slugify(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s[:maxlen].rstrip("_") or "unknown"


def detect_platform(*urls: str) -> str:
    for url in urls:
        for name, pattern in PLATFORMS:
            if url and re.search(pattern, url, re.I):
                return name
    return "generic"


def canonical_url(url: str) -> str:
    """One address per posting, so duplicate checks match: LinkedIn search and collection
    links (?currentJobId=N) and links with tracking parameters become
    linkedin.com/jobs/view/N/; Dice job links lose their query."""
    u = urlparse(url)
    host = u.netloc.lower()
    if host.endswith("linkedin.com"):
        m = re.search(r"/jobs/view/(?:[^/]*-)?(\d{6,})", u.path)
        jid = (parse_qs(u.query).get("currentJobId") or [None])[0] or (m.group(1) if m else None)
        if jid and jid.isdigit():
            return f"https://www.linkedin.com/jobs/view/{jid}/"
    if host.endswith("dice.com") and "/job-detail/" in u.path:
        return f"https://www.dice.com{u.path}"
    return url


def redirected_away(url: str, final_url: str) -> bool:
    """True when the posting link bounced to the job list or an error page (usually a closed job)."""
    a, b = urlparse(url), urlparse(final_url)
    if "error=" in b.query:
        return True
    pa, pb = a.path.rstrip("/"), b.path.rstrip("/")
    return a.netloc == b.netloc and pa != pb and pa.startswith(pb)


def company_from_url(url: str, platform: str) -> str | None:
    u = urlparse(url)
    host, parts = u.netloc.lower(), [p for p in u.path.split("/") if p]
    q = parse_qs(u.query)
    if platform == "greenhouse":
        if "for" in q:
            return q["for"][0]
        # Only Greenhouse's own hosts put the board name in the path; a company career
        # site with ?gh_jid= has paths like /careers/job/.
        if "greenhouse.io" in host and parts and parts[0] not in ("embed", "jobs"):
            return parts[0]
    elif platform == "workday":
        return host.split(".")[0]
    elif platform in ("lever", "jobvite") and parts:
        return parts[0]
    elif platform == "ashby":
        if "ashbyhq.com" in host:
            return parts[0] if parts else None
        return company_from_url(url, "generic")  # a careers page with ?ashby_jid=
    elif platform == "jazzhr":
        return host.split(".")[0]
    elif platform == "ukg" and parts:
        return parts[0]
    elif platform == "oracle":
        return None  # the host is a pod code (e.g. "ibwujb"); the page names the company
    elif platform == "icims":
        return re.sub(r"^(careers|jobs|uscareers|external)-", "", host.split(".")[0])
    elif platform == "generic":
        bits = [b for b in host.split(".") if b not in ("www", "careers", "jobs", "apply", "com", "org", "io", "co", "net")]
        return bits[0] if bits else None
    return None


def job_id_from_url(url: str, platform: str) -> str | None:
    u = urlparse(url)
    q = parse_qs(u.query)
    for key in ("gh_jid", "ashby_jid", "token", "jobId", "job_id", "jid"):
        if key in q:
            return q[key][0]
    patterns = {
        "greenhouse": r"/jobs/(\d+)",
        "workday": r"_((?:JR|R|REQ)?-?\d{3,}[\w-]*)$",
        "icims": r"/jobs/(\d+)",
        "jobvite": r"/job/([A-Za-z0-9]+)",
        "jazzhr": r"/apply/([A-Za-z0-9]+)",
        "oracle": r"/job/(\d+)",
        "lever": r"/([0-9a-f-]{36})",
        "ashby": r"/([0-9a-f-]{36})",
        "linkedin": r"/view/(?:[^/]*-)?(\d{6,})",
    }
    m = re.search(patterns.get(platform, r"(\d{5,})"), u.path)
    return m.group(1) if m else None


def jd_score(text: str) -> float:
    low = text.lower()
    kw = sum(w in low for w in JD_WORDS)
    form = sum(w in low for w in FORM_WORDS)
    return kw * 1000 - form * 1500 + min(len(text), 15000) / 20


def company_from_title(title: str, role: str | None) -> str | None:
    for sep in (" - ", " | ", " at ", " – "):
        if sep in title:
            parts = [p.strip() for p in title.split(sep) if p.strip()]
            candidates = [p for p in parts if not role or p.lower() != role.lower()]
            if candidates and len(candidates[-1]) < 40 and "career" not in candidates[-1].lower():
                return candidates[-1]
    return None


def guess_location(page_text: str) -> str | None:
    for line in page_text.splitlines()[:80]:
        line = line.strip()
        if 4 < len(line) < 120 and LOCATION_LINE.match(line):
            return line
    return None


def guess_salary(page_text: str) -> str | None:
    m = SALARY.search(page_text)
    return m.group(0).strip() if m else None


LEGAL_SUFFIX = re.compile(r"[,\s]+(inc\.?|llc|l\.l\.c\.|ltd\.?|limited|corp\.?|corporation|co\.|gmbh|plc|s\.a\.)$", re.I)


def brand_name(legal: str, ats_name: str | None) -> str:
    """'AM01 NVIDIA Armenia LLC' + tenant 'nvidia' -> 'NVIDIA'; 'Databricks, Inc.' -> 'Databricks'."""
    if ats_name:
        m = re.search(r"\b" + re.escape(ats_name.replace("-", " ").replace("_", " ")) + r"\b", legal, re.I)
        if m:
            return m.group(0)
    return LEGAL_SUFFIX.sub("", legal).strip()


def pretty_company(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.replace("-", " ").replace("_", " ").strip()
    return raw.title() if raw.islower() else raw


class _Markdown(HTMLParser):
    """Small HTML -> Markdown converter (headings, paragraphs, lists, bold)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.depth = 0
        self.skip = 0

    def _nl(self, n: int) -> None:
        self.out.append("\n" * n)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag == "br":
            self._nl(1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._nl(2)
            self.out.append("#" * min(int(tag[1]) + 1, 4) + " ")
        elif tag in ("ul", "ol"):
            self.depth += 1
            self._nl(1)
        elif tag == "li":
            self._nl(1)
            self.out.append("  " * max(self.depth - 1, 0) + "- ")
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("p", "div", "section", "tr", "table"):
            self._nl(2 if tag == "p" else 1)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("ul", "ol"):
            self.depth = max(0, self.depth - 1)
            self._nl(1)
        elif tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            self._nl(2)
        elif tag in ("div", "li", "tr", "section"):
            self._nl(1)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        t = "".join(self.out)
        t = re.sub(r"\*\*(\s*)(.*?)(\s*)\*\*", lambda m: f"{m.group(1)}**{m.group(2)}**{m.group(3)}" if m.group(2).strip() else m.group(1) + m.group(3), t)
        lines = [ln.rstrip() for ln in t.splitlines()]
        lines = [ln for ln in lines if ln.strip() not in ("-", "**", "#", "##", "###")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def html_to_markdown(fragment: str) -> str:
    if "&lt;" in fragment and "<p" not in fragment.lower():
        fragment = html.unescape(fragment)
    parser = _Markdown()
    parser.feed(fragment)
    return parser.text()


def find_job_posting(blobs: list[str]) -> dict | None:
    def walk(node):
        if isinstance(node, list):
            for item in node:
                yield from walk(item)
        elif isinstance(node, dict):
            yield node
            for key in ("@graph", "mainEntity"):
                if key in node:
                    yield from walk(node[key])

    for blob in blobs:
        try:
            data = json.loads(blob)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in walk(data):
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if "JobPosting" in types:
                return node
    return None


def ld_location(post: dict) -> str | None:
    locs = post.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    out = []
    for loc in locs:
        addr = loc.get("address", {}) if isinstance(loc, dict) else {}
        if isinstance(addr, str):
            out.append(addr)
            continue
        country = addr.get("addressCountry")
        country = country.get("name") if isinstance(country, dict) else country
        bits = [addr.get("addressLocality"), addr.get("addressRegion"), country]
        text = ", ".join(b for b in bits if b)
        if text:
            out.append(text)
    if str(post.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        out.append("Remote")
    return "; ".join(dict.fromkeys(out)) or None


def ld_salary(post: dict) -> str | None:
    sal = post.get("baseSalary")
    if not isinstance(sal, dict):
        return None
    cur = sal.get("currency", "")
    val = sal.get("value")
    if isinstance(val, dict):
        lo, hi, unit = val.get("minValue"), val.get("maxValue"), val.get("unitText", "")
        amount = f"{lo}-{hi}" if lo and hi else str(val.get("value") or lo or hi or "")
    else:
        amount, unit = str(val or ""), sal.get("unitText", "")
    return " ".join(x for x in (cur, amount, f"per {unit.lower()}" if unit else "") if x).strip() or None


def ld_identifier(post: dict) -> str | None:
    """The posting's req ID. Labels with spaces (e.g. 'Evergreen - Data Science...') are not IDs."""
    ident = post.get("identifier")
    value = ident.get("value") if isinstance(ident, dict) else ident
    value = str(value).strip() if value else ""
    return value if value and " " not in value else None


def possible_duplicates(company: str, role: str, url: str, job_id: str) -> list[str]:
    found = []
    cslug, rslug = slugify(company), slugify(role)
    if JOBS.exists():
        for meta_path in JOBS.glob("*/meta.json"):
            if meta_path.parent.name == job_id:
                continue
            try:
                m = json.loads(meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            same_url = url and m.get("url") == url
            same_role = slugify(m.get("company", "")) == cslug and slugify(m.get("role", "")) == rslug
            if same_url or same_role:
                found.append(f"jobs/{meta_path.parent.name}" + (" (same URL)" if same_url else " (same company + role)"))
    if INDEX.exists():
        with open(INDEX, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if slugify(row.get("company", "")) == cslug:
                    found.append(f"past resume for {row.get('company')}: {row.get('role')} ({row.get('date')})")
    return found


def make_job_dir(company: str, role: str, url: str | None) -> tuple[str, Path]:
    base = f"{slugify(company, 30)}_{slugify(role)}_{date.today():%Y%m%d}"
    job_id, n = base, 2
    while (JOBS / job_id).exists():
        meta = JOBS / job_id / "meta.json"
        if url and meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("url") == url:
            break  # re-scrape of the same posting: reuse the folder
        job_id, n = f"{base}_{n}", n + 1
    path = JOBS / job_id
    path.mkdir(parents=True, exist_ok=True)
    return job_id, path


# ---------------------------------------------------------------- scraping

def scrape(url: str) -> dict:
    import browser

    warnings: list[str] = []
    # If this posting was scraped before, its tab may sit at the redirected address.
    known = {url}
    for meta_path in JOBS.glob("*/meta.json") if JOBS.exists() else []:
        try:
            m = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if m.get("url") == url and m.get("final_url"):
            known.add(m["final_url"])
    with browser.attach() as ctx:
        page = next((p for p in ctx.pages if p.url in known), None) or ctx.new_page()
        if page.url not in known:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:  # noqa: BLE001  (busy pages never go fully idle)
            pass
        platform = detect_platform(page.url, url, *[f.url for f in page.frames])
        if platform == "workday":
            try:
                page.wait_for_selector(DESCRIPTION_SELECTORS["workday"][0], timeout=15000)
            except Exception:  # noqa: BLE001
                warnings.append("Workday description section didn't appear")
        time.sleep(1.5)  # let late scripts render

        # A company careers site whose Apply button goes to an iCIMS portal.
        try:
            application_url, icims_id = icims_apply_link(page.main_frame.evaluate(ICIMS_JOB_LINKS_JS))
        except Exception:  # noqa: BLE001
            application_url, icims_id = None, None
        if application_url and platform in ("generic", "icims"):
            platform = "icims"

        frames = [f for f in page.frames if f.url and not f.url.startswith("about:")]
        # Application-form frames (e.g. Greenhouse's embedded job_app) never hold the JD.
        content_frames = [f for f in frames if not APPLICATION_FRAME.search(f.url)] or frames
        blobs, texts = [], []
        for f in frames:
            try:
                blobs += f.evaluate("() => Array.from(document.querySelectorAll('script[type=\"application/ld+json\"]')).map(s => s.textContent)")
                texts.append(f.evaluate("() => document.body ? document.body.innerText : ''"))
            except Exception:  # noqa: BLE001  (cross-origin or detached frames)
                continue
        post = find_job_posting(blobs) or {}

        # Collect candidate descriptions and keep the one that reads most like a JD.
        candidates: list[tuple[float, str, str]] = []
        if post.get("description"):
            md = html_to_markdown(post["description"])
            candidates.append((jd_score(md) + 2000, md, "structured data (JSON-LD)"))
        for sel in DESCRIPTION_SELECTORS.get(platform, []) + DESCRIPTION_SELECTORS["generic"]:
            for f in content_frames:
                try:
                    el = f.query_selector(sel)
                    text = el.inner_text().strip() if el else ""
                except Exception:  # noqa: BLE001
                    text = ""
                if len(text) >= 300:
                    candidates.append((jd_score(text), text + "\n", f"page section {sel}"))
        jd, jd_source = "", ""
        if candidates:
            _, jd, jd_source = max(candidates, key=lambda c: c[0])

        def first_text(selectors: list[str]) -> str | None:
            for sel in selectors:
                for f in content_frames:
                    try:
                        el = f.query_selector(sel)
                        t = el.inner_text().strip() if el else ""
                    except Exception:  # noqa: BLE001
                        t = ""
                    if t and len(t) < 200:
                        return t.splitlines()[0].strip()
            return None

        # JSON-LD titles can carry HTML entities ("Analytics &amp; Cost Reporting").
        role = html.unescape(post.get("title") or first_text(TITLE_SELECTORS) or page.title()).strip()
        org = post.get("hiringOrganization")
        page_text = "\n\n".join(t for t in texts if t)
        # Company: structured data, then an ATS link (most reliable), then the page title,
        # then the website's own domain.
        ats_urls = [u for u in [page.url, url, application_url, *[f.url for f in frames]]
                    if u and detect_platform(u) != "generic"]
        ats_name = next((c for u in ats_urls if (c := company_from_url(u, detect_platform(u)))), None)
        company_legal = ((org.get("name") if isinstance(org, dict) else org) or "").strip() or None
        company = (brand_name(company_legal, ats_name) if company_legal else None) \
            or pretty_company(ats_name) \
            or company_from_title(page.title(), role) \
            or pretty_company(company_from_url(page.url, "generic"))
        location = ld_location(post) or first_text(LOCATION_SELECTORS) or guess_location(page_text)
        final_url = page.url
        title = page.title()
        gh_frame = next((f.url for f in frames if "greenhouse" in f.url), None) if platform == "greenhouse" else None

        job_id, folder = make_job_dir(company or "unknown", role or "unknown", url)
        try:
            page.screenshot(path=str(folder / "posting.png"))
        except Exception:  # noqa: BLE001
            warnings.append("screenshot failed")

    low = page_text.lower()
    if redirected_away(url, final_url):
        warnings.append(f"{CLOSED_WARNING}: the link redirected to {final_url}")
    elif any(s in low[:2000] for s in CLOSED_SIGNS):
        warnings.append(f"{CLOSED_WARNING}: the page says it is no longer open")
    if len(page_text) < 300 or any(s in low[:3000] for s in BLOCK_SIGNS):
        warnings.append("page looks blocked, empty, or behind a login; check posting.png")
    if len(jd) < 300:
        warnings.append("job description is short or missing; check page_text.txt")
    if not company:
        warnings.append("company not found")

    meta = {
        "job_id": job_id,
        "url": url,
        "final_url": final_url,
        "page_title": title,
        "platform": platform,
        "embedded_form_url": gh_frame if gh_frame and gh_frame != final_url else None,
        "application_url": application_url if application_url and application_url != final_url else None,
        "company": company,
        "company_legal": company_legal if company_legal and company_legal != company else None,
        "role": role,
        "location": location,
        # The iCIMS job id comes first for iCIMS: fill.py finds the run's tab by it.
        "job_req_id": (icims_id if platform == "icims" else None) or ld_identifier(post)
                      or job_id_from_url(final_url, platform) or job_id_from_url(url, platform),
        "salary": ld_salary(post) or guess_salary(page_text),
        "employment_type": post.get("employmentType"),
        "date_posted": post.get("datePosted"),
        "valid_through": post.get("validThrough"),
        "jd_source": jd_source or "none",
        "jd_chars": len(jd),
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
        "warnings": warnings,
        "possible_duplicates": possible_duplicates(company or "", role or "", url, job_id),
    }
    (folder / "jd.md").write_text(f"# {role}\n\n**{company}**  |  {location or 'location not listed'}\n\n{jd}", encoding="utf-8")
    (folder / "page_text.txt").write_text(page_text, encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def manual(company: str, role: str, location: str | None, url: str | None) -> dict:
    job_id, folder = make_job_dir(company, role, url)
    meta = {
        "job_id": job_id, "url": url, "platform": detect_platform(url) if url else "manual",
        "company": company, "role": role, "location": location,
        "jd_source": "pasted", "scraped_at": datetime.now().isoformat(timespec="seconds"),
        "warnings": [], "possible_duplicates": possible_duplicates(company, role, url or "", job_id),
    }
    (folder / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    p = argparse.ArgumentParser(description="Save a job posting into jobs/<job_id>/.")
    p.add_argument("url", nargs="?")
    p.add_argument("--manual", action="store_true", help="create the folder for a pasted JD")
    p.add_argument("--company")
    p.add_argument("--role")
    p.add_argument("--location")
    a = p.parse_args()
    if a.url:
        a.url = canonical_url(a.url)

    if a.manual:
        if not (a.company and a.role):
            p.error("--manual needs --company and --role")
        meta = manual(a.company, a.role, a.location, a.url)
    elif a.url:
        try:
            meta = scrape(a.url)
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, indent=2))
            return 1
    else:
        p.error("give a URL, or --manual with --company and --role")
    print(json.dumps(meta, indent=2))
    warnings = meta.get("warnings") or []
    if any(w.startswith(CLOSED_WARNING) for w in warnings):
        return 1
    return 1 if warnings and a.url and meta.get("jd_chars", 0) < 300 else 0


if __name__ == "__main__":
    sys.exit(main())
