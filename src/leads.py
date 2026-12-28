"""Rules for storing found jobs (leads): which are kept, how known ones are refreshed, and when they are closed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from src.filters import ASKS_HEBREW, drop_duplicates, is_gig, is_recent, job_key, job_marks, language, title_group
from src.verify import is_expired, verify

VISIBLE = "state = 'new' AND \"check\" IN ('ok', 'unverified') AND (expires = '' OR expires >= date('now', 'localtime'))"
PARTIAL = ("drushim", "jobmaster", "janglo", "techmap")  # sites that show only part of their jobs in one search
INDIRECT = (*PARTIAL, "nbn", "secret_tel_aviv", "jobify", "himalayas", "weworkremotely", "remotive")  # sites that repeat the ads of employers


def is_current(job, config):
    """Tell whether an ad is new enough. An ad on the employer's own board counts as open for as long as it is there."""
    return not job["board"].startswith(INDIRECT) or is_recent(job, config["max_age_days"])


def select(jobs, config, seen, removed=frozenset()):
    """Keep relevant, recent, unique jobs that the user did not remove, and add their group and key."""
    grouped = [dict(job, group=title_group(job["title"], config)) for job in jobs if not is_gig(job, config)]
    recent = [job for job in grouped if job["group"] and is_current(job, config) and not is_expired(job)]
    unique = [dict(job, key=job_key(job)) for job in drop_duplicates(recent, seen)]
    return [job for job in unique if removed.isdisjoint(job_marks(job))]


def removed_marks(connection):
    """Return the marks of all jobs that the user removed."""
    return {mark for row in connection.execute("SELECT title, company, url FROM leads WHERE state = 'removed'") for mark in job_marks(row)}


def recall(connection, job):
    """Add what earlier runs learned about a job, so that a link is not checked again.

    A confirmed job gets its address, description and "ok". A dead link is trusted for two weeks and gets "bad".
    """
    row = connection.execute("""SELECT *, last_seen > date('now', '-14 day') AS lately FROM leads
                                WHERE key = :key OR url = :url ORDER BY key = :key DESC""", job).fetchone()
    if not row:
        return job
    if row["check"] == "bad" and row["lately"] and row["url"] in (job["url"], job["backup_url"]):
        return dict(job, check="bad")
    known = dict(job, text=max(job["text"], row["text"], key=len), posted=job["posted"] or row["posted"], company=job["company"] or row["company"],
                 city=job["city"] or row["city"], expires=job["expires"] or row["expires"])
    if "linkedin.com" in job["url"] and "linkedin.com" not in row["url"]:
        return dict(known, url=row["url"], backup_url=job["url"])  # keep the company's page as long as it works
    # A confirmed job may be stored under its backup address
    return dict(known, url=row["url"], check="ok") if row["check"] == "ok" and row["url"] in (job["url"], job["backup_url"]) else job


def save(connection, job):
    """Insert a job or refresh a known one.

    A job the user removed stays removed, and a link that could not be checked now keeps its last result.
    A closed job that is published again becomes new. first_seen is the time a job joined the visible list.

    Returns:
        The key under which the job is stored.
    """
    # The company may have become known only on the job's own page, and then this may be a job that another board showed too
    row = connection.execute("SELECT key FROM leads WHERE url = ?", (job["url"],)).fetchone()
    job = dict(job, key=row["key"] if row else job_key(job))
    known = connection.execute("SELECT board FROM leads WHERE key = ? AND \"check\" = 'ok' AND last_seen = date('now', 'localtime')", (job["key"],)).fetchone()
    if known and job["board"].startswith(INDIRECT) and not known["board"].startswith(INDIRECT):
        return job["key"]  # the employer's own link stays
    visible = f"SELECT 1 FROM leads WHERE key = ? AND {VISIBLE}"
    before = connection.execute(visible, (job["key"],)).fetchone()
    connection.execute(
        """INSERT INTO leads (key, title, company, city, remote, url, title_group, language, asks_hebrew, posted, expires, text, board, "check", first_seen, last_seen)
           VALUES (:key, :title, :company, :city, :remote, :url, :group, :language, :asks_hebrew, :posted, :expires, :text, :board, :check, :today, :today)
           ON CONFLICT (key) DO UPDATE SET url = excluded.url, company = excluded.company, city = excluded.city, remote = excluded.remote,
               title_group = excluded.title_group, language = excluded.language, asks_hebrew = excluded.asks_hebrew, posted = excluded.posted,
               expires = excluded.expires, text = excluded.text, board = excluded.board, last_seen = excluded.last_seen,
               "check" = CASE excluded."check" WHEN 'unknown' THEN leads."check" ELSE excluded."check" END,
               state = CASE state WHEN 'closed' THEN 'new' ELSE state END""",
        dict(job, language=language(job["title"], job["text"]), asks_hebrew=bool(ASKS_HEBREW.search(job["text"])), today=date.today().isoformat()))
    joined = not before and connection.execute(visible, (job["key"],)).fetchone() is not None
    if joined:
        connection.execute("UPDATE leads SET first_seen = datetime('now', 'localtime') WHERE key = ?", (job["key"],))
        print(f"+ {job['title']} | {job['company']} | {job['url']}", flush=True)
    connection.commit()
    return job["key"]


def close(connection, keys):
    """Take jobs off the list. They return if they are published again."""
    connection.executemany("UPDATE leads SET state = 'closed' WHERE key = ?", [(key,) for key in keys])
    connection.commit()


def close_excluded(connection, config):
    """Close the new jobs that became too old or do not fit the settings any more."""
    close(connection, [r["key"] for r in connection.execute("SELECT key, title, company, posted, board FROM leads WHERE state = 'new'")
                       if not title_group(r["title"], config) or is_gig(r, config) or not is_current(r, config)])


def close_missing(connection, found, read, listed):
    """Close the jobs that this run did not meet.

    A job that left a board which shows all its jobs is closed. For a search site, and for a board or search word
    that is not in use any more, the link is checked again.
    Boards that could not be read are left alone, and Jobify has its own reader.

    Args:
        connection: Open database.
        found: Set of the keys of the jobs met in this run.
        read: Set of the names of the boards read in this run.
        listed: Set of the names of all boards in use, including those that could not be read.

    Returns:
        Number of jobs closed.
    """
    missing = [dict(r, backup_url="") for r in connection.execute("SELECT * FROM leads WHERE state = 'new' AND \"check\" IN ('ok', 'unverified')")
               if r["key"] not in found and (r["board"] in read or r["board"] not in listed) and r["board"] != "jobify"]
    gone = [job["key"] for job in missing if job["board"] in read and not job["board"].startswith(PARTIAL)]
    doubtful = [dict(job, check="") for job in missing if job["key"] not in gone and "linkedin.com" not in job["url"]]
    with ThreadPoolExecutor(8) as pool:
        gone += [job["key"] for job in pool.map(verify, doubtful) if job["check"] == "bad"]
    gone += [job["key"] for job in missing if job["board"] == "techmap" and "linkedin.com" in job["url"]]
    close(connection, gone)
    return len(gone)
