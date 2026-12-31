"""Cash ledger. Positive cents are debits, negative cents are credits.

Within each SQLite write transaction compare economic events with their latest
postings. A changed event reverses the original before posting its replacement.
The journal and posting rows are never edited or removed by the application.
"""

import json
from collections import defaultdict
from itertools import groupby

import chart
from expenses import validate_date
from fields import identifier


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS journal (
        id INTEGER PRIMARY KEY, source TEXT NOT NULL, day TEXT NOT NULL, memo TEXT NOT NULL,
        reason TEXT NOT NULL, reversal_of INTEGER UNIQUE REFERENCES journal(id),
        recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS postings (
        entry INTEGER REFERENCES journal(id), account TEXT REFERENCES chart(code),
        cents INTEGER NOT NULL CHECK(typeof(cents)='integer' AND cents!=0),
        PRIMARY KEY (entry,account))""")
    db.execute("""CREATE TABLE IF NOT EXISTS equity_credit_lines (
        entry INTEGER PRIMARY KEY, account TEXT NOT NULL, description TEXT NOT NULL,
        FOREIGN KEY (entry,account) REFERENCES postings(entry,account))""")
    db.execute("""CREATE TABLE IF NOT EXISTS current_events (
        source TEXT PRIMARY KEY, entry INTEGER UNIQUE REFERENCES journal(id), version TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS expense_reclassifications (
        expense INTEGER PRIMARY KEY REFERENCES expenses(id) ON DELETE CASCADE,
        original_category TEXT NOT NULL REFERENCES chart(code))""")
    db.execute("""CREATE TABLE IF NOT EXISTS funding (
        expense INTEGER PRIMARY KEY REFERENCES expenses(id), account TEXT NOT NULL REFERENCES chart(code))""")


def post(db, source, day, memo, reason, amounts, reversal=None):
    validate_date(day)
    if (len(amounts) < 2 or any(type(n) is not int or not n for n in amounts.values())
            or sum(amounts.values()) != 0):
        raise ValueError("Journal debits and credits must agree to the cent.")
    key = db.execute("""INSERT INTO journal(source,day,memo,reason,reversal_of)
                        VALUES (?,?,?,?,?)""", (source, day, memo, reason, reversal)).lastrowid
    db.executemany("INSERT INTO postings VALUES (?,?,?)", [(key, k, v) for k, v in amounts.items()])
    return key


def reclassify(db, fields):
    """Correct only the expense side of a reconciled purchase."""
    if set(fields) != {"id", "statement_id", "previous", "category"}:
        raise ValueError("Confirm only the category change for this statement.")
    key = identifier(fields["id"])
    statement = identifier(fields["statement_id"])
    category = chart.check(db, fields["category"], "expense")
    current = db.execute("""
        SELECT e.category FROM expenses e JOIN bank_decisions d ON d.expense_id=e.id
        JOIN bank_lines b ON b.decision_id=d.id JOIN cleared c ON c.line_id=b.id
        WHERE e.id=? AND c.statement_id=?
    """, (key, statement)).fetchone()
    if not current or current[0] != fields["previous"] or current[0] == category:
        raise ValueError("The statement or category changed. Refresh and review the expense again.")
    # Keep the original posting intact across subsequent corrections and reopens.
    db.execute("INSERT INTO expense_reclassifications VALUES (?,?) ON CONFLICT(expense) DO NOTHING",
               (key, current[0]))
    db.execute("UPDATE expenses SET category=? WHERE id=?", (category, key))


def events(db):
    for key, day, payee, category, cents, account, original in db.execute("""
        SELECT e.id,e.paid_on,e.payee,e.category,e.cents,coalesce(b.account,f.account,'Unassigned funding'),
               coalesce(r.original_category,e.category)
        FROM expenses e LEFT JOIN bank_decisions d ON d.expense_id=e.id
        LEFT JOIN bank_lines b ON b.decision_id=d.id LEFT JOIN funding f ON f.expense=e.id
        LEFT JOIN expense_reclassifications r ON r.expense=e.id
    """):
        yield f"Expense {key}", day, payee, {original: cents, account: -cents}
        if original != category:
            yield f"Expense {key} category", day, payee, {original: -cents, category: cents}
    payments = db.execute("""
        SELECT p.id,p.paid_on,p.cents,p.invoice_id,i.id,i.customer,coalesce(a.account,'Services'),part.cents,
               c.account,c.cents,coalesce(dp.account,'Undeposited payments')
        FROM payments p LEFT JOIN payment_allocations part ON part.payment_id=p.id
        LEFT JOIN payment_credits c ON c.payment_id=p.id
        LEFT JOIN direct_payments dp ON dp.payment_id=p.id
        LEFT JOIN invoices i ON i.id=part.invoice_id LEFT JOIN invoice_income a ON a.invoice=i.id
        ORDER BY p.id,i.id
    """)
    for key, group in groupby(payments, lambda row: row[0]):
        rows = list(group)
        _, day, total, first, _, customer, _, _, held, credit, destination = rows[0]
        amounts = defaultdict(int, {destination: total})
        if credit:
            amounts[held] -= credit
        numbers = []
        for _, _, _, _, invoice, party, income, cents, _, _, _ in rows:
            if not invoice or party != customer:
                raise ValueError("Check the invoices attached to this payment.")
            amounts[income] -= cents
            numbers.append(invoice)
        if first not in numbers or sum(amounts.values()):
            raise ValueError("Payment allocations do not match the recorded payment.")
        # Preserve the original memo and posting for an upgraded single payment.
        label = "Invoice " if len(numbers) == 1 else "Invoices "
        yield f"Payment {key}", day, label + ", ".join(map(str, numbers)) + " · " + customer, amounts
    # Applying credit only moves previously received income between classifications.
    for key, payment, invoice, day, cents, held, income in db.execute("""
        SELECT a.id,a.payment_id,a.invoice_id,a.applied_on,a.cents,c.account,coalesce(i.account,'Services')
        FROM credit_applications a JOIN payment_credits c ON c.payment_id=a.payment_id
        LEFT JOIN invoice_income i ON i.invoice=a.invoice_id ORDER BY a.id
    """):
        if income != held:
            yield f"Credit application {key}", day, f"Payment {payment} · Invoice {invoice}", {held: cents, income: -cents}
    for key, ref, invoice, day, cents, held, income in db.execute("""
        SELECT a.id,c.reference,a.invoice_id,a.applied_on,a.cents,c.account,coalesce(i.account,'Services')
        FROM opening_applications a JOIN opening_credits c ON c.id=a.credit_id
        LEFT JOIN invoice_income i ON i.invoice=a.invoice_id ORDER BY a.id
    """):
        if income != held:
            yield f"Opening credit {key}", day, f"{ref} · Invoice {invoice}", {held: cents, income: -cents}
    for key, day, account, cents, memo, kind, target, payments, total, direct in db.execute("""
        SELECT b.id,coalesce(p.later_payment_on,b.posted_on),b.account,b.cents,
               CASE WHEN d.kind='income' THEN coalesce(b.deposit_memo,b.memo)
                    WHEN cc.decision_id IS NULL THEN b.memo
                    ELSE 'Credit Card Credit #' || cc.decision_id || ' · ' || b.memo END,
               d.kind,d.target,p.payment_ids,p.cents,p.direct_account
        FROM bank_lines b LEFT JOIN bank_decisions d ON d.id=b.decision_id
        LEFT JOIN card_credits cc ON cc.decision_id=d.id
        LEFT JOIN deposit_summary p ON p.line_id=b.id
        WHERE p.id IS NOT NULL OR (d.kind IN ('transfer','income','owner','refund')
                                    AND d.matched_transfer IS NULL)
    """):
        if payments:
            if total != cents:
                raise ValueError("The linked payments do not equal the deposit.")
            if direct:
                if direct != account or "," in payments:
                    raise ValueError("Check the account and payment on this bank match.")
                # The payment already posted to this bank. The link adds evidence only.
                continue
            target = "Undeposited payments"
            label = "Payments" if "," in payments else "Payment"
            memo = f"{label} {payments} · {memo}"
        # When one bank entry recorded the whole transfer, its later match
        # has no posting. Only pairs reviewed together use the transit account.
        if kind == "transfer" and target is None:
            target = "Transfers in transit"
        yield f"Bank {key}", day, memo, {account: cents, target: -cents}


def sync(db, reason):
    # A single user, local books. Rebuilding the expected event index also
    # handles old databases and undo operations without firing SQL triggers.
    previous = {s: (k, v) for s, k, v in db.execute("SELECT * FROM current_events")}
    # A credit is immutable. Correcting it requires undo and a new decision
    # number in the memo. Keep its equity text on the original posting.
    equity_lines = {source: (account, text) for source, account, text in db.execute("""
        SELECT 'Bank ' || b.id, d.target, cc.equity_description
        FROM card_credits cc JOIN bank_decisions d ON d.id=cc.decision_id
        JOIN bank_lines b ON b.decision_id=d.id WHERE cc.equity_description!=''
    """)}

    def reverse(source, old):
        entry, version = old
        day, memo, amounts = json.loads(version)
        post(db, source, day, memo, reason, {k: -v for k, v in amounts.items()}, entry)
        db.execute("DELETE FROM current_events WHERE source=?", (source,))

    for source, day, memo, amounts in events(db):
        version = json.dumps([day, memo, amounts], sort_keys=True)
        old = previous.pop(source, None)
        if old and version == old[1]:
            continue
        if old:
            reverse(source, old)
        entry = post(db, source, day, memo, reason, amounts)
        if source in equity_lines:
            db.execute("INSERT INTO equity_credit_lines VALUES (?,?,?)", (entry, *equity_lines[source]))
        db.execute("INSERT INTO current_events VALUES (?,?,?)", (source, entry, version))
    for source, old in previous.items():
        reverse(source, old)


def unassigned(db):
    return [dict(row) for row in db.execute("""
        SELECT id, paid_on, payee, cents FROM expenses e
        WHERE NOT EXISTS (SELECT 1 FROM bank_decisions WHERE expense_id=e.id)
          AND NOT EXISTS (SELECT 1 FROM funding WHERE expense=e.id)
        ORDER BY paid_on DESC,id DESC
    """)]


def assigned(db):
    return [dict(row) for row in db.execute("""
        SELECT id, paid_on, payee, cents, f.account FROM expenses e JOIN funding f ON f.expense=e.id
        WHERE NOT EXISTS (SELECT 1 FROM bank_decisions WHERE expense_id=e.id)
        ORDER BY paid_on DESC,id DESC
    """)]


def assign(db, fields):
    key = identifier(fields.get("id"))
    if "previous" in fields:
        previous = fields["previous"]
        if not isinstance(previous, str) or not db.execute("""
            DELETE FROM funding WHERE expense=? AND account=?
            AND NOT EXISTS (SELECT 1 FROM bank_decisions WHERE expense_id=funding.expense)
        """, (key, previous)).rowcount:
            raise ValueError("Check whether this expense is already linked or its funding changed.")
        return
    if not any(r["id"] == key for r in unassigned(db)):
        raise ValueError("Funding changed. Refresh before assigning this purchase.")
    account = chart.check(db, fields.get("account"), "bank", "card")
    db.execute("INSERT INTO funding VALUES (?,?)", (key, account))


def history(db, start, end):
    validate_date(start)
    validate_date(end)
    if start > end:
        raise ValueError("Use a start date on or before the end date.")
    return [dict(r) for r in db.execute("""
        -- Attach current source text only to active entries. A later match must
        -- never relabel a reversed journal entry or change a posted memo.
        WITH originals(source, description, bank_description, bank_text, income_description, recorded_name) AS (
            SELECT 'Expense ' || e.id, e.description, b.memo, b.bank_text, NULL, NULL
            FROM expenses e LEFT JOIN bank_decisions d ON d.expense_id=e.id
            LEFT JOIN bank_lines b ON b.decision_id=d.id
            UNION ALL
            SELECT 'Bank ' || b.id, NULL, b.memo, b.bank_text, d.income_description,
                   CASE WHEN d.kind='refund' THEN d.refund_payee ELSE d.recorded_name END
            FROM bank_lines b LEFT JOIN bank_decisions d ON d.id=b.decision_id
        )
        SELECT j.*,p.account,p.cents,o.description,o.bank_description,o.bank_text,o.income_description,o.recorded_name,
               coalesce(eq.description,'') AS equity_description
        FROM journal j JOIN postings p ON p.entry=j.id
        LEFT JOIN current_events c ON c.entry=j.id
        LEFT JOIN originals o ON o.source=c.source
        LEFT JOIN equity_credit_lines eq ON eq.entry=coalesce(j.reversal_of,j.id) AND eq.account=p.account
        WHERE j.day BETWEEN ? AND ? ORDER BY j.day DESC,j.id DESC,p.cents DESC
    """, (start, end))]


def balances(db, start, end):
    """Debit-positive trial balance. Income and expenses close virtually by calendar year."""
    validate_date(start)
    validate_date(end)
    if start > end:
        raise ValueError("Select dates in order.")
    rows = chart.records(db)
    year = end[:4] + "-01-01"
    for item in rows.values():
        item.update(opening=0, debit=0, credit=0, ending=0)
    current = prior = 0
    for account, day, value in db.execute("""
        SELECT account, day, cents FROM postings p JOIN journal j ON j.id=p.entry WHERE day<=?
    """, (end,)):
        row = rows[account]
        if day < start:
            row["opening"] += value
        else:
            row["debit" if value > 0 else "credit"] += abs(value)
        row["ending"] += value
        if row["kind"] in ("income", "expense"):
            if day < year:
                prior -= value
            else:
                current -= value
    totals = defaultdict(int)
    for row in rows.values():
        totals[row["kind"]] += row["ending"]
        totals["debits"] += max(0, row["ending"])
        totals["credits"] += max(0, -row["ending"])
        if row["kind"] in ("income", "expense"):
            totals["period_" + row["kind"]] += row["debit"] - row["credit"]
            totals["section_" + row["section"]] += ((row["debit"] - row["credit"])
                                                   * (-1 if row["kind"] == "income" else 1))
    sections = {s: totals["section_" + s] for s in ("income", "expense", "other_income", "other_expense")}
    sections["operating"] = sections["income"] - sections["expense"]
    income, expense = -totals["period_income"], totals["period_expense"]
    return dict(rows=list(rows.values()), sections=sections, income=income, expense=expense, profit=income - expense,
                assets=totals["bank"] + totals["asset"], liabilities=-totals["card"] - totals["liability"],
                equity=-totals["equity"] + current + prior, earnings=current, prior=prior,
                debits=totals["debits"], credits=totals["credits"])
