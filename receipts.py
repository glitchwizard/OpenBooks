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
    # Rebuild legacy and single-document tables inside the atomic startup transaction.
    old = {r[1] for r in db.execute("PRAGMA table_info(receipts)")}
    single = db.execute("""
        SELECT 1 FROM pragma_index_list('receipts') AS idx
        JOIN pragma_index_info(idx.name) AS col
        WHERE idx."unique" AND col.name='expense_id'
    """).fetchone()
    upgrade = bool(old) and ("revision" not in old or single is not None)
    if upgrade:
        db.execute("ALTER TABLE receipts RENAME TO receipts_before_review")
    db.execute("""
        CREATE TABLE IF NOT EXISTS receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paid_on TEXT, vendor TEXT, cents INTEGER CHECK (cents > 0),
            extension TEXT, attachment BLOB, file_hash BLOB UNIQUE,
            expense_id INTEGER REFERENCES expenses(id),
            revision INTEGER NOT NULL DEFAULT 1, filename TEXT, source_ref TEXT UNIQUE,
            source_version INTEGER REFERENCES source_revisions(version),
            CHECK (expense_id IS NULL OR (paid_on IS NOT NULL AND vendor IS NOT NULL AND cents IS NOT NULL))
        )
    """)
    if upgrade or "link_origin" not in old:
        db.execute("""ALTER TABLE receipts ADD COLUMN link_origin TEXT
                      CHECK (link_origin IS NULL OR
                             (expense_id IS NOT NULL AND link_origin IN ('match', 'create')))""")
    if upgrade or "refund_id" not in old:
        db.execute("""ALTER TABLE receipts ADD COLUMN refund_id INTEGER REFERENCES bank_decisions(id)
                      CHECK (refund_id IS NULL OR (expense_id IS NULL AND paid_on IS NOT NULL
                             AND vendor IS NOT NULL AND cents IS NOT NULL))""")
    if upgrade or "withdrawal_id" not in old:
        db.execute("""ALTER TABLE receipts ADD COLUMN withdrawal_id INTEGER REFERENCES bank_decisions(id)
                      CHECK (withdrawal_id IS NULL OR (expense_id IS NULL AND refund_id IS NULL
                             AND paid_on IS NOT NULL AND vendor IS NOT NULL AND cents IS NOT NULL))""")
    if upgrade:
        columns = "id,paid_on,vendor,cents,extension,attachment,file_hash,expense_id"
        for name in ("revision", "filename", "source_ref", "source_version", "link_origin", "refund_id", "withdrawal_id"):
            if name in old:
                columns += "," + name
        db.execute(f"INSERT INTO receipts({columns}) SELECT {columns} FROM receipts_before_review")
        # Keep retired receipt IDs reserved after copying the rows.
        db.execute("""UPDATE sqlite_sequence SET seq = max(seq, coalesce(
                          (SELECT seq FROM sqlite_sequence WHERE name='receipts_before_review'), 0))
                      WHERE name='receipts'""")
        db.execute("DROP TABLE receipts_before_review")
    db.execute("CREATE INDEX IF NOT EXISTS receipt_withdrawal ON receipts(withdrawal_id) WHERE withdrawal_id IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS receipt_refund ON receipts(refund_id) WHERE refund_id IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS receipt_expense ON receipts(expense_id)")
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
        FROM receipts WHERE id=? AND expense_id IS NULL AND refund_id IS NULL AND withdrawal_id IS NULL AND revision=1 AND revision=?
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
        WHERE id=? AND revision=? AND expense_id IS NULL AND refund_id IS NULL AND withdrawal_id IS NULL
            AND (attachment IS NOT NULL OR source_ref IS NOT NULL OR ?)
    """, (*values, key, revision, any(values))).rowcount:
        raise ValueError("Refresh and check that this receipt is pending and has a file or proposed details.")


# Use the same account as the journal, including a bank match made after purchase.
FUNDING = """
    LEFT JOIN bank_decisions d ON d.expense_id=e.id
    LEFT JOIN bank_lines b ON b.decision_id=d.id
    LEFT JOIN funding f ON f.expense=e.id
