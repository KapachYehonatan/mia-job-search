"""Read the careers pages of employers that have no known job board, and find the page of one job on a company's site."""
import html
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from threading import Lock
from urllib.parse import quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Comment

from src.web import HEADERS, is_blocked, make_job, normalize, strip_html

LINK = re.compile(r"<a\b[^>]*?href=[\"']([^\"'>]+)[^>]*>(.{0,300}?)</a>", re.I | re.S)
CAREERS = re.compile(r"career|jobs?\b|position|opening|vacanc|קריירה|דרושים|משרות", re.I)
CAREERS_TEXT = re.compile(r"\bcareers?\b|\bjobs\b|vacanc|join our team|work with us|דרושים|משרות|קריירה|הצטרפו לצוות", re.I)
CAREERS_ADDRESS = re.compile(r"/(careers?|jobs|vacancies|join-us|דרושים|משרות|קריירה)\b", re.I)
SOCIAL = re.compile(r"//([\w-]+\.)*(linkedin|facebook|twitter|x|instagram|youtube|whatsapp|wa|mail\.google)\.(com|me)\b", re.I)
# Words of a person's role. On a general page, other lines also match the title rules, such as "News" or "Our books"
ROLE = re.compile(
    r"\b((editor|\w*writer|translator)s?|proofreader|transcriber|interpreter|linguist|journalist|reporter|correspondent|publisher|researcher|manager|officer|"
    r"coordinator|specialist|director|assistant|associate|lead|head of|intern|strategist|storyteller)\b|"
    r"[א-ת] ?[/.\\] ?(ת|ית|ה|כת|נית|ות)\b|\b(עורכת?|עורך|עורכי|עורכות|כותבת?|כותבי|כתבת?(?! ה?(?:עת|יד))|מתרגמת?|מתרגמי|מתורגמנית?|תחקירנית?|תחקירנים|עיתונאית?|תסריטאית?|מגיהה?|קופירייטר|דוברת?)\b", re.I)
# Headlines, templates, lines of an application form, and requirements
NOT_A_TITLE = re.compile(r"[“”?{}]|\.$|^experience\b|הגשת מועמדות|צירוף|להגשה|\bapply\b|\bsubmit|^(עדיפות|ניסיון|נסיון|יכולת|ידע|תואר)\b|שפת אם|יתרון", re.I)
_locks = defaultdict(Lock)


def read_page(url):
    """Read the start of a page, with its first and final address in front. Return an empty string when it can't be read."""
    if not url.startswith("http"):
        return ""
    try:
        with requests.get(url, headers=HEADERS, timeout=(5, 8), stream=True) as response:
            content = response.raw.read(900_000, decode_content=True)
            charset = re.search(rb"charset=[\"']?([\w-]+)", content[:3000])
            text = content.decode(charset[1].decode() if charset else "utf8", "ignore")
            return "" if is_blocked(text) else f"{url} {response.url} {text}"
    except (requests.RequestException, OSError, ValueError, LookupError):
        return ""


def final_address(page):
    """Return the address that a page from read_page was finally read from."""
    return page.split(" ", 2)[1]


def bare_address(url):
    """Reduce an address to its host and path, so that two spellings of one page can be compared."""
    parts = urlparse(unquote(url))
    return (parts.hostname or "").replace("www.", "") + parts.path.rstrip("/").lower()


def absolute(page, href):
    """Turn a link of a page from read_page into a full address, or an empty string when it leads to no other web page."""
    try:
        link = urljoin(final_address(page), html.unescape(href.strip()))
    except ValueError:
        return ""
    return link if link.startswith("http") and not SOCIAL.search(link) else ""


def careers_link(page):
    """Find the address of the careers page in a home page from read_page, or return an empty string."""
    links = (absolute(page, href) for href, text in LINK.findall(page)
             if CAREERS_TEXT.search(strip_html(text)[:40]) or CAREERS_ADDRESS.search(unquote(href)))
    return next(filter(None, links), "")


