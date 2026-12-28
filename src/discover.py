"""Find more employers along the runs, and keep their job boards or careers pages for the next searches."""
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urlparse

import requests

from src.company_boards import BOARDS, load_techmap
from src.filters import company_key, title_group
from src.pages import bare_address, careers_link, page_jobs, read_page
from src.store import DATA

SLUG = r"([\w.%-]{2,60})"
BOARD_LINKS = {
    "comeet": r"comeet\.com?/jobs/([\w.%-]{2,60}/[0-9A-F]{2,3}\.[0-9A-F]{3})",
    "greenhouse": r"greenhouse\.io/(?:embed/job_board(?:/js)?\?(?:[^\"'\s]{0,80}&)?for=|v1/boards/)?" + SLUG,
    "lever": r"lever\.co/(?:v0/postings/)?" + SLUG,
    "ashby": r"ashbyhq\.com/(?:posting-api/job-board/)?" + SLUG,
    "workable": r"apply\.workable\.com/(?!j/)(?:api/v\d/(?:widget/)?accounts/)?" + SLUG,
    "smartrecruiters": r"(?:careers|jobs|api)\.smartrecruiters\.com/(?:v1/companies/)?" + SLUG,
    "workday": r"([\w-]{2,60}\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?[\w-]{2,80})",
    "bamboohr": r"([\w-]{2,60})\.bamboohr\.com",
}
COMEET_UID = r"(?:company-uid|companyUid|company_uid|comeet_uid|careers-api/2\.0/company/)\W{0,20}([0-9A-F]{2,3}\.[0-9A-F]{3})"
# Publishers, newspapers, magazines, museums, libraries, universities, research institutes and nonprofits in Israel that have a website
WIKIDATA_QUERY = """SELECT DISTINCT ?iLabel ?site ?kindLabel WHERE {
 VALUES ?kind { wd:Q2085381 wd:Q1320047 wd:Q11032 wd:Q41298 wd:Q33506 wd:Q3918 wd:Q7075 wd:Q31855 wd:Q1110794 wd:Q17232649 wd:Q43229
                wd:Q15265344 wd:Q1616075 wd:Q163740 wd:Q2467461 }
 ?i wdt:P31 ?kind; wdt:P17 wd:Q801; wdt:P856 ?site. SERVICE wikibase:label { bd:serviceParam wikibase:language "en,he". } } LIMIT 5000"""
MEDIA = re.compile(r"publish|magazine|newspaper|news|library|broadcast|television|universit|book", re.I)


def load_wikidata():
    """List Israeli organisations with a website, media and publishing first. The list is downloaded again every 30 days.

    Returns:
        List of employer dicts with "name" and "websiteUrl".
    """
    path = DATA / "wikidata.json"
    if not path.exists() or time.time() - path.stat().st_mtime > 30 * 86400:
        # Wikidata asks scripts to name themselves plainly
        headers = {"User-Agent": "job-tracker/1.0 (personal job search script; python-requests)", "Accept": "application/sparql-results+json"}
        response = requests.get("https://query.wikidata.org/sparql", params={"query": WIKIDATA_QUERY}, headers=headers, timeout=70)
        response.raise_for_status()
        rows = [{name: value["value"] for name, value in row.items()} for row in response.json()["results"]["bindings"]]
        rows.sort(key=lambda row: not MEDIA.search(row["kindLabel"]))
        employers = {row["site"]: {"name": row["iLabel"], "websiteUrl": row["site"]} for row in reversed(rows)}
        path.write_text(json.dumps(list(employers.values())[::-1], ensure_ascii=False), encoding="utf8")
    return json.loads(path.read_text(encoding="utf8"))


def name_variants(employer):
    """Guess the short names an employer may use on job boards, from its name and web domain."""
    domain = urlparse(employer.get("websiteUrl") or "").netloc.replace("www.", "")
    words = re.sub(r"[^a-z0-9 ]", "", employer["name"].lower()).split()
    return list(dict.fromkeys(v for v in [company_key(employer["name"]), domain.split(".")[0], "".join(words), "-".join(words)] if v.isascii() and len(v) > 2))


def boards_on_page(employer, page):
    """Look for links to known job boards in a careers page.

    Returns:
        List of (source, slug) candidates.
    """
    found = [(source, match) for source, pattern in BOARD_LINKS.items() if source in page for match in set(re.findall(pattern, page))]
    # The same Workday site may appear with and without a language, as in /en-US/
    found = list({(source, re.sub(r"/[a-z]{2}-[A-Z]{2}/", "/", slug)) for source, slug in found})
    # Some sites embed Workable without its page name, or Comeet with the company id only, so the name has to be guessed
    if "workable.com" in page and not any(source == "workable" for source, _ in found):
        found += [("workable", name) for name in name_variants(employer)]
    uid = re.search(COMEET_UID, page)
    if uid and not any(source == "comeet" for source, _ in found):
        found += [("comeet", f"{name}/{uid[1]}") for name in name_variants(employer)]
    return found


