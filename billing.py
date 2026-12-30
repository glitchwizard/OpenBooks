"""Time-based invoices, applied payments and independent deposit links."""

from datetime import date

import chart
from expenses import amount_in_cents, validate_date
from fields import TIME_DESCRIPTION_LIMIT, identifier, required_text, selection


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT NOT NULL,
            issued_on TEXT NOT NULL, voided INTEGER NOT NULL DEFAULT 0
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS time_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT NOT NULL, worked_on TEXT NOT NULL,
            description TEXT NOT NULL, minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 1440),
            rate INTEGER NOT NULL CHECK (rate > 0), cents INTEGER NOT NULL CHECK (cents > 0),
            invoice_id INTEGER REFERENCES invoices(id), revision INTEGER NOT NULL DEFAULT 1
        )
    """)
    if "revision" not in {row[1] for row in db.execute("PRAGMA table_info(time_entries)")}:
        db.execute("ALTER TABLE time_entries ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    db.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            paid_on TEXT NOT NULL, cents INTEGER NOT NULL CHECK (cents > 0)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS voided_items (
            invoice_id INTEGER NOT NULL REFERENCES invoices(id), id INTEGER NOT NULL,
            worked_on TEXT NOT NULL, description TEXT NOT NULL, minutes INTEGER NOT NULL,
            rate INTEGER NOT NULL, cents INTEGER NOT NULL, PRIMARY KEY(invoice_id, id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS deposit_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
            line_id INTEGER NOT NULL UNIQUE REFERENCES bank_lines(id)
        )
    """)
    db.execute("""CREATE TABLE IF NOT EXISTS terms (
        invoice INTEGER PRIMARY KEY REFERENCES invoices(id), due TEXT, reference TEXT UNIQUE,
        brought INTEGER, disputed INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS earlier_payments (
        invoice INTEGER REFERENCES invoices(id), day TEXT NOT NULL, cents INTEGER NOT NULL)""")
    earlier = {r[1] for r in db.execute("PRAGMA table_info(earlier_payments)")}
    if "ref" not in earlier:
        db.execute("ALTER TABLE earlier_payments ADD COLUMN ref TEXT REFERENCES outstanding(ref)")
    if "applied_on" not in earlier:
        db.execute("ALTER TABLE earlier_payments ADD COLUMN applied_on TEXT")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS earlier_ref ON earlier_payments(ref)")
    db.execute("""CREATE TABLE IF NOT EXISTS invoice_income (
        invoice INTEGER PRIMARY KEY REFERENCES invoices(id), account TEXT NOT NULL REFERENCES chart(code))""")
    # Keep the original payment ID and first invoice for existing deposit links.
    # Allocations are authoritative for balances, including legacy single payments.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='payment_allocations'").fetchone():
        db.execute("""CREATE TABLE payment_allocations (
            payment_id INTEGER NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            cents INTEGER NOT NULL CHECK(cents > 0),
            PRIMARY KEY(payment_id,invoice_id))""")
        db.execute("INSERT INTO payment_allocations SELECT id,invoice_id,cents FROM payments")
    db.execute("CREATE INDEX IF NOT EXISTS allocations_by_invoice ON payment_allocations(invoice_id)")
    db.execute("""CREATE VIEW IF NOT EXISTS payment_summary AS
        SELECT p.*, (SELECT group_concat(invoice_id, ', ') FROM payment_allocations
                     WHERE payment_id=p.id) AS invoice_numbers FROM payments p""")
    db.execute("CREATE INDEX IF NOT EXISTS payment_invoice ON payments(invoice_id)")
    db.execute("CREATE INDEX IF NOT EXISTS work_invoice ON time_entries(invoice_id)")


