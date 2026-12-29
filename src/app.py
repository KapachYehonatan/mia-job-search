"""Local app: one page with the new jobs, shown in the browser. Closing the page stops the app.

Run: python -m src.app
"""
import socket
import subprocess
import sys
import time
import webbrowser
from contextlib import closing
from pathlib import Path
from threading import Thread

from flask import Flask, Response, abort, jsonify, request, send_file
from werkzeug.serving import make_server

from src import store
from src.collect import load_config
from src.leads import VISIBLE

PORT = 8766
LOG = store.DATA / "last_run.log"


def read_state(connection):
    """Collect what the page shows: the open jobs, English ones first, and the state of the last search."""
    # On the very first search every job is new, so none is marked
    leads = connection.execute(
        f"""SELECT key, title, company, city, remote, url, title_group, language, asks_hebrew, posted,
                   first_seen >= (SELECT max(started) FROM searches) AND (SELECT count(*) FROM searches) > 1 AS fresh
            FROM leads WHERE {VISIBLE}
            ORDER BY CASE language WHEN 'en' THEN 0 WHEN 'en+he' THEN 1 ELSE 2 END, date(first_seen) DESC, posted DESC, rowid DESC""").fetchall()
    last = connection.execute("""SELECT stage, date(started) = date('now', 'localtime') AS is_today FROM searches ORDER BY rowid DESC""").fetchone()
    return {"leads": [dict(row) for row in leads], "stage": last["stage"] if last else "",
            # A search that was cut off in its main part is repeated
            "searched_today": bool(last and last["is_today"] and last["stage"] != "main")}


def create_app(db_path=store.DATA / "jobs.db"):
    """Build the Flask app. Its in_use() tells whether the page is open or a search is running."""
    app = Flask(__name__)
    links = load_config()["search_links"]
    search = {"process": None}
    open_pages = set()

    def search_status():
        """Return "running", "failed" or "idle"."""
        code = search["process"].poll() if search["process"] else 0
        return "running" if code is None else "failed" if code else "idle"

    app.in_use = lambda: bool(open_pages) or search_status() == "running"

    @app.before_request
    def refuse_other_sites():
        # A website open in the same browser could also send requests to this address
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost") or (request.method == "POST" and "X-App" not in request.headers):
            abort(403)

    @app.get("/")
    def page():
        return send_file(Path(__file__).parent / "app.html", max_age=0)

    @app.get("/alive")
    def alive():
        def beat():
            # The page holds this answer open, so sending to it fails once the page is closed
            page = object()
            open_pages.add(page)
            try:
                while True:
                    yield ":\n\n"
                    time.sleep(2)
            finally:
                open_pages.discard(page)
        return Response(beat(), mimetype="text/event-stream")

    @app.get("/log")
    def log():
        return send_file(LOG, mimetype="text/plain; charset=utf-8", max_age=0) if LOG.exists() else "No search yet"

    @app.get("/api/state")
    def state():
        with closing(store.connect(db_path)) as connection:
            return jsonify(**read_state(connection), links=links, search=search_status())

    @app.post("/api/lead")
    def set_lead():
        if request.json["state"] not in ("new", "removed"):
            abort(400)
        with closing(store.connect(db_path)) as connection:
            connection.execute("UPDATE leads SET state = ? WHERE key = ?", (request.json["state"], request.json["key"]))
            connection.commit()
        return jsonify(ok=True)

    @app.post("/api/search")
    def start_search():
        if search_status() != "running":
            with open(LOG, "w", encoding="utf8") as log_file:
                search["process"] = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "src.collect"], cwd=store.ROOT,
                                                     stdout=log_file, stderr=subprocess.STDOUT)
        return jsonify(ok=True)

    return app


def wait_until_closed(in_use, grace=15):
    """Wait until the page was opened and then closed, and no search is running.

    Args:
        in_use: Function that tells whether the app is in use now.
        grace: Seconds without use before the app counts as closed, so that reloading the page does not stop it.
    """
    while not in_use():
        time.sleep(0.5)
    last_used = time.monotonic()
    while time.monotonic() - last_used < grace:
        time.sleep(0.5)
        if in_use():
            last_used = time.monotonic()


def main():
    """Run the app until its page is closed, or only open the browser when it is already running."""
    url = f"http://127.0.0.1:{PORT}"
    with socket.socket() as probe:
        running = probe.connect_ex(("127.0.0.1", PORT)) == 0
    if running:
        webbrowser.open(url)
        return
    store.DATA.mkdir(exist_ok=True)
    app = create_app()
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    webbrowser.open(url)
    print("Job search is open in the browser. Closing the page stops it, after a running search is finished.")
    wait_until_closed(app.in_use)


if __name__ == "__main__":
    main()
