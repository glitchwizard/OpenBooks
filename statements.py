"""Statement reconciliation and a traceable spending schedule."""

import re
from collections import defaultdict

from expenses import amount_in_cents, validate_date
import chart
from fields import identifier, selection


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS statements (
            id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, ended_on TEXT NOT NULL,
            opening INTEGER NOT NULL, closing INTEGER NOT NULL, UNIQUE(account, ended_on)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS cleared (
            line_id INTEGER PRIMARY KEY REFERENCES bank_lines(id),
            statement_id INTEGER NOT NULL REFERENCES statements(id)
        )
    """)


def balance(text):
    if not isinstance(text, str):
        raise ValueError("Enter a balance.")
    if re.fullmatch(r"-?0{1,9}(?:\.0{1,2})?", text):
        return 0
    return -amount_in_cents(text[1:]) if text.startswith("-") else amount_in_cents(text)


def history(db, account):
    return [dict(r) for r in db.execute("""
        SELECT s.*, count(c.line_id) AS entries FROM statements s
        LEFT JOIN cleared c ON c.statement_id = s.id
        WHERE s.account = ? GROUP BY s.id ORDER BY s.ended_on DESC
    """, (chart.check(db, account, "bank", "card"),))]


def reconcile_data(db, account):
    statements = history(db, account)
    lines = db.execute("""
        SELECT b.id, b.posted_on, b.memo, b.cents, c.statement_id, b.decision_id, d.id AS deposit_id
        FROM bank_lines b LEFT JOIN deposit_links d ON d.line_id = b.id
        LEFT JOIN cleared c ON c.line_id = b.id
        WHERE b.account = ? AND (b.decision_id IS NOT NULL OR d.id IS NOT NULL)
        ORDER BY b.posted_on, b.id
    """, (account,))
    return {"history": statements, "lines": [dict(r) for r in lines]}


def finish(db, fields):
    account = chart.check(db, fields.get("account"), "bank", "card")
    end = fields.get("ended_on")
    validate_date(end)
    opening = balance(fields.get("opening"))
    closing = balance(fields.get("closing"))
    current = reconcile_data(db, account)
    prior = current["history"]
    if prior and (prior[0]["ended_on"] >= end or prior[0]["closing"] != opening):
        raise ValueError("Use the previous closing balance and a later statement date.")
    eligible = {r["id"]: r for r in current["lines"] if not r["statement_id"] and r["posted_on"] <= end}
    ids = selection(fields.get("entries"), allow_empty=True)
    if any(key not in eligible for key in ids):
        raise ValueError("A selection is unavailable. Check the account, date and cleared entries.")
    if opening + sum(eligible[key]["cents"] for key in ids) != closing:
        raise ValueError("The difference must be exactly $0.00 before finishing.")
    key = db.execute("INSERT INTO statements(account, ended_on, opening, closing) VALUES (?, ?, ?, ?)",
                     (account, end, opening, closing)).lastrowid
    db.executemany("INSERT INTO cleared(statement_id, line_id) VALUES (?, ?)", [(key, i) for i in ids])


def reopen(db, fields):
    prior = history(db, fields.get("account"))
    key = identifier(fields.get("id"))
    if not prior or prior[0]["id"] != key:
        raise ValueError("Only the latest statement in this account can be reopened.")
    db.execute("DELETE FROM cleared WHERE statement_id=?", (key,))
    db.execute("DELETE FROM statements WHERE id=?", (key,))


def spending(db, start, end):
    validate_date(start)
    validate_date(end)
    if start > end:
        raise ValueError("The start date must be on or before the end date.")
    rows = [dict(r) for r in db.execute("""
        SELECT e.*, b.account FROM expenses e
        LEFT JOIN bank_decisions d ON d.expense_id = e.id
        LEFT JOIN bank_lines b ON b.decision_id = d.id
        WHERE e.paid_on BETWEEN ? AND ? ORDER BY e.paid_on DESC, e.id DESC
    """, (start, end))]
    totals = defaultdict(int)
    for r in rows:
        totals[r["category"]] += r["cents"]
    return {"start": start, "end": end, "expenses": rows, "categories_total": totals,
            "total": sum(totals.values())}
