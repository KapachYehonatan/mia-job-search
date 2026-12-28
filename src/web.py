"""HTTP access and text helpers shared by all modules."""
import html
import json
import re
import threading
import time
from urllib.parse import urlparse

import requests

# Pages shown to automated visitors instead of the content
BLOCKED = re.compile(r"Incapsula incident|Just a moment\.\.\.|cf-challenge|Access Denied|captcha-delivery", re.I)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; job-tracker/1.0)", "Accept": "text/html,application/json"}
# Seconds to pause after each request (robots.txt of Lever, observed limits of the others)
PAUSES = {"api.lever.co": 1.0, "apply.workable.com": 1.0, "himalayas.app": 0.3}
_slots = {}
_refusing = set()  # hosts that kept refusing through all the waits, so later requests try only once


def fetch(url, method="GET", **kwargs):
    """Send one request, limited per host, and retry when the host asks to slow down.

    Args:
        url: Address to fetch.
        method: HTTP method.
        **kwargs: Passed to requests (json, params, ...).

    Returns:
        requests.Response, whatever its status code.
    """
    host = urlparse(url).netloc
    # Workday limits each company's address separately, and a refusal clears within about 30 seconds
    one_at_a_time = host in PAUSES or host.endswith("myworkdayjobs.com")
    slot = _slots.setdefault(host, threading.Semaphore(1 if one_at_a_time else 4))
    for wait in (5, 15, 30, None):
        with slot:
            response = requests.request(method, url, headers=HEADERS, timeout=(6, 20), **kwargs)
            if "charset" not in response.headers.get("Content-Type", ""):
                response.encoding = "utf8"  # otherwise Hebrew pages that don't name their encoding are garbled
            time.sleep(PAUSES.get(host, 0))
            if response.status_code != 429:
                return response
            if wait is None or host in _refusing:
                _refusing.add(host)
                return response
            time.sleep(wait)  # keep the slot, so other requests to this host wait too


def fetch_page(url, **kwargs):
    """Fetch a page and raise on any HTTP error. Return its text."""
    response = fetch(url, **kwargs)
    response.raise_for_status()
    return response.text


def fetch_json(url, **kwargs):
    """Fetch a JSON document and raise on any HTTP error."""
    response = fetch(url, **kwargs)
    response.raise_for_status()
    return response.json()


def is_blocked(page):
    """Tell whether a site answered with a page for automated visitors instead of its content."""
    return "<title>Radware Page" in page or (len(page) < 20_000 and bool(BLOCKED.search(page)))


def strip_html(text):
    """Turn (possibly escaped) HTML into plain single-spaced text."""
    text = re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", html.unescape(html.unescape(text or "")), flags=re.S | re.I)
    return " ".join(html.unescape(text).split())


def normalize(text):
    """Lower-case text and keep only letters and digits, for comparisons."""
    return re.sub(r"[\W_]+", "", html.unescape(text or "").lower())


def make_job(company, title, city, url, text="", posted="", backup_url="", **more):
    """Build the job dict that all sources share.

    Args:
        company: Hiring company, or an empty string when the ad hides it.
        title: Job title.
        city: Place of work.
        url: Address of the ad.
        text: Description, as HTML or plain text.
        posted: ISO date or time of publication.
        backup_url: Second address, used when the first one does not work.
        **more: "remote", "expires" (ISO date), or "check": "ok" for sites that list only open jobs.
    """
    return {"company": company or "", "title": " ".join(html.unescape(title).split()), "city": city or "", "url": url, "backup_url": backup_url,
            "text": strip_html(text)[:6000], "posted": (posted or "")[:10], "remote": False, "expires": "", **more}


def job_posting(page):
    """Return the structured data (schema.org JobPosting) that many job pages hold, or an empty dict."""
    for script in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(script, strict=False)
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}
