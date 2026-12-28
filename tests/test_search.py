"""Tests of the rules: which jobs are kept, how employer pages are read, and how jobs are stored. Nothing here uses the network."""
from collections import defaultdict
from datetime import date, timedelta

import pytest

from src import discover, job_sites, jobify, leads, pages, store, verify
from src.collect import list_boards, load_config
from src.filters import job_key, job_marks, language, title_group
from src.job_sites import hebrew_age
from src.web import is_blocked, make_job, strip_html

CONFIG = load_config()
TODAY = date.today().isoformat()


def found(company, title, url="https://example.com/job/1", board="comeet:x", check="ok", **more):
    """Build a job as the search has it just before it is stored."""
    job = dict(make_job(company, title, "", url, **more), board=board, check=check, group="Writing")
    return dict(job, key=job_key(job))


def on_board(jobs, board, seen=None, removed=frozenset()):
    """Pass jobs of one board through the selection."""
    return leads.select([dict(job, board=board) for job in jobs], CONFIG, defaultdict(list) if seen is None else seen, removed)


@pytest.fixture
def connection(tmp_path):
    return store.connect(tmp_path / "test.db")


def visible(connection):
    return [row["url"] for row in connection.execute(f"SELECT url FROM leads WHERE {leads.VISIBLE}")]


@pytest.mark.parametrize("title, group", [
    ("Senior Editor", "Editing"), ("Proofreader (English)", "Editing"), ("עורך/ת חדשות", "Editing"), ("עורכת לשון", "Editing"),
    ("Academic Publishing Manager", "Publishing"), ("מנהל/ת הוצאה לאור", "Publishing"),
    ("עורך תוכן באנגלית לספריה הלאומית", "Editing"), ("ספרנ/ית", None), ("מוכר/ת לצומת ספרים", None), ("רכז/ת שירות בספרייה הלאומית", None),
    ("ארכיונאי/ת", None), ("מחסנאי/ת להוצאה לאור", None), ("Publisher Business Development", None), ("רכז/ת מאגרי מידע בתחום דוברות", None), ("News Reporter", "Journalism"),
    ("לערוץ חדשות דרושים/ות עורכי/ות משנה", "Editing"), ("Speechwriter", "Writing"), ("Insurance Underwriter", None), ("Grants Manager", "Writing"),
    ("Publishing Assistant (Half-Time)", "Publishing"), ("מתורגמן/ית", "Translation"), ("Head of Communications", "Communications"),
    ("Marketing & Communications Manager", None), ("דובר/ת לעירייה", "Communications"), ("מנהל/ת תקשורת שיווקית", None),
    ("Marketing Director, PR & Events", None), ("PR Director, Marketing & Communications", "Communications"), ("מומחה/ית תקשורת פנים ארגונית", "Communications"),
    ("Internal Comms, Employer Brand, Marketing & Communications", "Communications"), ("Digital & Content Director, Marketing & Communications", "Content"),
    ("Unified Communications Expert", None), ("דובר/ת אנגלית למוקד", None), ("רכז/ת קשרי חוץ במחלקה לתקשורת ודוברות", None),
    ("Social Media Manager", "Content"), ("Paid Social Lead", None), ("Interpreting Operations Coordinator", None), ("Content & Commerce Consultant", None), ("כתב.ת מדעי.ת למחלקה לתקשורת ודוברות", "Journalism"), ("נציג.ת שירות למרכז תקשורת הלקוחות", None), ("איש/ת תיעוד וכתיבה טכנית", "Writing"),
    ("לאגף הסברה, דוברות- דרוש/ה איש צוות ורכז תקשורת", "Communications"), ("מהנדס/ת תקשורת", None), ("Technical Author", "Writing"), ("Technical Documentation Coordinator", "Writing"),
    ("Network and Communications Specialist", None), ("Social Media Manager and Content Creator", "Content"), ("Video Content Creator", None),
    ("English to Hebrew Translator", "Translation"), ("Grant Writer", "Writing"), ("UX & Marketing Content Writer", "Writing"),
    ("כתב/ת טכני/ת", "Writing"), ("Content Manager", "Content"), ("מנהל/ת סושיאל ותוכן", "Content"),
    ("רכז/ת הדרכה ותוכן דיגיטלי", None), ("רכז/ת תוכן ותפעול אתר", None), ("Content Operations Manager", None), ("Learning Content Developer", None),
    ("כותב/ת תוכן הדרכה", "Writing"), ("עורך/ת תוכן דיגיטלי לאתר ולאפליקציה", "Editing"), ("מנהל/ת תוכן", "Content"),
    ("עורכ/ת דין", None), ("עורך /ת דין", None), ("Video Editor", None), ("עורך/ת וידאו", None), ("Bookkeeper", None), ("Data Engineer, Content", None),
    ("Publisher Success Manager", None), ("French Content Writer", None), ("מתרגם/ת ערבית", None), ("Accountant", None), ("כתב העת", None)])