def links_beside(string, page, others=()):
    """List the links of the page element that shows a text: the text itself, or the card around it.

    Args:
        string: Text node of a job title.
        page: Page from read_page.
        others: Text nodes of the other titles on the page. An element that holds one of them is no longer the card of this job.
    """
    others = [other for other in others if other is not string]
    for parent in list(string.parents)[:6]:
        if any(parent is above for other in others for above in other.parents):
            return []
        anchors = [parent] if parent.name == "a" else parent.find_all("a")
        found = list(dict.fromkeys(filter(None, (absolute(page, a.get("href") or "") for a in anchors))))
        if found:
            return found if len(found) <= 3 else []  # more links than that belong to a list, not to one job
    return []


def page_jobs(url, company):
    """Read the job titles on an employer's careers page.

    A job without a page of its own gets the address of the careers page, with the title marked for the browser to jump to.

    Args:
        url: Address of the careers page.
        company: Name of the employer.

    Returns:
        List of job dicts. Every line that names a role is included, so the title rules must follow.
    """
    page = read_page(url)
    if not page:
        raise ValueError("no answer")
    address = final_address(page).split("#")[0]
    soup = BeautifulSoup(page, "html.parser")
    for part in soup(["script", "style", "nav", "footer", "noscript", "option"]) + [h for h in soup("header") if not h.find_parent(["article", "main"])]:
        part.decompose()
    titles = {}
    for string in soup.find_all(string=ROLE):
        title = " ".join(string.split()).strip(" -–:•*")
        if not isinstance(string, Comment) and len(title) <= 80 and len(title.split()) <= 10 and not NOT_A_TITLE.search(title):
            titles.setdefault(title, string)
    result = []
    for title, string in titles.items():
        marked = f"{address}#:~:text={quote(title)}"
        own = [link for link in links_beside(string, page, titles.values())
               if link.split("#")[0].split("?")[0] != address.split("?")[0] and urlparse(link).path.strip("/")]  # a home page is not a job
        result.append(make_job(company, title, "", own[0], backup_url=marked) if own else make_job(company, title, "", marked, check="ok"))
    return result


@lru_cache(None)
def main_pages(sites):
    """Read the careers page and the home page of a company, and the careers page that each of them links to."""
    pages = {}
    for site in filter(None, sites):
        pages[site] = read_page(site)
        link = careers_link(pages[site]) if pages[site] else ""
        if link and link not in pages:
            pages[link] = read_page(link)
    return {url: page for url, page in pages.items() if page}


@lru_cache(None)
def further_pages(sites):
    """Read up to 10 pages that the main pages link to and that may list jobs."""
    known = main_pages(sites)
    links = [absolute(page, href) for page in known.values() for href, text in LINK.findall(page) if CAREERS.search(href + " " + text)]
    links = [link for link in dict.fromkeys(link.split("#")[0] for link in links) if link and link not in known][:10]
    with ThreadPoolExecutor(5) as pool:
        return {url: page for url, page in zip(links, pool.map(read_page, links)) if page}


def job_links(title, sites):
    """List the links that a company's own site gives to the job with exactly this title.

    Args:
        title: Job title.
        sites: Addresses of the company's careers page and home page. Either may be missing.

    Returns:
        List of addresses, not checked yet.
    """
    for read in (main_pages, further_pages):
        with _locks[sites]:  # jobs of one company are looked for at the same time, and its pages are read once
            pages = read(sites)
        for url, page in pages.items():
            if normalize(title) not in normalize(page):
                continue
            general = {address.split("#")[0] for address in (url, *filter(None, sites))}  # pages of the whole company
            strings = BeautifulSoup(page, "html.parser").find_all(string=lambda string: normalize(string) == normalize(title))
            links = [link for string in strings for link in links_beside(string, page) if link.split("#")[0] not in general]
            if links:
                return list(dict.fromkeys(links))
    return []
