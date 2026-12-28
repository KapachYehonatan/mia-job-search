"""SQLite storage: company boards, probed employers, found jobs and past searches."""
import csv
import sqlite3
from pathlib import Path

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data"  # Git ignores this folder, so updates never touch it
KNOWN_BOARDS = Path(__file__).parent / "known_boards.csv"
SCHEMA = """
CREATE TABLE IF NOT EXISTS boards (
    source TEXT, slug TEXT, company TEXT, origin TEXT, checked TEXT, jobs INTEGER,
    PRIMARY KEY (source, slug));
CREATE TABLE IF NOT EXISTS probed (company TEXT PRIMARY KEY, probed_on TEXT);
CREATE TABLE IF NOT EXISTS leads (
    key TEXT PRIMARY KEY, title TEXT, company TEXT, city TEXT, remote INTEGER, url TEXT, title_group TEXT, language TEXT,
    asks_hebrew INTEGER, posted TEXT, expires TEXT, text TEXT, board TEXT, "check" TEXT, state TEXT DEFAULT 'new',
    first_seen TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS searches (started TEXT, stage TEXT);
"""


def connect(path=DATA / "jobs.db"):
    """Open the database, and create its tables on first use."""
    Path(path).parent.mkdir(exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def add_known_boards(connection):
    """Add the boards of known_boards.csv that the database lacks: all of them on first use, later those that an update brought."""
    with open(KNOWN_BOARDS, encoding="utf8", newline="") as file:
        connection.executemany("INSERT OR IGNORE INTO boards VALUES (:source, :slug, :company, 'known', '', :jobs)", csv.DictReader(file))
    connection.commit()