def test_title_group(title, group):
    assert title_group(title, CONFIG) == group


def test_language():
    english = "We are looking for an experienced editor to join our growing team in Jerusalem and edit long reports every week."
    hebrew = "דרוש/ה עורך/ת תוכן מנוסה לצוות שלנו, עבודה מלאה בתל אביב, ניסיון של שנתיים לפחות בכתיבה ובעריכה של כתבות."
    assert language("Content Editor", english) == "en"
    assert language("Content Editor", "") == "en"
    assert language("Content Editor", hebrew) == "he"
    assert language("עורך/ת תוכן", hebrew + " אנגלית ברמת שפת אם") == "en+he"


def test_ai_training_gigs_and_old_ads_are_dropped():
    old = (date.today() - timedelta(days=200)).isoformat()
    jobs = [make_job("Mercor", "Copy Editor", "", "https://a.com/1"), make_job("X", "Freelance Writer - AI Trainer", "", "https://a.com/2"),
            make_job("Y", "Writer", "", "https://a.com/3", posted=old), make_job("Z", "Writer", "", "https://a.com/4", posted=TODAY)]
    assert [job["company"] for job in on_board(jobs, "drushim:x")] == ["Z"]
    assert [job["company"] for job in on_board(jobs, "comeet:y")] == ["Y", "Z"]  # still on the employer's own board


def test_duplicates():
    seen = defaultdict(list)
    first = on_board([make_job("Wix.com", "Technical Writer", "", "https://wix.com/1")], "comeet:wix", seen)
    again = on_board([make_job("Wix", "Technical Writer", "", "https://board.com/2"),  # the same job on another site
                          make_job("חברה בתחום כללי", "Technical Writer", "", "https://board.com/3"),  # may be another company
                          make_job("Gong", "Technical Writer", "", "https://board.com/4")], "drushim:x", seen)
    assert len(first) == 1 and [job["url"][-1] for job in again] == ["3", "4"]


def test_jobs_on_one_general_page_are_different_jobs():
    page = "https://paper.com/2026/jobs-0019#:~:text="
    editor, writer = make_job("Paper", "News Editor", "", page + "News%20Editor"), make_job("Paper", "Writer", "", page + "Writer")
    assert job_marks(editor).isdisjoint(job_marks(writer))


def test_employer_page(monkeypatch):
    html = """https://pub.co.il/jobs https://pub.co.il/jobs <html><header>Our Editors</header><main><article><header><h2>Copy Editor</h2></header><a href="http://pub.co.il">our site</a></article>
              <div><h3>עורך/ת ספרים</h3><a href="/jobs/77">פרטים</a></div><p>News and updates</p><!-- Lead Form Manager --><li>עדיפות לעורך/ת מנוסה</li><li>דרוש/ה עורך/ת עם ניסיון.</li><p>Why “Journalist” is a word</p></main></html>"""
    monkeypatch.setattr(pages, "read_page", lambda url: html)
    jobs = {job["title"]: job for job in pages.page_jobs("https://pub.co.il/jobs", "Pub")}
    assert set(jobs) == {"Copy Editor", "עורך/ת ספרים"}
    assert jobs["Copy Editor"]["url"] == "https://pub.co.il/jobs#:~:text=Copy%20Editor" and jobs["Copy Editor"]["check"] == "ok"
    assert jobs["עורך/ת ספרים"]["url"] == "https://pub.co.il/jobs/77"


