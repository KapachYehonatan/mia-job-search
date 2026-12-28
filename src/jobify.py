"""Slow reader for Jobify360, which repeats ads from AllJobs, LinkedIn and Drushim.

The site refuses frequent requests, so it is read with long pauses after the rest of the search, a part of it in every run.
It also keeps expired ads, so each ad is opened for its dates.
"""
import re
import time
from datetime import date

import requests
from bs4 import BeautifulSoup

from src.filters import title_group
from src.leads import is_current, removed_marks, save, select
from src.verify import complete, is_expired
from src.web import HEADERS, job_posting, make_job

SITE = "https://jobify360.co.il"
PAUSE = 12  # seconds before each request
WAIT_WHEN_REFUSED = 60


class Refused(Exception):
    """The site keeps asking to slow down, so reading stops until the next run."""


def slow_fetch(url):
    """Fetch one page after a pause. Return its text, or an empty string when the page is gone."""
    for wait in (WAIT_WHEN_REFUSED, 2 * WAIT_WHEN_REFUSED, None):
        time.sleep(PAUSE)
        response = requests.get(url, headers=HEADERS, timeout=(6, 20))
        if response.status_code != 429:
            return response.text if response.ok else ""
        if wait is None:
            raise Refused
        time.sleep(wait)


def waiting_roles(connection, config):
    """List the relevant role pages of the site. Those not read for the longest time come first, then the order of the title groups."""
    for role in re.findall(rf"<loc>{SITE}/jobs/([\w-]+)</loc>", slow_fetch(f"{SITE}/sitemap-roles.xml")):
        if title_group(role.replace("-", " "), config):
            connection.execute("INSERT OR IGNORE INTO boards VALUES ('jobify', ?, '', 'sitemap', '', 0)", (role,))
    connection.commit()
    groups = list(config["title_groups"])
    roles = [(r["checked"], groups.index(group), r["slug"]) for r in connection.execute("SELECT slug, checked FROM boards WHERE source = 'jobify'")
             if (group := title_group(r["slug"].replace("-", " "), config))]
    return [slug for _, _, slug in sorted(roles)]


def read_list(page):
    """Return the jobs on a role page as job dicts."""
    result = []
    for link in BeautifulSoup(page, "html.parser").select("li.job-item a[href*='/jobs/']"):
        words = list(link.stripped_strings)
        if len(words) == 3:
            title, city, company = words
            result.append(dict(make_job(company, title, city, link["href"]), board="jobify"))
    return result


def read_ad(job, config):
    """Open an ad, complete its details and set its check: "ok" when it is still open, otherwise "bad"."""
    posting = job_posting(slow_fetch(job["url"]))
    job = complete(dict(job, expires=str(posting.get("validThrough") or "")[:10]), posting)
    is_open = posting and is_current(job, config) and not is_expired(job)
    return dict(job, check="ok" if is_open else "bad")


def read_jobify(connection, config, seen, minutes=15):
    """Read role pages and their new ads until the time is over or the site refuses.

    Args:
        connection: Open database.
        config: Project settings.
        seen: Jobs met earlier in this run, so that an ad that another source showed is not opened.
        minutes: Time to spend.
    """
    deadline, roles_read, ads_read = time.time() + 60 * minutes, 0, 0
    removed = removed_marks(connection)
    try:
        for role in waiting_roles(connection, config):
            for job in select(read_list(slow_fetch(f"{SITE}/jobs/{role}")), config, seen, removed):
                if connection.execute("SELECT 1 FROM leads WHERE url = ? AND last_seen > date('now', '-7 day')", (job["url"],)).fetchone():
                    continue
                if time.time() > deadline:
                    return
                save(connection, read_ad(job, config))
                ads_read += 1
            connection.execute("UPDATE boards SET checked = ? WHERE source = 'jobify' AND slug = ?", (date.today().isoformat(), role))
            connection.commit()
            roles_read += 1
            if time.time() > deadline:
                return
    except (Refused, requests.RequestException) as error:
        print(f"  Jobify stopped answering: {type(error).__name__}")
    finally:
        print(f"Jobify: read {roles_read} role pages and {ads_read} ads", flush=True)
