"""Statement reconciliation and a traceable spending schedule."""

import re
import json
from collections import Counter, defaultdict
from datetime import date

from expenses import amount_in_cents, validate_date, with_items
import chart
from fields import identifier, imported_id, selection


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS retired_statements (
        id INTEGER PRIMARY KEY, account TEXT NOT NULL, reopened TEXT DEFAULT CURRENT_TIMESTAMP,
        snapshot TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS coverage (
        statement INTEGER PRIMARY KEY REFERENCES statements(id) ON DELETE CASCADE,
        start TEXT, outflow INTEGER, inflow INTEGER, count INTEGER, note TEXT NOT NULL, deferred TEXT NOT NULL
    )""")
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
    db.execute("""CREATE TABLE IF NOT EXISTS payment_clearances (
        payment_id INTEGER PRIMARY KEY REFERENCES direct_payments(payment_id),
        statement_id INTEGER NOT NULL REFERENCES statements(id)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS clearing_marks (
        line_id INTEGER UNIQUE REFERENCES bank_lines(id) ON DELETE CASCADE,
        payment_id INTEGER UNIQUE REFERENCES direct_payments(payment_id) ON DELETE CASCADE,
        repayment_id INTEGER UNIQUE REFERENCES card_repayments(decision_id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK(status IN ('Unknown','Uncleared','Cleared')),
        revision INTEGER NOT NULL DEFAULT 1,
        CHECK ((line_id IS NOT NULL) + (payment_id IS NOT NULL) + (repayment_id IS NOT NULL) = 1)
    )""")


def balance(text):
    if not isinstance(text, str):
        raise ValueError("Enter a balance.")
    if re.fullmatch(r"-?0{1,9}(?:\.0{1,2})?", text):
        return 0
    return -amount_in_cents(text[1:]) if text.startswith("-") else amount_in_cents(text)


def history(db, account):
    return [dict(r) for r in db.execute("""
        SELECT s.*, v.note, v.start, v.outflow, v.inflow, v.count AS checked, v.deferred,
               count(c.line_id) + (SELECT count(*) FROM payment_clearances WHERE statement_id=s.id)
               + (SELECT count(*) FROM card_repayments WHERE statement_id=s.id)
               + (SELECT count(*) FROM card_credits WHERE statement_id=s.id) AS entries
        FROM statements s
        LEFT JOIN coverage v ON v.statement=s.id
        LEFT JOIN cleared c ON c.statement_id = s.id
        WHERE s.account = ? GROUP BY s.id ORDER BY s.ended_on DESC
    """, (chart.check(db, account, "bank", "card"),))]


def attach_clearances(db, account, retired, statements, lines):
    """Trace released entries in close order, even when several closes share an end date."""
    if not retired:
        return
    identities = {r["id"]: r for r in db.execute("""
        SELECT id, source_key, posted_on, memo, cents FROM bank_lines WHERE account=?
    """, (account,))}
    # Manual entries may acquire or lose bank evidence after reopening.
    for line in lines:
        if isinstance(line["id"], str):
            fields = ("id", "payment_id", "repayment_id", "card_credit_id", "credit_reference",
                      "posted_on", "memo", "cents")
            identities[line["id"]] = {k: line[k] for k in fields if k in line}
    reviewed = {line["id"]: line["statement_id"] for line in lines}
    active = {s["id"]: {"id": s["id"], "ended_on": s["ended_on"]} for s in statements}
    # Statement numbers are allocated on finish. Walking backwards keeps the
    # nearest later close per row, including closes that were themselves reopened.
    later = {key: active[sid] for key, sid in reviewed.items() if sid in active}
    uncertain = set()
    for report in retired:
        occurrences = Counter(line["id"] for line in report["lines"])
        session = {"id": report["id"], "ended_on": report["ended_on"]}
        for line in report["lines"]:
            key = line["id"]
            original = identities.get(key)
            next_close = later.get(key)
            current = active.get(reviewed.get(key))
            if (key in uncertain or occurrences[key] != 1 or original is None
                    or any(original[k] != line.get(k) for k in original.keys())
                    or (next_close and next_close["id"] <= report["id"])
                    or (reviewed.get(key) is not None and current is None)):
                # A doubtful intermediate close also makes the preceding link uncertain.
                uncertain.add(key)
                line["follow_up"] = {"state": "unverified", "next": None, "current": None}
                continue
            state = "outstanding" if key in reviewed else "pending"
            if current:
                state = "cleared"
            line["follow_up"] = {"state": state, "next": next_close, "current": current}
            later[key] = session


def direct_register(db, account):
    """A payment owns this register entry even after it matches an imported credit."""
    return [dict(row) for row in db.execute("""
        SELECT 'Payment #' || p.id AS id, p.id AS payment_id, p.paid_on AS posted_on, i.customer AS memo,
               p.cents, pc.statement_id, d.line_id AS bank_id, b.posted_on AS matched_on,
               d.id AS deposit_id, NULL AS decision_id, NULL AS later_payment_on
        FROM direct_payments dp JOIN payments p ON p.id=dp.payment_id JOIN invoices i ON i.id=p.invoice_id
        LEFT JOIN payment_clearances pc ON pc.payment_id=p.id
        LEFT JOIN deposit_links d ON d.payment_id=p.id LEFT JOIN bank_lines b ON b.id=d.line_id
        WHERE dp.account=? ORDER BY p.paid_on, p.id
    """, (account,))]


def repayment_register(db, account):
    """Only the opposite side is manual. The first imported row clears independently."""
    return [dict(r) for r in db.execute("""
        SELECT 'Repayment #' || d.id AS id, d.id AS repayment_id, b.posted_on,
               coalesce(nullif(d.recorded_name,''), nullif(b.memo,''), 'Card repayment') AS memo, -b.cents AS cents,
               r.statement_id, linked.id AS bank_id, linked.posted_on AS matched_on,
               b.account AS other_account, NULL AS later_payment_on
        FROM card_repayments r JOIN bank_decisions d ON d.id=r.decision_id
        JOIN bank_lines b ON b.decision_id=d.id
        LEFT JOIN bank_decisions match ON match.matched_transfer=d.id
        LEFT JOIN bank_lines linked ON linked.decision_id=match.id
        WHERE d.target=?
    """, (account,))]


def add_card_credits(db, account, lines, statement_id=None):
    """Identify the original card row and include its bank offset exactly once."""
    originals = {r["id"]: r for r in lines if isinstance(r["id"], int)}
    for row in db.execute("""
        SELECT b.id, b.source_key, b.memo, b.posted_on, b.cents, b.account, d.target,
               cc.decision_id, cc.statement_id, linked.id AS bank_id, linked.posted_on AS matched_on
        FROM card_credits cc JOIN bank_decisions d ON d.id=cc.decision_id
        JOIN bank_lines b ON b.decision_id=d.id
        LEFT JOIN bank_decisions match ON match.matched_transfer=d.id
        LEFT JOIN bank_lines linked ON linked.decision_id=match.id
        WHERE b.account=? OR (d.target=? AND EXISTS (SELECT 1 FROM chart WHERE code=d.target AND kind='bank'))
    """, (account, account)):
        credit = dict(card_credit_id=row["decision_id"], credit_reference=imported_id(row["source_key"]))
        if account == row["account"]:
            if row["id"] in originals:
                originals[row["id"]].update(credit, other_account=row["target"])
        elif statement_id is None or row["statement_id"] == statement_id:
            lines.append(dict(credit, id=f"Card credit #{row['decision_id']}", posted_on=row["posted_on"],
                              memo=row["memo"], cents=-row["cents"], statement_id=row["statement_id"],
                              other_account=row["account"], bank_id=row["bank_id"], matched_on=row["matched_on"],
                              later_payment_on=None))


def register_order(row):
    if "card_credit_id" in row and isinstance(row["id"], str):
        return row["posted_on"], 3, row["card_credit_id"]
    if "repayment_id" in row:
        return row["posted_on"], 2, row["repayment_id"]
    return row["posted_on"], int("payment_id" in row), row.get("payment_id", row["id"])


def clearing_marks(db):
    """Keep a mark with its register entry when an imported match comes or goes."""
    marks = {}
    for line, payment, repayment, status, revision in db.execute(
            "SELECT line_id, payment_id, repayment_id, status, revision FROM clearing_marks"):
        key = line or (f"Payment #{payment}" if payment else f"Repayment #{repayment}")
        marks[key] = status, revision
    for key, status, revision in db.execute("""
            SELECT cc.decision_id, cc.clearing, cc.revision FROM card_credits cc
            JOIN bank_decisions d ON d.id=cc.decision_id JOIN chart a ON a.code=d.target
            WHERE a.kind='bank'"""):
        marks[f"Card credit #{key}"] = status, revision
    return marks


def clearing_status(marks, key, statement_id):
    if statement_id is not None:
        return "Reconciled"
    if key in marks:
        return marks[key][0]
    # Manual receipt and repayment entries start outstanding. A bank file
    # does not by itself say whether a particular entry has cleared.
    return "Unknown" if isinstance(key, int) else "Uncleared"


def clearing_token(account, row, revision):
    return chart.fingerprint([account, row["id"], row.get("decision_id"), row.get("deposit_id"),
                              row.get("bank_id"), row["posted_on"], row["cents"], revision])


def mark(db, fields):
    if set(fields) != {"account", "id", "token", "clearing"} or fields["clearing"] not in ("Unknown", "Uncleared", "Cleared"):
        raise ValueError("Choose Unknown, Uncleared or Cleared. Only a completed statement can reconcile an entry.")
    account, key, status = fields["account"], fields["id"], fields["clearing"]
    data = reconcile_data(db, account)
    row = next((r for r in data["lines"] if type(key) is type(r["id"]) and r["id"] == key), None)
    if not row or row["statement_id"] or row["clearing_token"] != fields["token"]:
        raise ValueError("This register entry changed or was reconciled. Refresh before changing its status.")
    if row["clearing"] == status:
        return {"clearing": status, "clearing_token": row["clearing_token"]}
    line = key if isinstance(key, int) else None
    if line is None and row.get("card_credit_id"):
        db.execute("UPDATE card_credits SET clearing=?,revision=revision+1 WHERE decision_id=?",
                   (status, row["card_credit_id"]))
    else:
        db.execute("""
            INSERT INTO clearing_marks(line_id,payment_id,repayment_id,status) VALUES (?,?,?,?)
            ON CONFLICT DO UPDATE SET status=excluded.status, revision=revision+1
        """, (line, row.get("payment_id"), row.get("repayment_id"), status))
    revision = clearing_marks(db)[key][1]
    return {"clearing": status, "clearing_token": clearing_token(account, row, revision)}


def reconcile_data(db, account):
    statements = history(db, account)
    lines = db.execute("""
        SELECT b.id, b.posted_on, b.memo, b.cents, c.statement_id, b.decision_id, d.id AS deposit_id,
               d.later_payment_on
        FROM bank_lines b LEFT JOIN deposit_summary d ON d.line_id = b.id
        LEFT JOIN cleared c ON c.line_id = b.id
        LEFT JOIN bank_decisions review ON review.id=b.decision_id
        LEFT JOIN card_repayments rep ON rep.decision_id=review.matched_transfer
        LEFT JOIN card_credits cc ON cc.decision_id=review.matched_transfer
        WHERE b.account = ? AND d.direct_account IS NULL AND rep.decision_id IS NULL AND cc.decision_id IS NULL
          AND (b.decision_id IS NOT NULL OR d.id IS NOT NULL)
        ORDER BY b.posted_on, b.id
    """, (account,))
    opening = db.execute("SELECT statement FROM opening_bank WHERE account=?", (account,)).fetchone()
    pending = db.execute("""
        SELECT id,posted_on,memo,cents FROM bank_lines b WHERE account=? AND decision_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM deposit_links WHERE line_id=b.id) ORDER BY posted_on,id
    """, (account,))
    retired = [dict(json.loads(r[0]), reopened=r[1]) for r in db.execute(
        "SELECT snapshot,reopened FROM retired_statements WHERE account=? ORDER BY id DESC", (account,))]
    reviewed = [dict(r) for r in lines] + direct_register(db, account) + repayment_register(db, account)
    add_card_credits(db, account, reviewed)
    reviewed.sort(key=register_order)
    marks = clearing_marks(db)
    for row in reviewed:
        key = row["id"]
        row["clearing"] = clearing_status(marks, key, row["statement_id"])
        if not row["statement_id"]:
            row["clearing_token"] = clearing_token(account, row, marks.get(key, (None, 0))[1])
    attach_clearances(db, account, retired, statements, reviewed)
    return {"retired": retired, "history": statements, "lines": reviewed,
            "pending": [dict(r) for r in pending], "opening": opening[0] if opening else None}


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
    if not prior and current["opening"] is not None and opening != current["opening"]:
        raise ValueError("Start with the imported statement balance.")
    outstanding = {r["id"]: r for r in current["lines"] if not r["statement_id"] and r["posted_on"] <= end}
    eligible = {key: r for key, r in outstanding.items()
                if (r["later_payment_on"] or r.get("matched_on") or "") <= end}
    bank_ids = selection(fields.get("entries"), allow_empty=True)
    payment_ids = selection(fields.get("payment_ids", []), allow_empty=True)
    repayment_ids = selection(fields.get("repayment_ids", []), allow_empty=True)
    credit_ids = selection(fields.get("card_credit_ids", []), allow_empty=True)
    ids = bank_ids + [f"Payment #{n}" for n in payment_ids] + [f"Repayment #{n}" for n in repayment_ids]
    ids.extend(f"Card credit #{n}" for n in credit_ids)
    if any(key not in eligible for key in ids):
        raise ValueError("A selection is unavailable. Check the account, date and cleared entries.")
    if opening + sum(eligible[key]["cents"] for key in ids) != closing:
        raise ValueError("The difference must be exactly $0.00 before finishing.")
    pending = [r["id"] for r in current["pending"] if r["posted_on"] <= end]
    deferred = sorted(set(outstanding).difference(ids).union(pending), key=lambda k: (isinstance(k, str), k))
    note = fields.get("note", "")
    if not isinstance(note, str) or len(note) > 500 or (pending and not note.strip()):
        raise ValueError("Explain outstanding rows through the statement date in up to 500 characters.")
    count = fields.get("count")
    start = outflow = inflow = None
    if count is not None:
        start = fields.get("start")
        validate_date(start)
        close = db.execute("SELECT day FROM cutover").fetchone()
        last = prior[0]["ended_on"] if prior else close[0] if close else None
        if start > end or (last and (date.fromisoformat(start) - date.fromisoformat(last)).days != 1):
            raise ValueError("Check statement coverage. Start the day after the previous close.")
        outflow, inflow = balance(fields.get("outflow")), balance(fields.get("inflow"))
        if (type(count) is not int or count != len(ids)
                or outflow != sum(max(0, -eligible[k]["cents"]) for k in ids)
                or inflow != sum(max(0, eligible[k]["cents"]) for k in ids)):
            raise ValueError("Check the statement count and both totals. Offsetting entries may be missing.")
        if deferred and not note.strip():
            raise ValueError("Explain the outstanding rows before verifying coverage.")
    key = db.execute("INSERT INTO statements(account, ended_on, opening, closing) VALUES (?, ?, ?, ?)",
                     (account, end, opening, closing)).lastrowid
    db.execute("INSERT INTO coverage VALUES (?,?,?,?,?,?,?)",
               (key, start, outflow, inflow, count, note.strip(), ", ".join(map(str, deferred))))
    db.executemany("INSERT INTO cleared(statement_id, line_id) VALUES (?, ?)", [(key, i) for i in bank_ids])
    db.executemany("INSERT INTO payment_clearances(statement_id, payment_id) VALUES (?, ?)",
                   [(key, i) for i in payment_ids])
    db.executemany("UPDATE card_repayments SET statement_id=? WHERE decision_id=?",
                   [(key, i) for i in repayment_ids])
    db.executemany("UPDATE card_credits SET statement_id=? WHERE decision_id=?",
                   [(key, i) for i in credit_ids])


def reopen(db, fields):
    prior = history(db, fields.get("account"))
    key = identifier(fields.get("id"))
    if not prior or prior[0]["id"] != key:
        raise ValueError("Only the latest statement in this account can be reopened.")
    details = [dict(r) for r in db.execute("""
        SELECT b.id,b.posted_on,b.memo,b.cents,b.source_key,d.later_payment_on
        FROM bank_lines b JOIN cleared c ON c.line_id=b.id LEFT JOIN deposit_summary d ON d.line_id=b.id
        WHERE c.statement_id=? ORDER BY b.posted_on,b.id""", (key,))]
    details.extend(r for r in direct_register(db, prior[0]["account"]) if r["statement_id"] == key)
    details.extend(r for r in repayment_register(db, prior[0]["account"]) if r["statement_id"] == key)
    add_card_credits(db, prior[0]["account"], details, key)
    details.sort(key=register_order)
    db.execute("INSERT INTO retired_statements(id,account,snapshot) VALUES (?,?,?)",
               (key, prior[0]["account"], json.dumps({**prior[0], "lines": details})))
    db.execute("DELETE FROM cleared WHERE statement_id=?", (key,))
    db.execute("DELETE FROM payment_clearances WHERE statement_id=?", (key,))
    db.execute("UPDATE card_repayments SET statement_id=NULL WHERE statement_id=?", (key,))
    db.execute("UPDATE card_credits SET statement_id=NULL WHERE statement_id=?", (key,))
    db.execute("DELETE FROM statements WHERE id=?", (key,))


def spending_total(db, start, end):
    """Read the working total for History without loading payees or item details."""
    return db.execute("""
        SELECT coalesce((SELECT sum(cents) FROM expenses WHERE paid_on BETWEEN :start AND :end), 0)
             - coalesce((SELECT sum(b.cents) FROM bank_lines b JOIN bank_decisions d ON d.id=b.decision_id
                         WHERE d.kind='refund' AND b.posted_on BETWEEN :start AND :end), 0)
    """, {"start": start, "end": end}).fetchone()[0]


def spending(db, start, end):
    validate_date(start)
    validate_date(end)
    if start > end:
        raise ValueError("The start date must be on or before the end date.")
    rows = with_items(db, db.execute("""
        SELECT e.*, coalesce(b.account, f.account) AS account FROM expenses e
        LEFT JOIN funding f ON f.expense=e.id
        LEFT JOIN bank_decisions d ON d.expense_id = e.id
        LEFT JOIN bank_lines b ON b.decision_id = d.id
        WHERE e.paid_on BETWEEN ? AND ? ORDER BY e.paid_on DESC, e.id DESC
    """, (start, end)))
    rows.extend(dict(r) for r in db.execute("""
        SELECT b.id, b.account, b.posted_on AS paid_on, d.refund_payee AS payee, d.target AS category,
               b.memo AS description, b.bank_text, -b.cents AS cents FROM bank_lines b
        JOIN bank_decisions d ON d.id=b.decision_id WHERE d.kind='refund' AND b.posted_on BETWEEN ? AND ?
    """, (start, end)))
    rows.sort(key=lambda r: r["paid_on"], reverse=True)
    totals = defaultdict(int)
    for r in rows:
        totals[r["category"]] += r["cents"]
    return {"start": start, "end": end, "expenses": rows, "categories_total": totals,
            "total": sum(totals.values())}
