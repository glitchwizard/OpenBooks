"""Time-based invoices, applied payments and independent deposit links."""

from datetime import date

import chart
from expenses import amount_in_cents, validate_date
from fields import LABEL_LIMIT, TIME_DESCRIPTION_LIMIT, identifier, required_text, selection, valid_label


def initialize_deposits(db):
    # Older books allowed one payment per line. Keep every link and the high
    # water mark, including deleted IDs that an old undo dialog may still hold.
    upgrade = db.execute("""
        SELECT 1 FROM pragma_index_list('deposit_links') i JOIN pragma_index_info(i.name) c
        WHERE i."unique" AND c.name='line_id'
    """).fetchone()
    table = "new_deposit_links" if upgrade else "deposit_links"
    db.execute(f"""
        CREATE TABLE IF NOT EXISTS {table} (
            id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
            line_id INTEGER NOT NULL REFERENCES bank_lines(id)
        )
    """)
    if upgrade:
        previous = db.execute("SELECT seq FROM sqlite_sequence WHERE name='deposit_links'").fetchone()
        db.execute("INSERT INTO new_deposit_links SELECT id, payment_id, line_id FROM deposit_links")
        db.execute("DROP TABLE deposit_links")
        db.execute("ALTER TABLE new_deposit_links RENAME TO deposit_links")
        if previous:
            db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='deposit_links'", (previous[0],))
    db.execute("CREATE INDEX IF NOT EXISTS deposits_by_line ON deposit_links(line_id)")
    db.execute("""CREATE TABLE IF NOT EXISTS direct_payments (
        payment_id INTEGER PRIMARY KEY REFERENCES payments(id) ON DELETE CASCADE,
        account TEXT NOT NULL REFERENCES chart(code)
    )""")
    # Bank review, the journal and statements all need one row per credit.
    # The oldest link identifies this decision until the whole set is undone.
    # Keep the imported bank date. A corrected payment dated later cannot
    # clear the register or draw down undeposited payments before it exists.
    db.execute("DROP VIEW IF EXISTS deposit_summary")
    db.execute("""CREATE VIEW deposit_summary AS
        SELECT line_id, min(id) AS id, CASE WHEN count(*)=1 THEN min(payment_id) END AS payment_id,
               group_concat(payment_id, ', ') AS payment_ids, sum(cents) AS cents,
               max(direct_account) AS direct_account,
               max(CASE WHEN paid_on > posted_on THEN paid_on END) AS later_payment_on
        FROM (SELECT d.id,d.line_id,d.payment_id,p.cents,p.paid_on,b.posted_on,dp.account AS direct_account
              FROM deposit_links d
              JOIN payments p ON p.id=d.payment_id JOIN bank_lines b ON b.id=d.line_id
              LEFT JOIN direct_payments dp ON dp.payment_id=d.payment_id
              ORDER BY d.line_id,d.payment_id)
        GROUP BY line_id""")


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
    # Older invoices have no recorded selection order. Leave their positions unknown.
    for table in ("time_entries", "voided_items"):
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        if "invoice_position" not in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN invoice_position INTEGER CHECK(invoice_position > 0)")
        for column in ("service_customer_label", "service"):
            if column not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        db.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {table}_position ON {table}(invoice_id, invoice_position)")
    initialize_deposits(db)
    db.execute("""CREATE TABLE IF NOT EXISTS terms (
        invoice INTEGER PRIMARY KEY REFERENCES invoices(id), due TEXT, reference TEXT UNIQUE,
        brought INTEGER, disputed INTEGER DEFAULT 0)""")
    if "payment_terms" not in {row[1] for row in db.execute("PRAGMA table_info(terms)")}:
        db.execute("ALTER TABLE terms ADD COLUMN payment_terms TEXT")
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
    # Keep the original allocation and its cash posting immutable when credit is used later.
    db.execute("""CREATE TABLE IF NOT EXISTS payment_credits (
        payment_id INTEGER PRIMARY KEY REFERENCES payments(id) ON DELETE CASCADE,
        cents INTEGER NOT NULL CHECK(cents > 0), account TEXT NOT NULL REFERENCES chart(code))""")
    db.execute("""CREATE TABLE IF NOT EXISTS credit_applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id INTEGER NOT NULL REFERENCES payment_credits(payment_id),
        invoice_id INTEGER NOT NULL REFERENCES invoices(id), applied_on TEXT NOT NULL,
        cents INTEGER NOT NULL CHECK(cents > 0))""")
    db.execute("CREATE INDEX IF NOT EXISTS credit_by_payment ON credit_applications(payment_id)")
    db.execute("CREATE INDEX IF NOT EXISTS credit_by_invoice ON credit_applications(invoice_id)")
    # An opening credit is already in opening cash. Never make it a payment or a deposit candidate.
    db.execute("""CREATE TABLE IF NOT EXISTS opening_credits (
        id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT NOT NULL UNIQUE, customer TEXT NOT NULL,
        paid_on TEXT NOT NULL, cents INTEGER NOT NULL CHECK(cents > 0),
        account TEXT NOT NULL REFERENCES chart(code))""")
    db.execute("""CREATE TABLE IF NOT EXISTS opening_applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, credit_id INTEGER NOT NULL REFERENCES opening_credits(id),
        invoice_id INTEGER NOT NULL REFERENCES invoices(id), applied_on TEXT NOT NULL,
        cents INTEGER NOT NULL CHECK(cents > 0))""")
    db.execute("CREATE INDEX IF NOT EXISTS by_opening_credit ON opening_applications(credit_id)")
    db.execute("CREATE INDEX IF NOT EXISTS opening_by_invoice ON opening_applications(invoice_id)")
    db.execute("DROP VIEW IF EXISTS payment_summary")
    db.execute("DROP VIEW IF EXISTS invoice_applications")
    db.execute("""CREATE VIEW invoice_applications AS
        SELECT a.payment_id, a.invoice_id, a.cents, p.paid_on AS applied_on, NULL AS application_id,
               NULL AS opening_credit_id
        FROM payment_allocations a JOIN payments p ON p.id=a.payment_id
        UNION ALL
        SELECT payment_id, invoice_id, cents, applied_on, id, NULL FROM credit_applications
        UNION ALL
        SELECT NULL, invoice_id, cents, applied_on, id, credit_id FROM opening_applications""")
    db.execute("""CREATE VIEW payment_summary AS
        SELECT p.*, (SELECT group_concat(invoice_id, ', ') FROM (
            SELECT DISTINCT invoice_id FROM invoice_applications WHERE payment_id=p.id ORDER BY invoice_id
        )) AS invoice_numbers,
        (SELECT group_concat(label, ', ') FROM (
            SELECT DISTINCT a.invoice_id,
                coalesce(t.reference || ' (#' || a.invoice_id || ')', '#' || a.invoice_id) AS label
            FROM invoice_applications a LEFT JOIN terms t ON t.invoice=a.invoice_id
            WHERE a.payment_id=p.id ORDER BY a.invoice_id
        )) AS invoice_labels, c.cents AS credit_cents,
        c.cents - coalesce((SELECT sum(cents) FROM credit_applications WHERE payment_id=p.id),0) AS credit_remaining
        FROM payments p LEFT JOIN payment_credits c ON c.payment_id=p.id""")
    db.execute("""CREATE VIEW IF NOT EXISTS opening_credit_summary AS
        SELECT c.*, c.cents - coalesce((SELECT sum(cents) FROM opening_applications
            WHERE credit_id=c.id),0) AS remaining FROM opening_credits c""")
    db.execute("CREATE INDEX IF NOT EXISTS payment_invoice ON payments(invoice_id)")
    db.execute("CREATE INDEX IF NOT EXISTS work_invoice ON time_entries(invoice_id)")