def count_jobs(source, slug):
    """Count a board's jobs in Israel, or return None when there is no such board."""
    try:
        return len(BOARDS[source](slug))
    except Exception:  # any unreadable board is simply not added
        return None


def probe(employer):
    """Look for an employer's job board, or for a careers page on its own site.

    Args:
        employer: Dict with "name", and "websiteUrl", "careersUrl" or board ids when they are known. Without any address,
            likely ones are tried, and then only a board with jobs in Israel is accepted, since the name may belong to another company.

    Returns:
        List of (source, slug, number of jobs).
    """
    known_ids = {"comeet": "comeetId", "greenhouse": "greenhouseId", "lever": "leverId"}
    candidates = [(source, employer[field]) for source, field in known_ids.items() if employer.get(field)]
    guessed = not (candidates or employer.get("websiteUrl") or employer.get("careersUrl"))
    homes = [f"https://www.{name}{ending}" for name in name_variants(employer) if "-" not in name for ending in (".com", ".co.il", ".org.il", ".io", ".ai")] \
        if guessed else [employer.get("websiteUrl") or ""]
    careers = ""
    page = read_page(employer.get("careersUrl") or "")
    if page:
        careers = employer["careersUrl"]
    else:
        for home in homes[:10]:
            home_page = read_page(home)
            careers = careers_link(home_page) if home_page else ""
            page += " " + home_page + " " + read_page(careers)
    candidates += boards_on_page(employer, page)
    if guessed:
        candidates += [(source, name) for name in name_variants(employer) for source in ("greenhouse", "ashby")]
    boards = [(source, slug, count_jobs(source, slug)) for source, slug in dict.fromkeys(candidates)]
    boards = [board for board in boards if board[2] is not None and (board[2] or not guessed)]
    if careers and not boards and not guessed:
        try:
            boards = [("page", careers, len(page_jobs(careers, employer["name"])))]
        except Exception:  # an unreadable page is simply not added
            pass
    return boards


def waiting_employers(connection, config, limit):
    """List the employers to probe in this run: those that posted a relevant job, then others that are likely to.

    Args:
        connection: Open database.
        config: Project settings.
        limit: Largest number of employers to return, on top of those that posted a relevant job.
    """
    companies, rows = load_techmap()
    try:
        organisations = load_wikidata()
    except Exception as error:  # the other lists are enough for this run
        print(f"  could not read Wikidata: {type(error).__name__} {str(error)[:80]}")
        organisations = []
    known = {company_key(e["name"]): e for e in organisations + companies}
    posted = [r["company"] for r in connection.execute("SELECT DISTINCT company FROM leads WHERE \"check\" != 'bad' AND remote = 0")]
    writing = [r["company"] for r in rows if title_group(r["title"], config)]
    hiring = [name for name, _ in Counter(r["company"] for r in rows).most_common()]

    probed = {r["company"] for r in connection.execute("SELECT company FROM probed WHERE probed_on > date('now', '-90 day')")}
    probed |= {company_key(r["company"]) for r in connection.execute("SELECT company FROM boards WHERE jobs > 0")} | {""}
    first = {company_key(name): known.get(company_key(name), {"name": name}) for name in posted}
    others = {company_key(name): known[company_key(name)] for name in writing if company_key(name) in known}
    others.update((company_key(e["name"]), e) for e in organisations if not re.fullmatch(r"Q\d+", e["name"]))
    others.update((company_key(name), known[company_key(name)]) for name in hiring if company_key(name) in known)
    first = {key: employer for key, employer in first.items() if key not in probed}
    others = [(key, employer) for key, employer in others.items() if key not in probed and key not in first]
    return {**first, **dict(others[:limit])}


def discover(connection, config, limit=120):
    """Probe employers that were not probed yet, and store their boards and careers pages.

    Returns:
        Counter of the boards and pages added that have jobs now, by source.
    """
    today, waiting, added = date.today().isoformat(), waiting_employers(connection, config, limit), Counter()
    with ThreadPoolExecutor(32) as pool:
        results = list(pool.map(probe, waiting.values()))
    def identity(source, slug):
        return source, bare_address(slug) if source == "page" else slug.lower()  # "Irregular" and "irregular" are the same board

    existing = {identity(r["source"], r["slug"]) for r in connection.execute("SELECT source, slug FROM boards")}
    existing |= {identity("page", url) for url in config["career_pages"].values()}
    for employer, boards in zip(waiting.values(), results):
        for source, slug, jobs in boards:
            if identity(source, slug) not in existing:
                existing.add(identity(source, slug))
                connection.execute("INSERT INTO boards VALUES (?, ?, ?, 'discovered', ?, ?)", (source, slug, employer["name"], today, jobs))
                added[source] += jobs > 0
    connection.executemany("INSERT OR REPLACE INTO probed VALUES (?, ?)", [(key, today) for key in waiting])
    connection.commit()
    print(f"Probed {len(waiting)} employers, added boards and pages with jobs: {dict(added)}", flush=True)
    return added
