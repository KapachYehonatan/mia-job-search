"""One function per service that companies use for their job boards. Each returns a list of job dicts for jobs in Israel.

A function raises when its board cannot be read, so a failed board is never mistaken for an empty one.
"""
import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from src.web import fetch, fetch_json, fetch_page, make_job

ISRAEL = re.compile(
    r"\bisrael\b|tel[- ]?aviv|\btlv\b|jerusalem|haifa|herzl?iy?a|ra.?anana|petah? ?tik|netanya|ramat[- ]gan|"
    r"be.?er[- ]?sheva|reh?ovot|yokne.?am|hod hasharon|kfar saba|caesarea|rishon le|givatayim|bnei brak|modi.?in|be[ir]t shemesh|ישראל", re.I)
TECHMAP_ZIP = "https://codeload.github.com/mluggy/techmap/zip/HEAD"


def in_israel(*places):
    """Check whether any of the location strings names Israel or an Israeli city."""
    return any(ISRAEL.search(str(place or "")) for place in places)


def greenhouse(slug):
    """Read a Greenhouse board. The backup address is the plain application form, for companies that redirect to their own site."""
    jobs = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})["jobs"]
    return [make_job(j.get("company_name") or slug, j["title"], j["location"]["name"],
                     f"https://job-boards.greenhouse.io/{slug}/jobs/{j['id']}", j.get("content"),
                     j.get("first_published"),
                     f"https://job-boards.greenhouse.io/embed/job_app?for={slug}&token={j['id']}")
            for j in jobs if in_israel(j["location"]["name"], *[o.get("location") for o in j.get("offices", [])][:1])]


def lever(slug):
    """Read a Lever board."""
    jobs = fetch_json(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    result = []
    for j in jobs:
        places = j["categories"].get("allLocations") or [j["categories"].get("location")]
        if j.get("country") == "IL" or in_israel(*places):
            text = " ".join([j.get("description", "")] + [x["text"] + " " + x["content"] for x in j.get("lists", [])])
            posted = datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc).isoformat()
            result.append(make_job(slug, j["text"], ", ".join(p for p in places if p), j["hostedUrl"], text, posted))
    return result


def ashby(slug):
    """Read an Ashby board."""
    jobs = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")["jobs"]
    result = []
    for j in jobs:
        places = [j.get("location")] + [p.get("location") for p in j.get("secondaryLocations", [])]
        address = json.dumps(j.get("address") or {})
        if j.get("isListed", True) and in_israel(address, *places):
            result.append(make_job(slug, j["title"], places[0], j["jobUrl"], j.get("descriptionHtml"), j.get("publishedAt")))
    return result


def smartrecruiters(slug):
    """Read the Israeli jobs of a SmartRecruiters company."""
    data = fetch_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"country": "il", "limit": 100})
    return [make_job(j["company"]["name"], j["name"], j["location"].get("city"),
                     f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", "", j.get("releasedDate"))
            for j in data["content"]]


def workable(slug):
    """Read a Workable account."""
    data = fetch_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", params={"details": "true"})
    return [make_job(data.get("name") or slug, j["title"], j.get("city"), j["url"], j.get("description"), j.get("published_on"))
            for j in data["jobs"] if in_israel(j.get("country"), j.get("city"))]


def workday(site):
    """Read the Israeli jobs of a Workday site, given as 'tenant.wd5.myworkdayjobs.com/SiteName'.

    Results come sorted by relevance, so reading stops at the first page without a job in Israel.
    """
    host, name = site.split("/")[0], site.split("/")[-1]
    api = f"https://{host}/wday/cxs/{host.split('.')[0]}/{name}/jobs"
    postings, offset, total = [], 0, 1
    while offset < total:
        page = fetch_json(api, method="POST", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": "Israel"})
        total = page["total"] or total  # later pages may report 0
        local = [j for j in page["jobPostings"] if j.get("title") and in_israel(j.get("locationsText"), j["externalPath"].replace("-", " "))]
        if not local:
            break
        postings += local
        offset += 20
    return [make_job(host.split(".")[0], j["title"], j.get("locationsText"), f"https://{host}/{name}{j['externalPath']}")
            for j in postings]


def read_page_data(page, name):
    """Extract the JSON value assigned to a JavaScript variable in a page."""
    start = re.search(name + r"\s*=\s*", page).end()
    return json.JSONDecoder().raw_decode(page, start)[0]


def comeet(path):
    """Read a company's page on Comeet, given as 'slug/uid'."""
    page = fetch_page(f"https://www.comeet.com/jobs/{path}")
    if "COMPANY_POSITIONS_DATA" not in page:  # unknown companies are redirected to the home page
        raise ValueError(f"no Comeet page for {path}")
    company = read_page_data(page, "COMPANY_DATA")["name"]
    result = []
    for j in read_page_data(page, "COMPANY_POSITIONS_DATA"):
        place = j.get("location") or {}
        if place.get("country") == "IL" or in_israel(place.get("name")):
            text = " ".join(str(d.get("value") or "") for d in (j.get("custom_fields") or {}).get("details") or [])
            result.append(make_job(company, j["name"], place.get("city") or place.get("name"), j["url_comeet_hosted_page"], text, ""))
    return result


def bamboohr(name):
    """Read a BambooHR board, given as the name before .bamboohr.com."""
    jobs = fetch_json(f"https://{name}.bamboohr.com/careers/list")["result"]
    result = []
    for j in jobs:
        places = {**(j.get("atsLocation") or {}), **{key: value for key, value in (j.get("location") or {}).items() if value}}
        if in_israel(places.get("country"), places.get("city")):
            result.append(make_job(name, j["jobOpeningName"], places.get("city"), f"https://{name}.bamboohr.com/careers/{j['id']}"))
    return result


@lru_cache(None)  # used by both the job feed and the search for new companies
def load_techmap():
    """Download the open Israeli Tech Map (ODbL).

    Returns:
        companies: list of company dicts.
        rows: list of job rows, most of them links to LinkedIn.
    """
    response = fetch(TECHMAP_ZIP)
    response.raise_for_status()
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    companies, rows = [], []
    for name in archive.namelist():
        if "/companies/" in name and name.endswith(".json"):
            companies.append(json.loads(archive.read(name)))
        elif "/jobs/" in name and name.endswith(".csv"):
            rows += csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig")))
    return [c for c in companies if c.get("isActive")], rows


def techmap_jobs(companies, rows, max_age_days):
    """Turn recent Tech Map rows into jobs. Each holds the sites of its company, where a direct link is looked for."""
    sites = defaultdict(tuple)  # different companies may share a name
    for c in companies:
        sites[c["name"]] += (c.get("careersUrl"), c.get("websiteUrl"))
    oldest = (date.today() - timedelta(days=max_age_days)).isoformat()
    return [dict(make_job(r["company"], r["title"], r["city"], r["url"].split("?utm_")[0], "", r["updated"]),
                 sites=sites[r["company"]])
            for r in rows if r["updated"] >= oldest]


BOARDS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "smartrecruiters": smartrecruiters, "workable": workable,
          "workday": workday, "comeet": comeet, "bamboohr": bamboohr}
