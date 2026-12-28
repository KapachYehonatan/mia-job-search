"""One search: read all boards and sites, check the links, store each job as soon as it is confirmed, and look for more employers.

Run: python -m src.collect
"""
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date
from functools import partial

from src import store
from src.company_boards import BOARDS, load_techmap, techmap_jobs
from src.discover import discover
from src.jobify import read_jobify
from src.job_sites import SITES
from src.leads import INDIRECT, VISIBLE, close_excluded, close_missing, is_current, recall, removed_marks, save, select
from src.pages import page_jobs
from src.verify import verify


def load_config():
    """Read the project settings."""
    return json.loads((store.ROOT / "config.json").read_text(encoding="utf8"))


def read_board(name, read):
    """Read one board.

    Args:
        name: Board name, "source:slug".
        read: Function without arguments that returns the board's jobs.

    Returns:
        (board name, jobs), where jobs is None when the board could not be read.
    """
    for wait_time in (10, 40, None):  # seconds until the next try, since some sites fail for a while
        try:
            return name, [dict(job, board=name) for job in read()]
        except Exception as error:  # one broken board must not stop the run
            if wait_time:
                time.sleep(wait_time)
            else:
                print(f"  could not read {name}: {type(error).__name__} {str(error)[:80]}")
    return name, None


def list_boards(connection, config):
    """List what to read, as {board name: function that reads it}.

    Boards and careers pages without jobs are read again every 7 days.
    """
    rows = connection.execute("""SELECT source, slug, company FROM boards
                                 WHERE source != 'jobify' AND (jobs > 0 OR checked < date('now', '-7 day'))""").fetchall()
    employers = [tuple(row) for row in rows] + [("page", url, name) for name, url in config["career_pages"].items()]
    boards = {f"{source}:{slug}": partial(page_jobs, slug, company) if source == "page" else partial(BOARDS[source], slug)
              for source, slug, company in employers}
    searches = [(site, query) for query in config["queries"] for site in ("drushim", "jobmaster")]
    boards.update((f"{source}:{slug}", partial({**BOARDS, **SITES}[source], slug)) for source, slug in searches + config["extra_boards"])
    boards["techmap"] = lambda: techmap_jobs(*load_techmap(), 30)
    return boards


def collect(connection, config, boards, seen):
    """Read boards in parallel and store every job as soon as its link is confirmed.

    Args:
        connection: Open database. Only this thread writes to it.
        config: Project settings.
        boards: {board name: function that reads it}.
        seen: Jobs met so far in this run, for drop_duplicates.

    Returns:
        found: set of the job keys that were met.
        read: set of the board names that were read.
    """
    found, read, held = set(), set(), []
    removed = removed_marks(connection)

    # Links are checked in their own pool, so they don't wait behind boards that were not read yet
    with ThreadPoolExecutor(32) as readers, ThreadPoolExecutor(24) as checkers:
        reading = {readers.submit(read_board, name, function): name for name, function in boards.items()}
        # Workday is the slowest service, so it does not hold up the others
        direct = {future for future, name in reading.items() if not name.startswith((*INDIRECT, "workday"))}
        checking = set()

        def handle(jobs):
            for job in select(jobs, config, seen, removed):
                found.add(job["key"])
                job = recall(connection, job)
                if job.get("check") == "ok":
                    found.add(save(connection, job))
                elif not job.get("check"):
                    checking.add(checkers.submit(verify, job))

        while reading or checking:
            done, _ = wait({*reading, *checking}, return_when=FIRST_COMPLETED)
            for future in done & checking:
                job = future.result()
                if not is_current(job, config):  # some sites give the date only in the ad itself
                    job["check"] = "bad"
                found.add(save(connection, job))
            checking -= done
            for future in done & set(reading):
                name, jobs = future.result()
                del reading[future]
                direct.discard(future)
                if jobs is None:
                    continue
                read.add(name)
                connection.execute("UPDATE boards SET jobs = ?, checked = ? WHERE source || ':' || slug = ?", (len(jobs), date.today().isoformat(), name))
                connection.commit()
                held.append((name, jobs))
            # The ads of an employer's own board come first, so that a copy of the ad on another site is recognized as a duplicate
            ready = [item for item in held if not direct or not item[0].startswith(INDIRECT)]
            held = [item for item in held if item not in ready]
            for _, jobs in ready:
                handle(jobs)
    return found, read


def main():
    """Read everything that is known, look for new employers and read them, then read Jobify slowly."""
    sys.stdout.reconfigure(encoding="utf-8")  # Hebrew titles must not stop a run whose output goes to a file
    config, connection = load_config(), store.connect()
    search = connection.execute("INSERT INTO searches VALUES (datetime('now', 'localtime'), 'main')").lastrowid  # jobs found from now on are new
    store.add_known_boards(connection)
    close_excluded(connection, config)
    seen = defaultdict(list)
    known = list_boards(connection, config)
    found, read = collect(connection, config, known, seen)

    discover(connection, config)
    added = {name: function for name, function in list_boards(connection, config).items() if name not in known}
    added_found, added_read = collect(connection, config, added, seen)
    closed = close_missing(connection, found | added_found, read | added_read, {*known, *added})
    print(f"Read {len(read | added_read)} of {len(known) + len(added)} boards, closed {closed} jobs", flush=True)

    connection.execute("UPDATE searches SET stage = 'jobify' WHERE rowid = ?", (search,))
    connection.commit()
    read_jobify(connection, config, seen)
    connection.execute("UPDATE searches SET stage = 'done' WHERE rowid = ?", (search,))
    connection.commit()
    print(f"Open jobs: {connection.execute(f'SELECT count(*) FROM leads WHERE {VISIBLE}').fetchone()[0]}")


if __name__ == "__main__":
    main()
