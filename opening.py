"""Bring forward a verified closing day without replaying earlier income."""

import chart
import ledger
from expenses import validate_date
from statements import balance


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS cutover (
        id INTEGER PRIMARY KEY CHECK(id=1), day TEXT NOT NULL, token TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS opening_bank (
        account TEXT PRIMARY KEY REFERENCES chart(code), statement INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS outstanding (
        ref TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES chart(code), cents INTEGER NOT NULL)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS carry_once ON bank_decisions(target) WHERE kind='carry'""")


def preview(db, fields):
    day = fields.get("day")
    validate_date(day)
    chart_rows = chart.records(db)
    balances, bank, carry = {}, {}, {}
    for code, value, statement in chart.parse(fields.get("csv"), "account,balance,statement"):
        row = chart_rows.get(code)
        if not row or not row["active"] or code in balances or code in (
                "Transfers in transit", "Unassigned funding", "Undeposited payments"):
            raise ValueError("Use each mapped, active account once. Check " + code)
        if row["kind"] in ("expense", "income"):
            raise ValueError("Use balance sheet accounts for the prior close.")
        balances[code] = balance(value)
        if row["kind"] in ("bank", "card"):
            bank[code] = balance(statement)
        elif statement:
            raise ValueError("Enter statement figures only for banks and cards.")
    if fields.get("carry"):
        for code, ref, value in chart.parse(fields["carry"], "account,reference,amount"):
            cents = balance(value)
            if code not in bank or not ref or len(ref) > 80 or ref in carry or not cents:
                raise ValueError("Check outstanding amounts, accounts and unique references.")
            carry[ref] = (code, cents)
    for code, statement in bank.items():
        pending = sum(v for k, v in carry.values() if k == code)
        if statement + pending != balances[code]:
            raise ValueError(f"{code} statement plus outstanding items must equal its book balance.")
    if sum(balances.values()) or not any(balances.values()):
        raise ValueError("Enter a nonzero opening with equal total debits and credits.")
    token = chart.fingerprint([day, balances, bank, carry])
    prior = db.execute("SELECT token FROM cutover").fetchone()
    if prior and prior[0] != token:
        raise ValueError("Opening already recorded. Restore the pre-import copy to start over.")
    if not prior and any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                         for t in ("journal", "bank_lines", "statements", "invoices", "receipts", "time_entries")):
        raise ValueError("Bring openings into a fresh set of books before entering transactions.")
    review = chart.fingerprint([token, {code: chart_rows[code] for code in balances}])
    return dict(day=day, balances=balances, bank=bank, carry=carry, token=review, identity=token, saved=bool(prior))


def apply(db, fields):
    result = preview(db, fields)
    if fields.get("token") != result["token"]:
        raise ValueError("Preview these balances first.")
    if result["saved"]:
        return
    db.execute("INSERT INTO cutover VALUES (1,?,?)", (result["day"], result["identity"]))
    db.executemany("INSERT INTO opening_bank VALUES (?,?)", result["bank"].items())
    db.executemany("INSERT INTO outstanding VALUES (?,?,?)",
                   [(ref, *pair) for ref, pair in result["carry"].items()])
    ledger.post(db, "Opening", result["day"], "Prior close", "Verified opening balances",
                {k: v for k, v in result["balances"].items() if v})


def check_dates(db):
    day = db.execute("SELECT day FROM cutover").fetchone()
    if not day:
        return
    for table, column in (("bank_lines", "posted_on"), ("expenses", "paid_on"), ("payments", "paid_on"),
                          ("statements", "ended_on")):
        if db.execute(f"SELECT 1 FROM {table} WHERE {column}<=? LIMIT 1", (day[0],)).fetchone():
            raise ValueError(f"Use a date after the verified close on {day[0]}.")


def available(db):
    return [dict(r) for r in db.execute("""
        SELECT o.*, t.reference AS invoice_ref, p.day AS paid_on FROM outstanding o
        LEFT JOIN earlier_payments p ON p.ref=o.ref LEFT JOIN terms t ON t.invoice=p.invoice
        WHERE NOT EXISTS (
            SELECT 1 FROM bank_decisions WHERE kind='carry' AND target=o.ref)
        ORDER BY o.ref""")]
