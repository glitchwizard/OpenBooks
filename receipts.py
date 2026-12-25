"""Receipt evidence and user-confirmed category suggestions."""

import base64
import binascii
import hashlib

from expenses import amount_in_cents, check_reviewed_matches, record, valid_category, validate_date
import chart
from fields import identifier, required_text

MAX_BYTES = 5 * 1024 * 1024
FORMATS = {b"%PDF-": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paid_on TEXT NOT NULL, vendor TEXT NOT NULL, cents INTEGER NOT NULL CHECK (cents > 0),
            extension TEXT, attachment BLOB, file_hash BLOB UNIQUE,
            expense_id INTEGER UNIQUE REFERENCES expenses(id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account TEXT NOT NULL, memo TEXT NOT NULL, normalized TEXT NOT NULL, category TEXT NOT NULL,
            UNIQUE(account, normalized)
        )
    """)


def add(db, fields):
    day = fields.get("paid_on")
    validate_date(day)
    cents = amount_in_cents(fields.get("amount"))
    vendor = required_text(fields, "vendor", 100)
    data = extension = fingerprint = None
    encoded = fields.get("file")
    if encoded is not None:
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError, TypeError) as exc:
            raise ValueError("Choose a valid receipt file.") from exc
        extension = next((ext for sig, ext in FORMATS.items() if data.startswith(sig)), None)
        if not extension or len(data) > MAX_BYTES:
            raise ValueError("Choose a PDF, PNG or JPEG of at most 5 MB.")
        fingerprint = hashlib.sha256(data).digest()
        if db.execute("SELECT 1 FROM receipts WHERE file_hash = ?", (fingerprint,)).fetchone():
            raise ValueError("That file is already in Receipts.")
    db.execute("""
        INSERT INTO receipts(paid_on, vendor, cents, extension, attachment, file_hash) VALUES (?, ?, ?, ?, ?, ?)
    """, (day, vendor, cents, extension, data, fingerprint))


def listing(db):
    rows = [dict(row) for row in db.execute("""
        SELECT r.id, r.vendor, r.cents, r.paid_on, r.extension, r.expense_id, e.payee, e.category
        FROM receipts r LEFT JOIN expenses e ON r.expense_id = e.id
        ORDER BY r.paid_on DESC, r.id DESC
    """)]
    choices = {}
    for item in db.execute("""
        SELECT e.id, e.payee, e.category, e.paid_on, e.cents, e.description FROM expenses e
        WHERE NOT EXISTS (SELECT 1 FROM receipts WHERE expense_id = e.id)
          AND EXISTS (SELECT 1 FROM receipts WHERE expense_id IS NULL
                      AND paid_on = e.paid_on AND cents = e.cents)
        ORDER BY id
    """):
        choices.setdefault((item["paid_on"], item["cents"]), []).append(dict(item))
    for row in rows:
        if not row["expense_id"]:
            row["choices"] = choices.get((row["paid_on"], row["cents"]), [])
    return {"receipts": rows}


def link(db, fields):
    key = identifier(fields.get("id"))
    receipt = db.execute("SELECT * FROM receipts WHERE id = ? AND expense_id IS NULL", (key,)).fetchone()
    if not receipt:
        raise ValueError("Receipt unavailable. Refresh and check its current link.")
    available = {row[0] for row in db.execute("""
        SELECT id FROM expenses e WHERE paid_on = ? AND cents = ?
          AND NOT EXISTS (SELECT 1 FROM receipts WHERE expense_id = e.id)
    """, (receipt["paid_on"], receipt["cents"]))}
    if fields.get("kind") == "match":
        expense_id = identifier(fields.get("expense_id"))
        if expense_id not in available:
            raise ValueError("Choose an available payment with the same date and amount.")
    elif fields.get("kind") == "create":
        check_reviewed_matches(fields, available)
        whole, part = divmod(receipt["cents"], 100)
        expense_id = record(db, {"payee": receipt["vendor"], "category": fields.get("category"),
                                 "paid_on": receipt["paid_on"], "amount": f"{whole}.{part:02}"})
    else:
        raise ValueError("Choose a payment or create an expense.")
    db.execute("UPDATE receipts SET expense_id = ? WHERE id = ?", (expense_id, key))


def unlink(db, fields):
    if not db.execute("UPDATE receipts SET expense_id = NULL WHERE id = ? AND expense_id = ?",
                      (identifier(fields.get("id")), identifier(fields.get("expense_id")))).rowcount:
        raise ValueError("This receipt link has changed. Refresh the list.")


def rule_list(db):
    return {"rules": [dict(r) for r in db.execute(
        "SELECT id, account, memo, category FROM category_rules ORDER BY account, normalized")]}


def save_rule(db, fields):
    account = chart.check(db, fields.get("account"), "bank", "card")
    memo = required_text(fields, "memo", 200)
    category = valid_category(fields.get("category"), db)
    if "id" in fields:
        remove_rule(db, fields)
    if db.execute("SELECT 1 FROM category_rules WHERE account = ? AND normalized = ?",
                  (account, memo.casefold())).fetchone():
        raise ValueError("A rule already exists for that account and description.")
    db.execute("INSERT INTO category_rules(account, memo, normalized, category) VALUES (?, ?, ?, ?)",
               (account, memo, memo.casefold(), category))


def remove_rule(db, fields):
    if not db.execute("DELETE FROM category_rules WHERE id = ?", (identifier(fields.get("id")),)).rowcount:
        raise ValueError("The rule has changed. Refresh the list.")