"""
PURCHASES = """
    SELECT e.id, e.payee, e.category, e.paid_on, e.cents, e.description,
           coalesce(b.account, f.account) AS account,
           (SELECT json_group_array(json_object('id', id, 'revision', revision, 'filename', filename))
            FROM (SELECT id, revision, filename FROM receipts WHERE expense_id=e.id ORDER BY id)) AS documents
    FROM expenses e
""" + FUNDING


def card_choices(db, receipt=None, near=False, *, withdrawal=False):
    # Compare the positive receipt total to the magnitude of a reviewed card
    # decision. Keep the original signed bank amount on the linked receipt.
    column = "withdrawal_id" if withdrawal else "refund_id"
    direction = "d.kind='owner' AND b.cents<0" if withdrawal else "d.kind='refund' AND b.cents>0"
    query = f"""
        SELECT d.id, d.refund_payee AS payee, d.target AS category, b.id AS line_id,
               b.posted_on AS paid_on, abs(b.cents) AS cents, b.account, b.memo AS description, b.bank_text,
               (SELECT json_group_array(json_object('id', id, 'revision', revision, 'filename', filename))
                FROM (SELECT id, revision, filename FROM receipts WHERE {column}=d.id ORDER BY id)) AS documents
        FROM bank_decisions d JOIN bank_lines b ON b.decision_id=d.id
        JOIN chart c ON c.code=b.account
        WHERE c.kind='card' AND {direction}
    """
    if receipt is None:
        condition = """
            AND EXISTS (SELECT 1 FROM receipts WHERE expense_id IS NULL AND refund_id IS NULL AND withdrawal_id IS NULL
                        AND paid_on=b.posted_on AND cents=abs(b.cents))
            ORDER BY d.id
        """
        params = ()
    else:
        condition = """
            AND abs(b.cents)=? AND abs(julianday(b.posted_on)-julianday(?)) <= ?
            ORDER BY abs(julianday(b.posted_on)-julianday(?)), b.posted_on, d.id
        """
        params = (receipt["cents"], receipt["paid_on"], 7 if near else 0, receipt["paid_on"])
    return [dict(row, documents=json.loads(row["documents"])) for row in db.execute(query + condition, params)]


def refund_choices(db, receipt=None, near=False):
    return card_choices(db, receipt, near)


def purchase_details(db, rows):
    # Collect linked documents without multiplying an expense or exposing file contents.
    purchases = with_items(db, rows)
    for purchase in purchases:
        documents = json.loads(purchase.pop("documents"))
        if documents:
            purchase["documents"] = documents
    return purchases


def review_choices(purchases):
    return {"choices": [p for p in purchases if "documents" not in p],
            "linked_choices": [p for p in purchases if "documents" in p]}


def listing(db):
    rows = with_items(db, db.execute("""
        SELECT r.id, r.vendor, r.cents, r.paid_on, r.extension, r.filename, r.expense_id,
               r.revision, r.source_ref, r.link_origin, r.refund_id, r.withdrawal_id, e.description,
               coalesce(e.payee, rd.refund_payee) AS payee, coalesce(e.category, rd.target) AS category,
               e.paid_on AS expense_date, e.cents AS expense_cents, CASE WHEN r.refund_id IS NOT NULL THEN rb.posted_on END AS refund_date,
               CASE WHEN rb.id IS NOT NULL THEN json_object(
                   'id', rb.id, 'kind', rd.kind, 'posted_on', rb.posted_on,
                   'cents', rb.cents, 'memo', rb.memo, 'bank_text', rb.bank_text
               ) WHEN b.id IS NOT NULL THEN json_object(
                   'id', b.id, 'kind', d.kind, 'posted_on', b.posted_on,
                   'cents', b.cents, 'memo', b.memo, 'bank_text', b.bank_text
               ) END AS bank_entry,
               coalesce(b.account, f.account, rb.account) AS account, s.payload AS original
        FROM receipts r LEFT JOIN expenses e ON r.expense_id = e.id
        LEFT JOIN bank_decisions rd ON rd.id=coalesce(r.refund_id, r.withdrawal_id)
        LEFT JOIN bank_lines rb ON rb.decision_id=rd.id
        LEFT JOIN source_revisions s ON s.version=r.source_version AND s.ref=r.source_ref
    """ + FUNDING + """
        ORDER BY r.paid_on DESC, r.id DESC
    """), expense_key="expense_id")
    choices = {}
    matches = db.execute(PURCHASES + """
        WHERE EXISTS (SELECT 1 FROM receipts WHERE expense_id IS NULL AND refund_id IS NULL AND withdrawal_id IS NULL
                      AND paid_on = e.paid_on AND cents = e.cents)
        ORDER BY e.id
    """)
    for item in purchase_details(db, matches):
        choices.setdefault((item["paid_on"], item["cents"]), []).append(item)
    refunds = {}
    for item in refund_choices(db):
        refunds.setdefault((item["paid_on"], item["cents"]), []).append(item)
    withdrawals = {}
    for item in card_choices(db, withdrawal=True):
        withdrawals.setdefault((item["paid_on"], item["cents"]), []).append(item)
    for row in rows:
        if row["bank_entry"] is not None:
            row["bank_entry"] = json.loads(row["bank_entry"])
        original = row.pop("original")
        if original:
            # Only expose text labels from the version copied, never infer local codes.
            source = json.loads(original)
            for name in ("category", "payment_account"):
                value = source.get(name)
                if isinstance(value, str) and value.strip() and "\x00" not in value:
                    row["suggested_" + name] = value
        if not row["expense_id"] and not row["refund_id"] and not row["withdrawal_id"]:
            row["complete"] = bool(row["paid_on"] and row["cents"] and row["vendor"])
            key = (row["paid_on"], row["cents"])
            row.update(review_choices(choices.get(key, []) if row["complete"] else []))
            row["refund_choices"] = refunds.get(key, []) if row["complete"] else []
            row["withdrawal_choices"] = withdrawals.get(key, []) if row["complete"] else []
    return {"receipts": rows}


def pending(db, key, revision):
    receipt = db.execute("""SELECT paid_on,vendor,cents,revision,source_ref,source_version
                         FROM receipts WHERE id=? AND expense_id IS NULL AND refund_id IS NULL AND withdrawal_id IS NULL""", (key,)).fetchone()
    if not receipt or receipt["revision"] != revision:
        raise ValueError("This receipt changed. Refresh and review the current details.")
    if not all(receipt[k] for k in ("paid_on", "cents", "vendor")):
        raise ValueError("Complete the vendor, payment date and amount before linking a transaction.")
    if receipt["source_ref"] and not db.execute(
        "SELECT 1 FROM source_latest WHERE version=?", (receipt["source_version"],)
    ).fetchone():
        raise ValueError("The original receipt changed in History. Review the source before posting.")
    return receipt


def candidates(db, receipt, near, *, include_linked=False):
    rows = purchase_details(db, db.execute(PURCHASES + """
        WHERE e.cents = ? AND abs(julianday(e.paid_on) - julianday(?)) <= ?
        ORDER BY abs(julianday(e.paid_on) - julianday(?)), e.paid_on, e.id
    """, (receipt["cents"], receipt["paid_on"], 7 if near else 0, receipt["paid_on"])))
    return rows if include_linked else review_choices(rows)["choices"]


def different_amounts(db, receipt):
    """Separate review only. Never include unequal amounts in ordinary match suggestions."""
    return purchase_details(db, db.execute(PURCHASES + """
        WHERE e.cents != ? AND abs(julianday(e.paid_on) - julianday(?)) <= 7
        ORDER BY abs(julianday(e.paid_on) - julianday(?)), e.paid_on, e.id
    """, (receipt["cents"], receipt["paid_on"], receipt["paid_on"])))


def link(db, fields):
    key = identifier(fields.get("id"))
    receipt = pending(db, key, identifier(fields.get("revision", 1)))
    near = fields.get("near") is True
    kind = fields.get("kind")
    if kind in ("refund", "withdrawal"):
        column = "withdrawal_id" if kind == "withdrawal" else "refund_id"
        decision = identifier(fields.get(column))
        choices = card_choices(db, receipt, near, withdrawal=kind == "withdrawal")
        selected = next((c for c in choices if c["id"] == decision), None)
        if ("expense_id" in fields or ("refund_id" in fields and "withdrawal_id" in fields)
                or not selected or fields.get("expected_" + kind) != selected):
            raise ValueError(f"Refresh and check the card {kind}, dates and linked documents again.")
        db.execute(f"UPDATE receipts SET {column}=?, revision=revision+1 WHERE id=?", (decision, key))
        return
    if "refund_id" in fields or "withdrawal_id" in fields:
        raise ValueError("Choose just one transaction for this receipt.")
    if kind == "difference":
        expense_id = identifier(fields.get("expense_id"))
        if fields.get("acknowledge_difference") is not True:
            raise ValueError("Confirm that you verified the purchase despite the different amounts.")
        selected = next((e for e in different_amounts(db, receipt) if e["id"] == expense_id), None)
        if not selected or fields.get("expected_expense") != selected:
            raise ValueError("Refresh and check the purchase, both amounts and existing documents again.")
        db.execute("UPDATE receipts SET expense_id=?, link_origin='match', revision=revision+1 WHERE id=?",
                   (expense_id, key))
        return
    options = review_choices(candidates(db, receipt, near, include_linked=True))
    available = {e["id"]: e for e in options["choices"]}
    linked = {e["id"]: e for e in options["linked_choices"]}
    if kind == "additional":
        expense_id = identifier(fields.get("expense_id"))
        if expense_id not in linked or fields.get("expected_expense") != linked[expense_id]:
            raise ValueError("Refresh and check the purchase and its linked documents again.")
    elif kind == "match":
        expense_id = identifier(fields.get("expense_id"))
        if expense_id not in available:
            raise ValueError("Choose an available purchase with the same amount in the dates reviewed.")
        if near and fields.get("expected_expense") != available[expense_id]:
            raise ValueError("Refresh and check the selected expense and both dates again.")
    elif kind == "create":
        check_reviewed_matches(fields, available)
        check_reviewed_matches({"reviewed_matches": fields.get("reviewed_linked", [])}, linked)
        check_reviewed_matches({"reviewed_matches": fields.get("reviewed_refunds", [])},
                               [r["id"] for r in refund_choices(db, receipt, near)])
        check_reviewed_matches({"reviewed_matches": fields.get("reviewed_withdrawals", [])},
                               [r["id"] for r in card_choices(db, receipt, near, withdrawal=True)])
        whole, part = divmod(receipt["cents"], 100)
        purchase = {"payee": fields.get("payee", receipt["vendor"]), "description": fields.get("description", ""),
                    "category": fields.get("category"), "paid_on": receipt["paid_on"], "amount": f"{whole}.{part:02}"}
        if "items" in fields:
            purchase["items"] = fields["items"]
        expense_id = record(db, purchase)
        if fields.get("account", "") != "":
            ledger.assign(db, {"id": expense_id, "account": fields["account"]})
    else:
        raise ValueError("Choose a payment or create an expense.")
    db.execute("UPDATE receipts SET expense_id=?, link_origin=?, revision=revision+1 WHERE id=?",
               (expense_id, "match" if kind == "additional" else kind, key))


def unlink(db, fields):
    columns = {"refund_id", "withdrawal_id", "expense_id"}.intersection(fields)
    if len(columns) != 1:
        raise ValueError("Choose one receipt link to remove.")
    column, = columns
    if not db.execute(f"""UPDATE receipts SET {column}=NULL,link_origin=NULL,revision=revision+1
                          WHERE id=? AND {column}=? AND revision=?""",
                      (identifier(fields.get("id")), identifier(fields.get(column)),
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
