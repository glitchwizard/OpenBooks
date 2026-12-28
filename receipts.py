"""Receipt evidence and user-confirmed category suggestions."""

import base64
import binascii
import hashlib
import json

from expenses import amount_in_cents, check_reviewed_matches, record, valid_category, validate_date, with_items
import chart
import ledger
import receipt_reader
from fields import TRANSACTION_DESCRIPTION_LIMIT, identifier, required_text

MAX_BYTES = 5 * 1024 * 1024
FORMATS = {b"%PDF-": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}


def initialize(db):
    # Older copies required three final values even for a document awaiting review.
    # This migration runs inside the application's atomic startup transaction.
    old = {r[1] for r in db.execute("PRAGMA table_info(receipts)")}
    upgrade = old and "revision" not in old
    if upgrade:
        db.execute("ALTER TABLE receipts RENAME TO receipts_before_review")
    db.execute("""
        CREATE TABLE IF NOT EXISTS receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paid_on TEXT, vendor TEXT, cents INTEGER CHECK (cents > 0),
            extension TEXT, attachment BLOB, file_hash BLOB UNIQUE,
            expense_id INTEGER UNIQUE REFERENCES expenses(id),
            revision INTEGER NOT NULL DEFAULT 1, filename TEXT, source_ref TEXT UNIQUE,
            source_version INTEGER REFERENCES source_revisions(version),
            CHECK (expense_id IS NULL OR (paid_on IS NOT NULL AND vendor IS NOT NULL AND cents IS NOT NULL))
        )
    """)
    if upgrade:
        db.execute("""INSERT INTO receipts(id,paid_on,vendor,cents,extension,attachment,file_hash,expense_id)
                      SELECT id,paid_on,vendor,cents,extension,attachment,file_hash,expense_id
                      FROM receipts_before_review""")
        db.execute("DROP TABLE receipts_before_review")
    if "link_origin" not in old:
        # Existing links have no reliable record of the action that made them.
        db.execute("""ALTER TABLE receipts ADD COLUMN link_origin TEXT
                      CHECK (link_origin IS NULL OR
                             (expense_id IS NOT NULL AND link_origin IN ('match', 'create')))""")
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account TEXT NOT NULL, memo TEXT NOT NULL, normalized TEXT NOT NULL, category TEXT NOT NULL,
            UNIQUE(account, normalized)
        )
    """)


def details(fields):
    day = fields.get("paid_on")
    if day not in (None, ""):
        validate_date(day)
    cents = None if fields.get("amount") in (None, "") else amount_in_cents(fields["amount"])
    vendor = None if fields.get("vendor") in (None, "") else required_text(fields, "vendor", 100)
    return day or None, vendor, cents


def insert(db, values, data=None, filename=None, ref=None, version=None):
    extension = fingerprint = None
    if data is not None:
        extension = next((ext for sig, ext in FORMATS.items() if data.startswith(sig)), None)
        if not extension or len(data) > MAX_BYTES:
            raise ValueError("Choose a PDF, PNG or JPEG of at most 5 MB.")
        fingerprint = hashlib.sha256(data).digest()
        if db.execute("SELECT 1 FROM receipts WHERE file_hash = ?", (fingerprint,)).fetchone():
            raise ValueError("That file is already in Receipts.")
    if not (data or any(values) or ref):
        raise ValueError("Add a document or at least one proposed detail.")
    return db.execute("""
        INSERT INTO receipts(paid_on,vendor,cents,extension,attachment,file_hash,filename,source_ref,source_version)
        VALUES (?,?,?,?,?,?,?,?,?)
    """, (*values, extension, data, fingerprint, filename, ref, version)).lastrowid


def add(db, fields):
    data = filename = None
    if fields.get("file") is not None:
        try:
            data = base64.b64decode(fields["file"], validate=True)
        except (binascii.Error, ValueError, TypeError) as exc:
            raise ValueError("Choose a valid receipt file.") from exc
        if fields.get("filename"):
            filename = required_text(fields, "filename", 255)
    return insert(db, details(fields), data, filename)


def copy_pending(db, fields):
    """Stage an explicit copy for review. Never change or post the source record."""
    key = identifier(fields.get("version"))
    source = db.execute("SELECT ref,payload,content FROM source_latest WHERE version=?", (key,)).fetchone()
    if not source or not source[0].startswith("receipt:"):
        raise ValueError("Refresh and choose the latest pending receipt.")
    ref, payload, content = source
    row = json.loads(payload)
    if row["status"] != "pending" or db.execute("SELECT 1 FROM receipts WHERE source_ref=?", (ref,)).fetchone():
        raise ValueError("This receipt was already reviewed or copied.")
    if row.get("sha256") != (hashlib.sha256(content).hexdigest() if content else None):
        raise ValueError("The original receipt file failed verification.")
    vendor = row.get("vendor")
    if row.get("party"):
        party = db.execute("SELECT payload FROM source_latest WHERE ref=?", (row["party"],)).fetchone()
        vendor = json.loads(party[0])["name"]
    if vendor is not None and (not isinstance(vendor, str) or not vendor.strip() or len(vendor) > 100):
        vendor = None
    insert(db, (row.get("date"), vendor, row.get("cents")), content, row.get("filename"), ref, key)


def suggestion_source(db, fields):
    """Read a verified original. A manual correction, including a cleared field, wins."""
    row = db.execute("""
        SELECT vendor, paid_on, cents, attachment, extension, file_hash
        FROM receipts WHERE id=? AND expense_id IS NULL AND revision=1 AND revision=?
    """, (identifier(fields.get("id")), identifier(fields.get("revision")))).fetchone()
    if not row or not row["attachment"]:
        raise ValueError("Choose a new pending receipt with a file.")
    if hashlib.sha256(row["attachment"]).digest() != row["file_hash"]:
        raise ValueError("Receipt file verification failed.")
    return row


def suggestions(row, page=1):
    if type(page) is not int or not 1 <= page < 2**31 - 1 or (page != 1 and row["extension"] != "pdf"):
        raise ValueError("Choose a valid receipt page.")
    values, more, message = receipt_reader.suggest(row["attachment"], row["extension"], page)
    available = {k: v for k, v in values.items() if row[k] is None}
    if more or page > 1:
        # Only the single-page response may prefill a blank field.
        return {"suggestions": {}, "page": page, "more": more,
                "page_suggestions": available, "message": message}
    return {"suggestions": available, "message": message}


def correct(db, fields):
    key = identifier(fields.get("id"))
    revision = identifier(fields.get("revision"))
    values = details(fields)
    if not db.execute("""
        UPDATE receipts SET paid_on=?,vendor=?,cents=?,revision=revision+1
        WHERE id=? AND revision=? AND expense_id IS NULL
            AND (attachment IS NOT NULL OR source_ref IS NOT NULL OR ?)
    """, (*values, key, revision, any(values))).rowcount:
        raise ValueError("Refresh and check that this receipt is pending and has a file or proposed details.")


# Use the same account as the journal, including a bank match made after purchase.
FUNDING = """
    LEFT JOIN bank_decisions d ON d.expense_id=e.id
    LEFT JOIN bank_lines b ON b.decision_id=d.id
    LEFT JOIN funding f ON f.expense=e.id