def test_known_pages_are_not_added_again(connection, monkeypatch):
    config = dict(CONFIG, career_pages={"Pub": "https://www.pub.co.il/jobs/"})
    monkeypatch.setattr(discover, "waiting_employers", lambda *args: {"a": {"name": "A"}, "b": {"name": "B"}})
    monkeypatch.setattr(discover, "probe", lambda employer: [("page", "https://pub.co.il:443/jobs", 3), ("comeet", f"{employer['name']}/12.345", 2)])
    assert discover.discover(connection, config) == {"comeet": 2}


def test_known_boards_are_added_once(connection):
    for _ in range(2):
        store.add_known_boards(connection)
    connection.execute("DELETE FROM boards WHERE slug = 'keshet/26.009'")  # as in a database from before an update
    store.add_known_boards(connection)
    boards = list_boards(connection, CONFIG)
    assert "comeet:keshet/26.009" in boards and "page:https://hr.technion.ac.il/positions/" in boards


def test_removed_job_never_returns(connection):
    job = found("Wix", "Technical Writer")
    leads.save(connection, job)
    assert visible(connection) == [job["url"]]
    connection.execute("UPDATE leads SET state = 'removed'")
    leads.save(connection, job)
    assert visible(connection) == []
    renamed = make_job("Wix.com", "Technical Writer, Docs", "", job["url"])
    assert on_board([renamed], "comeet:x", removed=leads.removed_marks(connection)) == []


def test_repeated_search_keeps_the_full_text(connection):
    full = "דרוש/ה כותב/ת תוכן לצוות השיווק שלנו, עבודה מלאה בירושלים, ניסיון של שנתיים לפחות. נדרשת אנגלית ברמת שפת אם"
    leads.save(connection, found("A", "כותב/ת תוכן", board="drushim:x", text=full))
    again = leads.recall(connection, found("A", "כותב/ת תוכן", board="drushim:x", text=full[:50], check=""))
    leads.save(connection, again)
    assert again["check"] == "ok" and connection.execute("SELECT language FROM leads").fetchone()[0] == "en+he"


def test_employers_own_link_is_preferred(connection):
    leads.save(connection, found("Wix", "Writer", "https://wix.com/1"))
    leads.save(connection, found("Wix", "Writer", "https://drushim.co.il/2", board="drushim:writer"))
    assert visible(connection) == ["https://wix.com/1"]


def test_missing_jobs_are_closed_and_can_return(connection, monkeypatch):
    own, searched, unread = found("A", "Writer", "https://a.com/1"), found("B", "Writer", "https://b.com/2", board="drushim:x"), found("C", "Writer", "https://c.com/3", board="lever:c")
    for job in (own, searched, unread):
        leads.save(connection, job)
    monkeypatch.setattr(leads, "verify", lambda job: dict(job, check="ok"))  # the ad is still online, only not in the first results
    assert leads.close_missing(connection, found=set(), read={"comeet:x", "drushim:x"}, listed={"comeet:x", "drushim:x", "lever:c"}) == 1
    assert visible(connection) == ["https://b.com/2", "https://c.com/3"]
    leads.save(connection, own)
    assert len(visible(connection)) == 3
    # A search word that was taken out of the settings: the job stays only as long as its ad is online
    monkeypatch.setattr(leads, "verify", lambda job: dict(job, check="bad"))
    assert leads.close_missing(connection, found=set(), read={"drushim:y"}, listed={"drushim:y", "lever:c", "comeet:x"}) == 1
    assert "https://b.com/2" not in visible(connection)


def test_janglo_reads_ordinary_and_pinned_ads(monkeypatch):
    page = """<div class="prmpostkl"><a href="item/a1"><img></a><a href="item/a1"><h5>Dec 01, 2026</h5><h3>Editor</h3><h4>Join us</h4></a>
                <div class="tagsprtnewlstng"> Tel Aviv </div></div>
              <div class="regular-post"><a href="item/b2"><small>Nov 30, 2026</small><h4> Writer </h4><span class="nicebreak"> Remote </span></a></div>"""
    monkeypatch.setattr(job_sites, "fetch_page", lambda url: page)
    assert [(j["title"], j["city"], j["posted"], j["remote"], j["url"][-7:]) for j in job_sites.janglo("writing")] == [
        ("Editor", "Tel Aviv", "2026-12-01", False, "item/a1"), ("Writer", "Remote", "2026-11-30", True, "item/b2")]


