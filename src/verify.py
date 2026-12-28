"""Check that a job link leads to a real, open job, and complete the details that the list did not show."""
import json
import re
from datetime import date
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup

from src.company_boards import in_israel
from src.filters import job_id
from src.pages import job_links, read_page
from src.web import fetch, fetch_json, is_blocked, job_posting, normalize, strip_html

CLOSED = re.compile(
    r"no longer (accepting|available|open|active)|(position|job|role|posting) (has been|is|was) (filled|closed|removed)|"
    r"(job|page|position) (was )?not found|couldn.t find (this|that|the) (job|page)|המשרה (אינה|לא) (פעילה|קיימת|רלוונטית)|המשרה אוישה|עמוד לא קיים", re.I)
# These sites keep closed ads online, and only open ones carry structured data
NEEDS_POSTING = ("jobs.secrettelaviv.com",)
# Where a page shows text that its structured data lacks, such as the requirements, which name the languages
MORE_TEXT = {"www.jobmaster.co.il": ".articleJob .jobDescription", "www.drushim.co.il": "[class*=__requirementsSlot]", "www.janglo.net": ".pureContent"}


def check_page(url, title):
    """Check one page.

    Several job sites answer 200 for a job that does not exist and show a blank or general page,
    so the final address must still hold the job id and the page must hold the title.

    Returns:
        (check, posting): check is "ok", "bad", or "unknown" when the site could not be read now.
        posting is the structured data of the page, or an empty dict.
    """
    marked = "#:~:text=" in url  # a job on an employer's general careers page
    try:
        response = fetch(url.split("#:~:text=")[0])
    except requests.RequestException:
        return "unknown", {}
    if response.status_code in (404, 410):
        return "bad", {}
    if response.status_code != 200 or is_blocked(response.text):
        return "unknown", {}
    visible = strip_html(response.text)
    if normalize(title) not in normalize(visible) and normalize(title) not in normalize(response.text):
        return "bad", {}
    if marked:
        return "ok", {}
    if unquote(job_id(url)) not in unquote(response.url) or CLOSED.search(visible):
        return "bad", {}
    posting = job_posting(response.text)
    if urlparse(url).netloc in MORE_TEXT:
        more = BeautifulSoup(response.text, "html.parser").select_one(MORE_TEXT[urlparse(url).netloc])
        posting = dict(posting, description=f"{posting.get('description') or ''} {more or ''}")
    if urlparse(url).netloc in NEEDS_POSTING and not posting:
        return "bad", {}
    return "ok", posting


def check_workday(url, title):
    """Check a Workday job through its data address, since the page itself is drawn by JavaScript. Returns the same as check_page."""
    parts = urlparse(url)
    site, path = parts.path.strip("/").split("/", 1)
    try:
        response = fetch(f"https://{parts.netloc}/wday/cxs/{parts.netloc.split('.')[0]}/{site}/{path}")
    except requests.RequestException:
        return "unknown", {}
    if response.status_code != 200:
        return "bad" if response.status_code in (403, 404, 410) else "unknown", {}
    info = response.json().get("jobPostingInfo") or {}
    is_open = normalize(info.get("title")) == normalize(title) and info.get("canApply", True)
    return ("ok", {"description": info.get("jobDescription")}) if is_open else ("bad", {})


def smartrecruiters_text(url):
    """Read the description of a SmartRecruiters job, which its page does not hold as structured data."""
    company, number = urlparse(url).path.strip("/").split("/")
    sections = fetch_json(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{number}")["jobAd"]["sections"]
    return " ".join(section.get("text") or "" for section in sections.values())


def company_page(job):
    """Look for the job on the company's own site.

    Returns:
        Address of the job's page, or an empty string when there is none, or when several jobs in Israel have this title.
    """
    pages = {}
    for url in job_links(job["title"], job.get("sites", ())):
        if check_page(url, job["title"])[0] == "ok":
            page = read_page(url)
            # A global company may have a job with the same title in another country
            place = job_posting(page).get("jobLocation")
            if in_israel(json.dumps(place, ensure_ascii=False) if place else page):
                pages.setdefault(job_id(url), url)
    return next(iter(pages.values())) if len(pages) == 1 else ""


def complete(job, posting):
    """Fill the details that the list did not show from a page's structured data."""
    company = posting.get("hiringOrganization")
    job["company"] = job["company"] or strip_html(company.get("name") if isinstance(company, dict) else company)
    place = posting.get("jobLocation")
    address = place.get("address") if isinstance(place, dict) else ""
    job["city"] = job["city"] or strip_html(address.get("addressLocality") if isinstance(address, dict) else address).split(",")[0]
    job["posted"] = job["posted"] or str(posting.get("datePosted") or "")[:10]
    job["text"] = max(job["text"], strip_html(posting.get("description"))[:6000], key=len)  # some lists show only the first lines
    return job


def check_links(job):
    """Check the links of a job and prefer the company's own page over LinkedIn.

    Sets job["check"], switches job["url"] to another address when only that one works, and completes missing details.
    A LinkedIn link stays when the company's site does not show the job. It is marked "unverified", since LinkedIn does not
    allow automated reading.
    """
    if job.get("check"):
        return job
    addresses = dict.fromkeys(url for url in (job["url"], job["backup_url"]) if url)
    linkedin = next((url for url in addresses if "linkedin.com" in url), "")
    results = []
    for url in addresses:
        if url == linkedin:
            continue
        check, posting = (check_workday if "myworkdayjobs.com" in url else check_page)(url, job["title"])
        results.append(check)
        if check == "ok":
            job = complete(dict(job, url=url), posting)
            break
    job["check"] = next((r for r in ("ok", "unknown", "bad") if r in results), "bad")
    if job["check"] == "bad" and linkedin:
        page = company_page(job)
        job["url"], job["check"] = (page, "ok") if page else (linkedin, "unverified")
    if job["check"] == "ok" and not job["text"] and "smartrecruiters.com" in job["url"]:
        try:
            job["text"] = strip_html(smartrecruiters_text(job["url"]))[:6000]
        except requests.RequestException:
            pass  # the job is still shown
    return job


def verify(job):
    """Run check_links, and return the job as "unknown" when its page breaks the reader, so that one page cannot stop the run."""
    try:
        return check_links(job)
    except Exception as error:
        print(f"  could not check {job['url']}: {type(error).__name__} {str(error)[:80]}")
        return dict(job, check="unknown")


def is_expired(job):
    """Tell whether the last day to apply has passed."""
    return bool(job["expires"]) and job["expires"] < date.today().isoformat()