def save_time(db, fields):
    customer = required_text(fields, "customer", 100)
    description = fields.get("description")
    blank = fields.get("blank_description", False)
    if type(blank) is not bool or not isinstance(description, str) or "\x00" in description:
        raise ValueError("Check the time description.")
    if (blank and description != "") or (not blank and not description.strip()):
        raise ValueError("Enter a description or clear the field and choose Leave description blank.")
    # Check the full value, including whitespace, so verified text survives restoration and edits.
    if len(description) > TIME_DESCRIPTION_LIMIT:
        raise ValueError(f"Use at most {TIME_DESCRIPTION_LIMIT:,} characters for the time description.")
    for name, label in (("service_customer_label", "service customer"), ("service", "service name")):
        if name in fields and not valid_label(fields[name]):
            raise ValueError(f"Use one line of up to {LABEL_LIMIT} characters for the {label} or leave it empty.")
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
    project, service = fields.get("service_customer_label"), fields.get("service")
    if "id" not in fields:
        return db.execute("""
            INSERT INTO time_entries(customer, worked_on, description, minutes, rate, cents,
                                     service_customer_label, service)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (*values, project or "", service or "")).lastrowid
    # An earlier form omits these fields. Only an explicit empty string clears a saved value.
    if not db.execute("""
        UPDATE time_entries SET customer=?, worked_on=?, description=?, minutes=?, rate=?, cents=?,
            service_customer_label=coalesce(?, service_customer_label), service=coalesce(?, service),
            revision = revision + 1
        WHERE id=? AND invoice_id IS NULL AND revision=?
        AND NOT EXISTS (SELECT 1 FROM restored_work w WHERE w.local_id=time_entries.id AND time_entries.customer!=?)
    """, (*values, project, service, identifier(fields["id"]), identifier(fields.get("revision", 1)), customer)).rowcount:
        raise ValueError("This time entry changed or was billed. Refresh and review it before editing.")


def income_account(db, invoice, fields):
    account = chart.check(db, fields.get("income", "Services"), "income")
    db.execute("INSERT INTO invoice_income VALUES (?,?)", (invoice, account))


def payment_terms(fields):
    terms = fields.get("terms", "")
    if not valid_label(terms):
        raise ValueError(f"Use one line of up to {LABEL_LIMIT} characters for payment terms or leave them empty.")
    return terms or None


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
    reference = fields.get("reference", "")
    if not valid_label(reference, 160):
        raise ValueError("Use one line of up to 160 characters for the invoice reference or leave it empty.")
    terms = payment_terms(fields)
    reference = reference.strip() or None
    if reference and db.execute("SELECT 1 FROM terms WHERE reference=?", (reference,)).fetchone():
        raise ValueError("This invoice reference is already in use.")
    due = fields.get("due") or None
    if due:
        validate_date(due)
        if due < issued:
            raise ValueError("The due date cannot precede the issue date.")
    invoice = db.execute("INSERT INTO invoices(customer, issued_on) VALUES (?, ?)", (customer, issued)).lastrowid
    if due or reference or terms:
        db.execute("INSERT INTO terms(invoice,due,reference,payment_terms) VALUES (?,?,?,?)",
                   (invoice, due, reference, terms))
    income_account(db, invoice, fields)
    for position, key in enumerate(ids, 1):
        revision = identifier(revisions.get(str(key), 1))
        if not db.execute("""
            UPDATE time_entries SET invoice_id = ?, invoice_position = ? WHERE id = ? AND invoice_id IS NULL
                AND customer = ? AND worked_on <= ? AND revision = ?
        """, (invoice, position, key, customer, issued, revision)).rowcount:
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
    if db.execute("SELECT 1 FROM invoice_applications WHERE invoice_id = ?", (key,)).fetchone():
        raise ValueError("Remove applied payments before voiding this invoice.")
    if not db.execute("UPDATE invoices SET voided = 1 WHERE id = ? AND voided = 0", (key,)).rowcount:
        raise ValueError("This invoice is unavailable.")
    # Keep the original invoice readable after its time is edited or billed again.
    db.execute("""
        INSERT INTO voided_items(invoice_id, id, worked_on, description, minutes, rate, cents, invoice_position,
                                 service_customer_label, service)
        SELECT invoice_id, id, worked_on, description, minutes, rate, cents, invoice_position,
               service_customer_label, service
        FROM time_entries WHERE invoice_id = ?
    """, (key,))
    db.execute("UPDATE time_entries SET invoice_id = NULL, invoice_position = NULL WHERE invoice_id = ?", (key,))


def check_application(db, key, day, amount, expected, customer):
    invoice = db.execute("SELECT issued_on,customer FROM invoices WHERE id=? AND voided=0", (key,)).fetchone()
    if not invoice or day < invoice[0]:
        raise ValueError("Choose an open invoice and a date on or after it was issued.")
    if customer is not None and customer != invoice[1]:
        raise ValueError("Apply a payment only to invoices for the same customer.")
    paid = db.execute("SELECT coalesce(sum(cents),0) FROM invoice_applications WHERE invoice_id=?",
                      (key,)).fetchone()[0]
    balance = invoice_total(db, key) - paid
    if type(expected) is not int or expected != balance:
        raise ValueError("Refresh and check the current invoice balance before recording a payment.")
    if amount > balance:
        raise ValueError("The payment exceeds the remaining balance.")
    return invoice[1]


def pay(db, fields):
    paid_on = fields.get("paid_on")
    validate_date(paid_on)
    total = amount_in_cents(fields.get("amount"))
    destination = chart.check(db, fields["deposit_to"], "bank") if "deposit_to" in fields else None
    if "allocations" in fields and ("invoice_id" in fields or "expected_balance" in fields):
        raise ValueError("Choose one invoice or supply separate allocations.")
    parts = fields.get("allocations", [fields])
    if not isinstance(parts, list) or not parts or any(not isinstance(p, dict) for p in parts):
        raise ValueError("Allocate the payment to at least one open invoice.")
    keys = selection([p.get("invoice_id") for p in parts])
    amounts = [amount_in_cents(p.get("amount")) for p in parts]
    credit = 0
    if "credit" in fields:
        details = fields["credit"]
        if not isinstance(details, dict) or "allocations" not in fields:
            raise ValueError("Specify the applied amounts and the remaining customer credit.")
        credit = amount_in_cents(details.get("amount"))
        account = chart.check(db, details.get("account"), "income")
    if sum(amounts) + credit != total:
        raise ValueError("The amounts applied and any credit must add up to the payment received.")

    customer = None
    for key, amount, part in zip(keys, amounts, parts):
        customer = check_application(db, key, paid_on, amount, part.get("expected_balance"), customer)
    payment = db.execute("INSERT INTO payments(invoice_id, paid_on, cents) VALUES (?, ?, ?)",
                         (keys[0], paid_on, total)).lastrowid
    if destination:
        db.execute("INSERT INTO direct_payments VALUES (?,?)", (payment, destination))
    db.executemany("INSERT INTO payment_allocations VALUES (?,?,?)",
                   [(payment, key, amount) for key, amount in zip(keys, amounts)])
    if credit:
        db.execute("INSERT INTO payment_credits VALUES (?,?,?)", (payment, credit, account))


def bring_credit(db, fields):
    close = db.execute("SELECT day FROM cutover").fetchone()
    day = fields.get("paid_on")
    validate_date(day)
    if not close or day > close[0]:
        raise ValueError("Use a receipt date on or before the verified opening.")
    ref = required_text(fields, "reference", 80)
    customer = required_text(fields, "customer", 100)
    account = chart.check(db, fields.get("account"), "income")
    cents = amount_in_cents(fields.get("amount"))
    if db.execute("SELECT 1 FROM opening_credits WHERE reference=?", (ref,)).fetchone():
        raise ValueError("This opening credit reference has already been brought forward.")
    db.execute("INSERT INTO opening_credits(reference,customer,paid_on,cents,account) VALUES (?,?,?,?,?)",
               (ref, customer, day, cents, account))


def remove_credit(db, fields):
    if not db.execute("""DELETE FROM opening_credits WHERE id=? AND NOT EXISTS (
            SELECT 1 FROM opening_applications WHERE credit_id=opening_credits.id)""",
                      (identifier(fields.get("id")),)).rowcount:
        raise ValueError("Check the opening credit and undo its applications before removing it.")


def apply_credit(db, fields):
    if ("payment_id" in fields) == ("opening_credit_id" in fields):
        raise ValueError("Choose one payment or opening credit.")
    invoice = identifier(fields.get("invoice_id"))
    day = fields.get("applied_on")
    validate_date(day)
    amount = amount_in_cents(fields.get("amount"))
    if "opening_credit_id" in fields:
        key = identifier(fields["opening_credit_id"])
        row = db.execute("SELECT customer,paid_on,remaining FROM opening_credit_summary WHERE id=?",
                         (key,)).fetchone()
        if not db.execute("SELECT 1 FROM cutover WHERE day<?", (day,)).fetchone():
            raise ValueError("Apply an opening credit after the verified close.")
        insert = "INSERT INTO opening_applications(credit_id,invoice_id,applied_on,cents) VALUES (?,?,?,?)"
    else:
        key = identifier(fields["payment_id"])
        row = db.execute("""SELECT i.customer,p.paid_on,p.credit_remaining FROM payment_summary p
            JOIN invoices i ON i.id=p.invoice_id WHERE p.id=? AND p.credit_remaining>0""", (key,)).fetchone()
        insert = "INSERT INTO credit_applications(payment_id,invoice_id,applied_on,cents) VALUES (?,?,?,?)"
    expected = fields.get("expected_credit")
    if not row or type(expected) is not int or expected != row[2] or amount > row[2]:
        raise ValueError("Refresh and check the available customer credit.")
    if day < row[1]:
        raise ValueError("Apply credit on or after the payment date.")
    check_application(db, invoice, day, amount, fields.get("expected_balance"), row[0])
    db.execute(insert, (key, invoice, day, amount))


def unapply_credit(db, fields):
    key = identifier(fields.get("id"))
    if "opening_credit_id" in fields:
        deleted = db.execute("DELETE FROM opening_applications WHERE id=? AND credit_id=?",
                             (key, identifier(fields["opening_credit_id"])))
    else:
        deleted = db.execute("DELETE FROM credit_applications WHERE id=?", (key,))
    if not deleted.rowcount:
        raise ValueError("Refresh and check the applied credit.")


def remove_payment(db, fields):
    key = identifier(fields.get("id"))
    if db.execute("SELECT 1 FROM payment_clearances WHERE payment_id=?", (key,)).fetchone():
        raise ValueError("Reopen the statement before removing this payment.")
    if db.execute("SELECT 1 FROM credit_applications WHERE payment_id=?", (key,)).fetchone():
        raise ValueError("Undo the credit applications before removing the original payment.")
    if not db.execute("""
        DELETE FROM payments WHERE id = ?
          AND NOT EXISTS (SELECT 1 FROM deposit_links WHERE payment_id = payments.id)
    """, (key,)).rowcount:
        raise ValueError("Check the payment and unlink any matched deposit in Bank review first.")


def payments_available(db, include_direct=False):
    return db.execute("""
        SELECT p.id, p.invoice_id, p.invoice_numbers, p.invoice_labels, i.customer, p.paid_on, p.cents, p.credit_remaining,
               dp.account AS direct_account, pc.statement_id
        FROM payment_summary p JOIN invoices i ON i.id = p.invoice_id
        LEFT JOIN direct_payments dp ON dp.payment_id=p.id
        LEFT JOIN payment_clearances pc ON pc.payment_id=p.id
        WHERE (? OR dp.payment_id IS NULL) AND NOT EXISTS (SELECT 1 FROM deposit_links d WHERE d.payment_id = p.id)
        ORDER BY p.id
    """, (include_direct,))


def listing(db):
    invoices = {r["id"]: {**dict(r), "entries": [], "payments": [], "total": 0, "balance": 0}
                for r in db.execute("SELECT * FROM invoices ORDER BY issued_on DESC, id DESC")}
    for term in db.execute("SELECT invoice,due,reference,brought,disputed,payment_terms AS terms FROM terms"):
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
    # The date and ID tie-breakers retain the prior display for unbilled time and legacy invoices.
    for row in db.execute("SELECT * FROM voided_items ORDER BY invoice_position, worked_on DESC, id DESC"):
        invoice = invoices[row["invoice_id"]]
        invoice["entries"].append(dict(row))
        invoice["total"] += row["cents"]
    for row in db.execute("SELECT * FROM time_entries ORDER BY invoice_position, worked_on DESC, id DESC"):
        if row["invoice_id"] is None:
            unbilled.append(dict(row))
        else:
            invoice = invoices[row["invoice_id"]]
            invoice["entries"].append(dict(row))
            invoice["total"] += row["cents"]
            invoice["balance"] += row["cents"]
    for row in db.execute("""
        SELECT p.id, a.invoice_id, a.cents, coalesce(p.paid_on,c.paid_on) AS paid_on,
               p.cents AS total_cents, p.invoice_numbers, p.invoice_labels, a.opening_credit_id, c.reference AS opening_ref,
               p.credit_cents, p.credit_remaining, a.applied_on, a.application_id,
               l.account, l.memo, dp.account AS direct_account, pc.statement_id,
               cm.status AS clearing FROM invoice_applications a
        LEFT JOIN payment_summary p ON a.payment_id=p.id
        LEFT JOIN direct_payments dp ON dp.payment_id=p.id
        LEFT JOIN payment_clearances pc ON pc.payment_id=p.id
        LEFT JOIN clearing_marks cm ON cm.payment_id=p.id
        LEFT JOIN opening_credits c ON a.opening_credit_id=c.id
        LEFT JOIN deposit_links d ON d.payment_id = p.id LEFT JOIN bank_lines l ON l.id = d.line_id
        ORDER BY a.applied_on DESC, p.id DESC, a.application_id DESC
    """):
        invoice = invoices[row["invoice_id"]]
        invoice["payments"].append(dict(row))
        invoice["balance"] -= row["cents"]
    today = date.today().isoformat()
    for invoice in invoices.values():
        due = invoice.get("due")
        invoice["overdue"] = bool(due and due < today and invoice["balance"] > 0 and not invoice["voided"])
    credits = [dict(row) for row in db.execute("""
        SELECT p.id AS payment_id, NULL AS opening_credit_id, NULL AS opening_ref, NULL AS first_day,
               p.paid_on, p.credit_remaining AS remaining,
               c.cents, c.account, i.customer FROM payment_summary p
        JOIN payment_credits c ON c.payment_id=p.id JOIN invoices i ON i.id=p.invoice_id
        UNION ALL
        SELECT NULL, id, reference, date((SELECT day FROM cutover), '+1 day'),
               paid_on, remaining, cents, account, customer FROM opening_credit_summary
        ORDER BY paid_on,payment_id,opening_credit_id""")]
    received = db.execute("SELECT coalesce(sum(cents),0) FROM payments").fetchone()[0]
    return {"invoices": list(invoices.values()), "unbilled": unbilled, "credits": credits, "received": received,
            "time_description_limit": TIME_DESCRIPTION_LIMIT}


def bring_forward(db, fields):
    close = db.execute("SELECT day FROM cutover").fetchone()
    if not close:
        raise ValueError("Verify the opening balances first.")
    ref = required_text(fields, "reference", 80)
    terms = payment_terms(fields)
    customer = required_text(fields, "customer", 100)
    day = fields.get("issued_on")
    validate_date(day)
    due = fields.get("due") or None
    if due:
        validate_date(due)
    if day > close[0] or (due and due < day):
        raise ValueError("Check the issue date against the opening and due dates.")
    if db.execute("SELECT 1 FROM terms WHERE reference=?", (ref,)).fetchone():
        raise ValueError("This invoice reference is already in use.")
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
    db.execute("INSERT INTO terms(invoice,due,reference,brought,disputed,payment_terms) VALUES (?,?,?,?,?,?)",
               (key, due, ref, cents, int(fields.get("disputed") is True), terms))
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
    data = listing(db)
    unused = {(c["payment_id"], c["opening_credit_id"]): c["cents"] for c in data["credits"]}
    for inv in data["invoices"]:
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
        owed = inv["total"] - earlier
        for payment in inv["payments"]:
            if payment["applied_on"] <= end:
                owed -= payment["cents"]
                if payment["application_id"]:
                    unused[payment["id"], payment["opening_credit_id"]] -= payment["cents"]
        if not owed:
            continue
        due = inv.get("due")
        rows.append(dict(customer=inv["customer"], reference=inv.get("reference") or f'#{inv["id"]}',
                         due=due, disputed=bool(inv.get("disputed")), group=aging_group(end, due), cents=owed))
    for credit in data["credits"]:
        key = credit["payment_id"], credit["opening_credit_id"]
        if credit["paid_on"] <= end and unused[key]:
            ref = credit["opening_ref"] or f"Payment #{credit['payment_id']}"
            rows.append(dict(customer=credit["customer"], reference=ref, due=None, disputed=False,
                             received_on=credit["paid_on"], group=aging_group(end, credit["paid_on"]),
                             cents=-unused[key]))
    return rows