def save_time(db, fields):
    customer = required_text(fields, "customer", 100)
    description = required_text(fields, "description", TIME_DESCRIPTION_LIMIT)
    worked = fields.get("worked_on")
    validate_date(worked)
    minutes = fields.get("minutes")
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("Enter 1 to 1,440 whole minutes.")
    rate = amount_in_cents(fields.get("rate"))
    # Round a positive fractional cent once, per entry, using half-up rounding.
    cents = (rate * minutes + 30) // 60
    if not 1 <= cents <= 99_999_999_999:
        raise ValueError("The line amount must be between $0.01 and $999,999,999.99.")
    values = (customer, worked, description, minutes, rate, cents)
    if "id" not in fields:
        return db.execute("""
            INSERT INTO time_entries(customer, worked_on, description, minutes, rate, cents)
            VALUES (?, ?, ?, ?, ?, ?)
        """, values).lastrowid
    elif not db.execute("""
        UPDATE time_entries SET customer=?, worked_on=?, description=?, minutes=?, rate=?, cents=?,
            revision = revision + 1
        WHERE id=? AND invoice_id IS NULL AND revision=?
        AND NOT EXISTS (SELECT 1 FROM restored_work w WHERE w.local_id=time_entries.id AND time_entries.customer!=?)
    """, (*values, identifier(fields["id"]), identifier(fields.get("revision", 1)), customer)).rowcount:
        raise ValueError("This time entry changed or was billed. Refresh and review it before editing.")


def income_account(db, invoice, fields):
    account = chart.check(db, fields.get("income", "Services"), "income")
    db.execute("INSERT INTO invoice_income VALUES (?,?)", (invoice, account))


def issue(db, fields):
    issued = fields.get("issued_on")
    validate_date(issued)
    customer = required_text(fields, "customer", 100)
    ids = selection(fields.get("entries"))
    # A rate or description can change without changing the total. Forms from
    # before the upgrade can only confirm entries that have never been edited.
    revisions = fields.get("revisions", {})
    if not isinstance(revisions, dict):
        raise ValueError("Refresh and review the selected time entries.")
    invoice = db.execute("INSERT INTO invoices(customer, issued_on) VALUES (?, ?)", (customer, issued)).lastrowid
    due = fields.get("due") or None
    if due:
        validate_date(due)
        if due < issued:
            raise ValueError("The due date cannot precede the issue date.")
        db.execute("INSERT INTO terms(invoice,due) VALUES (?,?)", (invoice, due))
    income_account(db, invoice, fields)
    for key in ids:
        revision = identifier(revisions.get(str(key), 1))
        if not db.execute("""
            UPDATE time_entries SET invoice_id = ? WHERE id = ? AND invoice_id IS NULL
                AND customer = ? AND worked_on <= ? AND revision = ?
        """, (invoice, key, customer, issued, revision)).rowcount:
            raise ValueError("Refresh and check the customer, invoice date and selected time entries.")
    if invoice_total(db, invoice) != fields.get("expected_cents"):
        raise ValueError("The amount changed. Refresh and review the entries again.")


def invoice_total(db, key):
    prior = db.execute("""SELECT brought - coalesce((SELECT sum(cents) FROM earlier_payments
        WHERE invoice=?),0) FROM terms WHERE invoice=? AND brought IS NOT NULL""", (key, key)).fetchone()
    if prior:
        return prior[0]
    return db.execute("SELECT coalesce(sum(cents), 0) FROM time_entries WHERE invoice_id=?", (key,)).fetchone()[0]


def void(db, fields):
    key = identifier(fields.get("id"))
    if db.execute("SELECT 1 FROM terms WHERE invoice=? AND brought IS NOT NULL", (key,)).fetchone():
        raise ValueError("An imported opening item cannot release time entries.")
    if db.execute("SELECT 1 FROM payment_allocations WHERE invoice_id = ?", (key,)).fetchone():
        raise ValueError("Remove applied payments before voiding this invoice.")
    if not db.execute("UPDATE invoices SET voided = 1 WHERE id = ? AND voided = 0", (key,)).rowcount:
        raise ValueError("This invoice is unavailable.")
    # Keep the original invoice readable after its time is edited or billed again.
    db.execute("""
        INSERT INTO voided_items(invoice_id, id, worked_on, description, minutes, rate, cents)
        SELECT invoice_id, id, worked_on, description, minutes, rate, cents
        FROM time_entries WHERE invoice_id = ?
    """, (key,))
    db.execute("UPDATE time_entries SET invoice_id = NULL WHERE invoice_id = ?", (key,))


