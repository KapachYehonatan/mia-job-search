"""Rules that decide which jobs are relevant, in which language they are, and which are duplicates."""
import re
from datetime import date, timedelta
from urllib.parse import urlparse

from src.web import normalize

COMPANY_SUFFIXES = re.compile(r"\b(ltd|inc|llc|technologies|technology|systems|software|israel|labs|group|global)\b|\(.*?\)|\.(com|io|ai|co)\b|בע\"מ", re.I)
HIDDEN_COMPANY = re.compile(r"^(חסוי.*|חברה (בתחום|חסויה|מובילה).*|confidential.*)?$", re.I)
STRONG_ENGLISH = re.compile(
    r"אנגלית[^.\n]{0,30}(שפת.אם|מצוי?נת|גבוהה|מעולה|מלאה|שוטפת)|(שפת.אם|שליטה (מלאה|מעולה|מצוי?נת)|דובר\S*)[^.\n]{0,15}אנגלית|(native|fluent|excellent) english", re.I)
ASKS_HEBREW = re.compile(r"hebrew.{0,40}(native|fluen|mother|must|required|high level|excellent)|(native|fluen|mother|excellent|proficien).{0,40}hebrew", re.I)


def matches(patterns, text):
    """Tell whether any of the patterns appears in the text."""
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def title_group(title, config):
    """Return the first group whose patterns match the title, or None when the title is excluded or fits no group."""
    if matches(config["exclude_titles"], title):
        return None
    return next((group for group, patterns in config["title_groups"].items() if matches(patterns, title)), None)


def is_gig(job, config):
    """Tell whether an ad collects freelancers to train AI models. Such ads use the titles of real editing and writing jobs."""
    return matches(config["exclude_companies"], job["company"]) or matches(config["exclude_gigs"], job["title"])


def language(title, text):
    """Tell in which language a person would work.

    Returns:
        "en" for an ad written in English, or for one whose title says that the work is in English, such as "עורך תוכן באנגלית".
        "en+he" for a Hebrew ad that asks for strong English, or "he".
    """
    if re.search(r"ב(שפה ה)?אנגלית", title):
        return "en"
    words = text if len(text) > 80 else title
    if len(re.findall("[א-ת]", words)) < 0.35 * len(re.findall("[A-Za-z]", words)):
        return "en"
    return "en+he" if STRONG_ENGLISH.search(text) else "he"


def is_recent(job, max_age_days):
    """Check the publication date. Jobs without a date are kept."""
    return not job["posted"] or job["posted"] >= (date.today() - timedelta(days=max_age_days)).isoformat()


def company_key(name):
    """Reduce a company name to a comparable form, or to an empty string when the ad hides the company."""
    if HIDDEN_COMPANY.match(name.strip()):
        return ""
    return normalize(COMPANY_SUFFIXES.sub(" ", name)) or normalize(name)


def job_key(job):
    """Identify a job across runs: company and title, or the address when the company is hidden."""
    company = company_key(job["company"])
    return f"{company}|{normalize(job['title'])}" if company else job["url"]


def job_id(url):
    """Return the part of the address that identifies the job, or an empty string for a job on a general page."""
    if "#:~:text=" in url:
        return ""
    match = re.search(r"[?&](?:gh_jid|token|jid|key)=(\d+)", url)
    parts = urlparse(url).path.strip("/").split("/")
    return match[1] if match else ([p for p in parts if re.search(r"\d", p)] or parts)[-1]


def job_marks(job):
    """Return the marks that recognize one specific job: its key, its address and its number at the company.

    The last two still match when the title is edited or the company changes its name.
    """
    number = job_id(job["url"])
    if not re.search(r"\d", number):
        return {job_key(job), job["url"]}
    return {job_key(job), job["url"], f"{company_key(job['company'])}#{number}"}


def drop_duplicates(jobs, seen):
    """Keep one job per company and title, and per address.

    A hidden company matches any other only when the title is long, since short titles such as "Copywriter" are common.

    Args:
        jobs: List of job dicts. Boards read earlier in the run take precedence.
        seen: defaultdict(list) of companies by title and by job mark, shared by all calls of one run and updated here.

    Returns:
        The jobs that remain, in the same order.
    """
    kept = []
    for job in jobs:
        company, title, marks = company_key(job["company"]), normalize(job["title"]), job_marks(job)
        is_long = len(job["title"].split()) >= 4
        same_title = any((company.startswith(other) or other.startswith(company)) and (is_long or (company and other)) for other in seen.get(title, []))
        if same_title or any(mark in seen for mark in marks):
            continue
        for name in {title, *marks}:
            seen[name].append(company)
        kept.append(job)
    return kept
