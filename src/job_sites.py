"""One function per public job site. Each returns a list of job dicts, relevant or not.

A function raises when its site cannot be read, so a failed site is never mistaken for an empty one.
"""
import re
import time
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from src.web import fetch, fetch_json, fetch_page, make_job

AGES = {"דק": 0, "שע": 0, "יום": 1, "ימים": 1, "שבוע": 7, "חודש": 30}


def drushim(query):
    """Read the first pages of a search on Drushim, from the address that its own page takes the results from. Later pages hold hardly any relevant job."""
    jobs, page, pages = [], 0, 1
    while page < min(pages, 6):
        data = fetch_json("https://webapi.drushim.co.il/api/jobs/search", params={"SearchTerm": query, "ssaen": 1, "page": page or None})
        jobs += data["ResultList"]
        page, pages = page + 1, data["TotalPagesNumber"]
    return [make_job(j["Company"]["CompanyDisplayName"], j["JobContent"]["Name"], next((a["City"] for a in j["JobContent"]["Addresses"] or []), ""),
                     "https://www.drushim.co.il" + j["JobInfo"]["Link"], f"{j['JobContent']['Description']} {j['JobContent']['Requirements']}", j["JobInfo"]["Date"])
            for j in jobs]


def hebrew_age(text):
    """Turn a relative Hebrew date, such as "פורסם לפני 3 ימים", into an ISO date, or an empty string when it is unknown."""
    unit = next((days for word, days in AGES.items() if word in text), None)
    if unit is None:
        return ""
    number = re.search(r"\d+", text)
    return (date.today() - timedelta(days=unit * int(number[0] if number else 1))).isoformat()


def jobmaster(query):
    """Read the first page of results on JobMaster for the whole country and for each area, since further pages need an account."""
    pages = [fetch_page("https://www.jobmaster.co.il/jobs/", params={"q": query, "l": area})
             for area in (None, "מרכז", "תל אביב", "ירושלים", "צפון", "דרום")]
    result = []
    for card in BeautifulSoup("".join(pages), "html.parser").select("article.JobItem"):
        def part(selector):
            found = card.select_one(selector)
            return found.get_text(" ", strip=True) if found else ""
        link = card.select_one("a.CardHeader")
        if link:
            result.append(make_job(part(".CompanyNameLink, .ByTitle"), link.get_text(" ", strip=True), part(".jobLocation"),
                                   "https://www.jobmaster.co.il" + link["href"], part(".jobShortDescription"), hebrew_age(part(".Gray"))))
    return result


def nbn(_=None):
    """Read all jobs on the Nefesh B'Nefesh board, which is meant for English speakers."""
    jobs, page, pages = [], 1, 1
    while page <= pages:
        response = fetch("https://www.nbn.org.il/jobboard/wp-json/wp/v2/job-listings", params={"per_page": 100, "page": page})
        response.raise_for_status()
        jobs += response.json()
        page, pages = page + 1, int(response.headers["X-WP-TotalPages"])
    return [make_job(j["meta"].get("_company_name"), j["title"]["rendered"], j["meta"].get("_job_location"), j["link"], j["content"]["rendered"], j["date"])
            for j in jobs]


def secret_tel_aviv(_=None):
    """Read all active jobs on the Secret Tel Aviv board from its feed."""
    feed = fetch_page("https://jobs.secrettelaviv.com/wpjobboard/xml/rss/", params={"filter": "active", "count": 5000})
    return [make_job(item.findtext("company_name"), item.findtext("title"), item.findtext("company_city") or "Tel Aviv area", item.findtext("guid"),
                     item.findtext("description"), parsedate_to_datetime(item.findtext("pubDate")).isoformat())
            for item in ElementTree.fromstring(feed.strip()).iter("item")]


def janglo(category):
    """Read the newest ads of one category on Janglo, a board of English speakers in Israel."""
    soup = BeautifulSoup(fetch_page(f"https://www.janglo.net/jobs/{category}"), "html.parser")
    result = []
    for card in soup.select(".regular-post, .prmpostkl"):  # ordinary and pinned ads
        day, title = card.select_one("small, h5"), card.select_one("h3, h4")
        city = card.select_one(".tagsprtnewlstng, .nicebreak").get_text(" ", strip=True)
        result.append(make_job("", title.get_text(), city, "https://www.janglo.net/" + card.select_one("a[href^='item/']")["href"],
                               posted=datetime.strptime(day.get_text(strip=True), "%b %d, %Y").isoformat(), remote="remote" in city.lower()))
    return result


def himalayas(_=None):
    """Read all remote jobs on Himalayas that accept people in Israel. Its ad pages refuse scripts, but the list holds only open jobs."""
    jobs, page = [], 1
    while data := fetch_json("https://himalayas.app/jobs/api/search", params={"country": "Israel", "page": page})["jobs"]:
        jobs, page = jobs + data, page + 1
    day = lambda seconds: time.strftime("%Y-%m-%d", time.gmtime(seconds))
    return [make_job(j["companyName"], j["title"], "", j["guid"], j.get("description"), day(j["pubDate"]), remote=True, check="ok",
                     expires=day(j["expiryDate"]) if j.get("expiryDate") else "")
            for j in jobs if j["employmentType"] != "Volunteer"]


def weworkremotely(feed):
    """Read a feed of We Work Remotely and keep the jobs that are open to the whole world."""
    items = ElementTree.fromstring(fetch_page(f"https://weworkremotely.com/{feed}.rss")).iter("item")
    result = []
    for item in items:
        company, _, title = item.findtext("title").partition(": ")
        if title and item.findtext("region") == "Anywhere in the World":
            result.append(make_job(company, title, "", item.findtext("link"), item.findtext("description"),
                                   parsedate_to_datetime(item.findtext("pubDate")).isoformat(), remote=True, check="ok"))
    return result


def remotive(_=None):
    """Read the jobs on Remotive that are open to the whole world or to Israel."""
    jobs = fetch_json("https://remotive.com/api/remote-jobs")["jobs"]
    return [make_job(j["company_name"], j["title"], "", j["url"], j["description"], j["publication_date"], remote=True, check="ok")
            for j in jobs if re.search("worldwide|israel|emea", j["candidate_required_location"], re.I)]


SITES = {"drushim": drushim, "jobmaster": jobmaster, "nbn": nbn, "secret_tel_aviv": secret_tel_aviv, "janglo": janglo,
         "himalayas": himalayas, "weworkremotely": weworkremotely, "remotive": remotive}