def test_jobify_roles_follow_the_title_rules(connection, monkeypatch):
    connection.execute("INSERT INTO boards VALUES ('jobify', 'librarian', '', 'sitemap', '', 0)")  # stored before the rules changed
    monkeypatch.setattr(jobify, "slow_fetch", lambda url: "".join(f"<loc>{jobify.SITE}/jobs/{role}</loc>" for role in ("content-manager", "editor", "plumber")))
    assert jobify.waiting_roles(connection, CONFIG) == ["editor", "content-manager"]


def test_page_code_is_not_text():
    assert strip_html("<div><script>let a = '<b>';</script>&lt;b&gt;Edit&lt;/b&gt; books</div>") == "Edit books"


def test_details_from_the_ad():
    job = verify.complete(make_job("", "Writer", "", "https://a.com/1"), {"hiringOrganization": {"name": "IMP"}, "jobLocation": {"address": "Jerusalem, Jerusalem Area"}})
    assert (job["company"], job["city"]) == ("IMP", "Jerusalem")


def test_expired_jobs_are_hidden(connection):
    leads.save(connection, dict(found("A", "Writer"), expires="2020-01-01"))
    assert visible(connection) == []


def test_link_check(monkeypatch):
    class Page:
        status_code, url = 200, "https://jobs.com/job/12"
        text = "<html><h1>Senior <b>Editor</b></h1></html>"
    monkeypatch.setattr(verify, "fetch", lambda url: Page)
    assert verify.check_page("https://jobs.com/job/12", "Senior Editor")[0] == "ok"
    assert verify.check_page("https://jobs.com/job/12", "Junior Writer")[0] == "bad"
    assert verify.check_page("https://jobs.com/job/13", "Senior Editor")[0] == "bad"  # sent to another page
    Page.text += "<p>This position has been filled</p>"
    assert verify.check_page("https://jobs.com/job/12", "Senior Editor")[0] == "bad"


def test_broken_page_does_not_stop_the_search(monkeypatch):
    def broken_page(url, title):
        raise ValueError("not JSON")
    monkeypatch.setattr(verify, "check_page", broken_page)
    assert verify.verify(make_job("A", "Writer", "", "https://a.com/1"))["check"] == "unknown"


def test_page_for_automated_visitors_is_not_content():
    assert is_blocked("<title>Radware Page</title>" + "x" * 100_000) and is_blocked("<title>Just a moment...</title>")
    assert not is_blocked("<h1>Editor</h1>")


def test_jobify_checks_dates_and_stops_when_refused(connection, monkeypatch):
    ad = '<script type="application/ld+json">{"@type": "JobPosting", "datePosted": "%s", "validThrough": "%s"}</script>'
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    site = {"sitemap-roles.xml": f"<loc>{jobify.SITE}/jobs/editor</loc><loc>{jobify.SITE}/jobs/writer</loc><loc>{jobify.SITE}/jobs/plumber</loc>",
            "jobs/editor": "".join(f'<li class="job-item"><a href="{jobify.SITE}/jobs/{n}-in"><b>Editor {n}</b><i>Haifa</i><i>Firm</i></a></li>' for n in (1, 2)),
            "jobs/1-in": ad % (TODAY, tomorrow), "jobs/2-in": ad % (TODAY, "2020-01-01")}

    def fake_fetch(url):
        if url.endswith("/jobs/writer"):
            raise jobify.Refused
        return site[url.replace(jobify.SITE + "/", "")]
    monkeypatch.setattr(jobify, "slow_fetch", fake_fetch)
    jobify.read_jobify(connection, CONFIG, defaultdict(list))
    assert visible(connection) == [f"{jobify.SITE}/jobs/1-in"]
    checked = {r["slug"]: r["checked"] for r in connection.execute("SELECT slug, checked FROM boards WHERE source = 'jobify'")}
    assert checked == {"editor": TODAY, "writer": ""}  # the refused page comes first next time


def test_hebrew_age():
    assert hebrew_age("פורסם לפני 4 שעות") == TODAY
    assert hebrew_age("פורסם לפני 3 ימים") == (date.today() - timedelta(days=3)).isoformat()
    assert hebrew_age("") == ""
