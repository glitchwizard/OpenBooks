"""Opt-in fictional feed. One local snapshot per account, no network or credentials."""

import json
import sqlite3
import threading
from contextlib import closing
from datetime import date, timedelta

import activity
import bank
import chart
import ledger
import opening
from expenses import validate_date


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feed_status (
        account TEXT PRIMARY KEY REFERENCES chart(code), success TEXT, error TEXT, recovered TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS feed_windows (
        account TEXT REFERENCES chart(code), start TEXT, end TEXT, PRIMARY KEY(account,start,end))""")


def status(db):
    result = []
    for item in db.execute("SELECT * FROM feed_status ORDER BY account"):
        row = dict(item)
        end = None
        gaps = []
        for a, b in db.execute("SELECT start,end FROM feed_windows WHERE account=? ORDER BY start", (row["account"],)):
            if end and (date.fromisoformat(a) - date.fromisoformat(end)).days > 1:
                gaps.append([str(date.fromisoformat(end) + timedelta(days=1)),
                             str(date.fromisoformat(a) - timedelta(days=1))])
            row.setdefault("start", a)
            end = max(end or b, b)
        result.append(dict(row, end=end, gaps=gaps))
    return result


def receive(db, account, snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {"start", "end", "csv"}:
        raise ValueError("Expected a simulated snapshot with start, end and csv.")
    a, b, content = (snapshot[k] for k in ("start", "end", "csv"))
    validate_date(a)
    validate_date(b)
    if a > b:
        raise ValueError("Check the simulated period.")
    # null denotes explicit confirmation that this period contained no transactions.
    if content is not None:
        for day, memo, cents, ref, raw in bank.parse_csv(content):
            if not ref or not a <= day <= b:
                raise ValueError("Use bank IDs and dates inside the supplied period.")
            if db.execute("""SELECT 1 FROM bank_lines WHERE account=? AND source_key LIKE 'batch:%'
                          AND posted_on=? AND cents=?""", (account, day, cents)).fetchone():
                raise ValueError("Possible overlap with a manual row without an ID. Review the source.")
        bank.import_csv(db, account, content)
        opening.check_dates(db)
        ledger.sync(db, "Simulated feed")
    db.execute("INSERT OR IGNORE INTO feed_windows VALUES (?,?,?)", (account, a, b))
    db.execute("""UPDATE feed_status SET success=CURRENT_TIMESTAMP, error=NULL,
                  recovered=CASE WHEN error IS NOT NULL THEN CURRENT_TIMESTAMP ELSE recovered END
                  WHERE account=?""", (account,))


def poll(path, account, file):
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        chart.check(db, account, "bank", "card")
        db.execute("INSERT OR IGNORE INTO feed_status(account) VALUES (?)", (account,))
        db.execute("SAVEPOINT snapshot")
        try:
            with file.open("rb") as stream:
                raw = stream.read(2**20 + 1)
            if len(raw) > 2**20:
                raise ValueError("Use a smaller simulated file.")
            with activity.actor(db, "Simulated feed"):
                receive(db, account, json.loads(raw))
        except (OSError, ValueError, RecursionError) as exc:
            db.execute("ROLLBACK TO snapshot")
            error = str(exc) if isinstance(exc, ValueError) else "Snapshot unavailable"
            db.execute("UPDATE feed_status SET error=? WHERE account=?", (error, account))
        db.execute("RELEASE snapshot")


def monitor(path, account, file):
    def loop():
        while True:
            try:
                poll(path, account, file)
            except (sqlite3.Error, ValueError):
                print("Simulated feed paused. Check account and storage.", flush=True)
            threading.Event().wait(30)
    threading.Thread(target=loop, daemon=True).start()