"""
AVAILABLE = """
    SELECT e.id, e.payee, e.category, e.paid_on, e.cents, e.description,
           coalesce(b.account, f.account) AS account
    FROM expenses e
""" + FUNDING + """
    WHERE NOT EXISTS (SELECT 1 FROM receipts WHERE expense_id = e.id)
"""


def listing(db):
    rows = [dict(row) for row in db.execute("""
        SELECT r.id, r.vendor, r.cents, r.paid_on, r.extension, r.filename, r.expense_id,
               r.revision, r.source_ref, r.link_origin, e.payee, e.category, e.paid_on AS expense_date,
               coalesce(b.account, f.account) AS account, s.payload AS original
        FROM receipts r LEFT JOIN expenses e ON r.expense_id = e.id
        LEFT JOIN source_revisions s ON s.version=r.source_version AND s.ref=r.source_ref
    """ + FUNDING + """
        ORDER BY r.paid_on DESC, r.id DESC
    """)]
    choices = {}
    matches = db.execute(AVAILABLE + """
          AND EXISTS (SELECT 1 FROM receipts WHERE expense_id IS NULL
                      AND paid_on = e.paid_on AND cents = e.cents)
        ORDER BY e.id
    """)
    for item in with_items(db, matches):
        choices.setdefault((item["paid_on"], item["cents"]), []).append(item)
    for row in rows:
        original = row.pop("original")
        if original:
            # Only expose text labels from the version copied, never infer local codes.
            source = json.loads(original)
            for name in ("category", "payment_account"):
                value = source.get(name)
                if isinstance(value, str) and value.strip() and "\x00" not in value:
                    row["suggested_" + name] = value
        if not row["expense_id"]:
            row["complete"] = bool(row["paid_on"] and row["cents"] and row["vendor"])
            row["choices"] = choices.get((row["paid_on"], row["cents"]), []) if row["complete"] else []
    return {"receipts": rows}


def pending(db, key, revision):
    receipt = db.execute("""SELECT paid_on,vendor,cents,revision,source_ref,source_version
                         FROM receipts WHERE id=? AND expense_id IS NULL""", (key,)).fetchone()
    if not receipt or receipt["revision"] != revision:
        raise ValueError("This receipt changed. Refresh and review the current details.")
    if not all(receipt[k] for k in ("paid_on", "cents", "vendor")):
        raise ValueError("Complete the vendor, payment date and amount before linking a purchase.")
    if receipt["source_ref"] and not db.execute(
        "SELECT 1 FROM source_latest WHERE version=?", (receipt["source_version"],)
    ).fetchone():
        raise ValueError("The original receipt changed in History. Review the source before posting.")
    return receipt


def candidates(db, receipt, near):
    return with_items(db, db.execute(AVAILABLE + """
          AND e.cents = ? AND abs(julianday(e.paid_on) - julianday(?)) <= ?
        ORDER BY abs(julianday(e.paid_on) - julianday(?)), e.paid_on, e.id
    """, (receipt["cents"], receipt["paid_on"], 7 if near else 0, receipt["paid_on"])))


def link(db, fields):
    key = identifier(fields.get("id"))
    receipt = pending(db, key, identifier(fields.get("revision", 1)))
    near = fields.get("near") is True
    available = {e["id"]: e for e in candidates(db, receipt, near)}
    if fields.get("kind") == "match":
        expense_id = identifier(fields.get("expense_id"))
        if expense_id not in available:
            raise ValueError("Choose an available purchase with the same amount in the dates reviewed.")
        if near and fields.get("expected_expense") != available[expense_id]:
            raise ValueError("Refresh and check the selected expense and both dates again.")
    elif fields.get("kind") == "create":
        check_reviewed_matches(fields, available)
        whole, part = divmod(receipt["cents"], 100)
        expense_id = record(db, {"payee": receipt["vendor"], "category": fields.get("category"),
                                 "paid_on": receipt["paid_on"], "amount": f"{whole}.{part:02}"})
        if fields.get("account", "") != "":
            ledger.assign(db, {"id": expense_id, "account": fields["account"]})
    else:
        raise ValueError("Choose a payment or create an expense.")
    db.execute("UPDATE receipts SET expense_id=?, link_origin=?, revision=revision+1 WHERE id=?",
               (expense_id, fields["kind"], key))


def unlink(db, fields):
    if not db.execute("""UPDATE receipts SET expense_id=NULL,link_origin=NULL,revision=revision+1
                         WHERE id=? AND expense_id=? AND revision=?""",
                      (identifier(fields.get("id")), identifier(fields.get("expense_id")),
                       identifier(fields.get("revision", 2)))).rowcount:
        raise ValueError("This receipt link has changed. Refresh the list.")


def rule_list(db):
    return {"rules": [dict(r) for r in db.execute(
        "SELECT id, account, memo, category FROM category_rules ORDER BY account, normalized")]}


def save_rule(db, fields):
    account = chart.check(db, fields.get("account"), "bank", "card")
    memo = required_text(fields, "memo", TRANSACTION_DESCRIPTION_LIMIT)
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