def pay(db, fields):
    paid_on = fields.get("paid_on")
    validate_date(paid_on)
    total = amount_in_cents(fields.get("amount"))
    if "allocations" in fields and ("invoice_id" in fields or "expected_balance" in fields):
        raise ValueError("Choose one invoice or supply separate allocations.")
    parts = fields.get("allocations", [fields])
    if not isinstance(parts, list) or not parts or any(not isinstance(p, dict) for p in parts):
        raise ValueError("Allocate the payment to at least one open invoice.")
    keys = selection([p.get("invoice_id") for p in parts])
    amounts = [amount_in_cents(p.get("amount")) for p in parts]
    if sum(amounts) != total:
        raise ValueError("The amounts applied must add up to the payment received.")

    customer = None
    for key, amount, part in zip(keys, amounts, parts):
        invoice = db.execute("SELECT issued_on,customer FROM invoices WHERE id=? AND voided=0", (key,)).fetchone()
        if not invoice or paid_on < invoice[0]:
            raise ValueError("Choose an open invoice and a date on or after it was issued.")
        if customer is not None and customer != invoice[1]:
            raise ValueError("Apply a payment only to invoices for the same customer.")
        customer = invoice[1]
        paid = db.execute("SELECT coalesce(sum(cents),0) FROM payment_allocations WHERE invoice_id=?",
                          (key,)).fetchone()[0]
        balance = invoice_total(db, key) - paid
        expected = part.get("expected_balance")
        if type(expected) is not int or expected != balance:
            raise ValueError("Refresh and check the current invoice balance before recording a payment.")
        if amount > balance:
            raise ValueError("The payment exceeds the remaining balance.")
    payment = db.execute("INSERT INTO payments(invoice_id, paid_on, cents) VALUES (?, ?, ?)",
                         (keys[0], paid_on, total)).lastrowid
    db.executemany("INSERT INTO payment_allocations VALUES (?,?,?)",
                   [(payment, key, amount) for key, amount in zip(keys, amounts)])


def remove_payment(db, fields):
    if not db.execute("""
        DELETE FROM payments WHERE id = ?
          AND NOT EXISTS (SELECT 1 FROM deposit_links WHERE payment_id = payments.id)
    """, (identifier(fields.get("id")),)).rowcount:
        raise ValueError("Check the payment and unlink any matched deposit in Bank review first.")


def payments_available(db):
    return db.execute("""
        SELECT p.id, p.invoice_id, p.invoice_numbers, i.customer, p.paid_on, p.cents
        FROM payment_summary p JOIN invoices i ON i.id = p.invoice_id
        WHERE NOT EXISTS (SELECT 1 FROM deposit_links d WHERE d.payment_id = p.id)
        ORDER BY p.id
    """)


def listing(db):
    invoices = {r["id"]: {**dict(r), "entries": [], "payments": [], "total": 0, "balance": 0}
                for r in db.execute("SELECT * FROM invoices ORDER BY issued_on DESC, id DESC")}
    for term in db.execute("SELECT * FROM terms"):
        inv = invoices[term["invoice"]]
        inv.update(dict(term))
        if term["brought"]:
            inv["total"] = inv["balance"] = term["brought"]
            inv["earlier"] = []
    for row in db.execute("SELECT invoice, account FROM invoice_income"):
        invoices[row[0]]["income"] = row[1]
    for payment in db.execute("""
        SELECT p.*, b.account, b.id AS line, b.posted_on, c.statement_id
        FROM earlier_payments p LEFT JOIN bank_decisions d ON d.kind='carry' AND d.target=p.ref
        LEFT JOIN bank_lines b ON b.decision_id=d.id LEFT JOIN cleared c ON c.line_id=b.id ORDER BY day
    """):
        inv = invoices[payment["invoice"]]
        inv["earlier"].append(dict(payment))
        inv["balance"] -= payment["cents"]
    unbilled = []
    for row in db.execute("SELECT * FROM voided_items ORDER BY worked_on DESC, id DESC"):
        invoice = invoices[row["invoice_id"]]
        invoice["entries"].append(dict(row))
        invoice["total"] += row["cents"]
    for row in db.execute("SELECT * FROM time_entries ORDER BY worked_on DESC, id DESC"):
        if row["invoice_id"] is None:
            unbilled.append(dict(row))
        else:
            invoice = invoices[row["invoice_id"]]
            invoice["entries"].append(dict(row))
            invoice["total"] += row["cents"]
            invoice["balance"] += row["cents"]
    for row in db.execute("""
        SELECT p.id, a.invoice_id, a.cents, p.paid_on, p.cents AS total_cents, p.invoice_numbers,
               l.account, l.memo FROM payment_summary p JOIN payment_allocations a ON a.payment_id=p.id
        LEFT JOIN deposit_links d ON d.payment_id = p.id LEFT JOIN bank_lines l ON l.id = d.line_id
        ORDER BY p.paid_on DESC, p.id DESC
    """):
        invoice = invoices[row["invoice_id"]]
        invoice["payments"].append(dict(row))
        invoice["balance"] -= row["cents"]
    return {"invoices": list(invoices.values()), "unbilled": unbilled}


def bring_forward(db, fields):
    close = db.execute("SELECT day FROM cutover").fetchone()
    if not close:
        raise ValueError("Verify the opening balances first.")
    ref = required_text(fields, "reference", 80)
    customer = required_text(fields, "customer", 100)
    day = fields.get("issued_on")
    validate_date(day)
    due = fields.get("due") or None
    if due:
        validate_date(due)
    if day > close[0] or (due and due < day):
        raise ValueError("Check the issue date against the opening and due dates.")
    if db.execute("SELECT 1 FROM terms WHERE reference=?", (ref,)).fetchone():
        raise ValueError("This reference has already been brought forward.")
    cents = amount_in_cents(fields.get("amount"))
    history = []
    if fields.get("history"):
        text = fields["history"]
        prefix = text.lstrip("\ufeff") if isinstance(text, str) else ""
        headers = ("date,amount,reference,applied_on", "date,amount,reference")
        header = next((h for h in headers if prefix.startswith(h)), "date,amount")
        for paid, amount, *details in chart.parse(text, header):
            validate_date(paid)
            outstanding = (details[0] if details else "") or None
            applied = details[1] if len(details) == 2 else None
            if applied is not None:
                validate_date(applied)
                if not max(day, paid) <= applied <= close[0]:
                    raise ValueError("Apply the payment on or after both receipt and issue, through the prior close.")
            elif paid < day:
                raise ValueError("For a payment before issue, include the verified applied_on date.")
            elif paid > close[0]:
                raise ValueError("Earlier payments must be received by the prior close.")
            paid_cents = amount_in_cents(amount)
            if outstanding and (any(row[2] == outstanding for row in history) or not db.execute("""
                SELECT 1 FROM outstanding o JOIN chart c ON c.code=o.account
                WHERE c.kind='bank' AND o.ref=? AND o.cents=? AND NOT EXISTS
                (SELECT 1 FROM earlier_payments WHERE ref=o.ref)""", (outstanding, paid_cents)).fetchone()):
                raise ValueError("Choose one unused opening deposit reference with the same payment amount.")
            history.append((paid, paid_cents, outstanding, applied))
    if sum(row[1] for row in history) >= cents:
        raise ValueError("Bring forward only invoices with an unpaid balance.")
    key = db.execute("INSERT INTO invoices(customer,issued_on) VALUES (?,?)", (customer, day)).lastrowid
    db.execute("INSERT INTO terms VALUES (?,?,?,?,?)", (key, due, ref, cents, int(fields.get("disputed") is True)))
    income_account(db, key, fields)
    db.executemany("INSERT INTO earlier_payments(invoice,day,cents,ref,applied_on) VALUES (?,?,?,?,?)",
                   [(key, *row) for row in history])


def aging_group(end, day):
    if not day:
        return "Missing due date"
    days = (date.fromisoformat(end) - date.fromisoformat(day)).days
    return next((label for limit, label in ((0, "Current"), (30, "1–30"), (60, "31–60"), (90, "61–90"))
                 if days <= limit), "Over 90")


def aging(db, end):
    validate_date(end)
    rows = []
    for inv in listing(db)["invoices"]:
        if inv["voided"]:
            continue
        # A received advance is a customer credit even before its invoice exists.
        earlier = 0
        for payment in inv.get("earlier", []):
            if (payment["applied_on"] or payment["day"]) <= end:
                earlier += payment["cents"]
            elif payment["day"] <= end:
                rows.append(dict(customer=inv["customer"], reference=inv["reference"], due=None, disputed=False,
                                 received_on=payment["day"], applied_on=payment["applied_on"],
                                 group=aging_group(end, payment["day"]), cents=-payment["cents"]))
        if inv["issued_on"] > end:
            continue
        owed = inv["total"] - sum(p["cents"] for p in inv["payments"] if p["paid_on"] <= end)
        owed -= earlier
        if not owed:
            continue
        due = inv.get("due")
        rows.append(dict(customer=inv["customer"], reference=inv.get("reference") or f'#{inv["id"]}',
                         due=due, disputed=bool(inv.get("disputed")), group=aging_group(end, due), cents=owed))
    return rows
