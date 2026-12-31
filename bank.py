"""Local bank review. The caller wraps every write in a single immediate transaction."""

import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from datetime import date

import automation
import billing
from expenses import amount_in_cents, check_reviewed_matches, record, validate_date, validated_payee, with_items
import chart
import opening
import statements
from fields import TRANSACTION_DESCRIPTION_LIMIT, identifier, imported_id, selection

MAX_FILE = 256 * 1024
MAX_ROWS = 1000


def initialize(db):
    legacy = db.execute("PRAGMA table_info(bank_decisions)").fetchall()
    upgrade = legacy and "target" not in {r[1] for r in legacy}
    if upgrade:
        # Rebuild both constrained tables in one transaction. Other tables
        # keep referencing the original names, including cleared line IDs.
        sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='bank_decisions'").fetchone()
    decisions = "new_decisions" if upgrade else "bank_decisions"
    lines = "new_lines" if upgrade else "bank_lines"
    db.execute(f"""
        CREATE TABLE IF NOT EXISTS {decisions} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('match','create','transfer','income','owner','refund','carry')),
            expense_id INTEGER UNIQUE REFERENCES expenses(id),
            target TEXT,
            CHECK ((kind IN ('match','create')) = (expense_id IS NOT NULL))
        )
    """)
    db.execute(f"""
        CREATE TABLE IF NOT EXISTS {lines} (
            id INTEGER PRIMARY KEY,
            account TEXT NOT NULL REFERENCES chart(code),
            source_key TEXT NOT NULL,
            posted_on TEXT NOT NULL,
            memo TEXT NOT NULL,
            cents INTEGER NOT NULL CHECK (typeof(cents) = 'integer' AND cents != 0),
            decision_id INTEGER REFERENCES bank_decisions(id),
            UNIQUE(account, source_key)
        )
    """)
    if upgrade:
        db.execute("INSERT INTO new_decisions SELECT *,NULL FROM bank_decisions")
        db.execute("INSERT INTO new_lines SELECT * FROM bank_lines")
        db.execute("DROP TABLE bank_lines")
        db.execute("DROP TABLE bank_decisions")
        db.execute("ALTER TABLE new_decisions RENAME TO bank_decisions")
        db.execute("ALTER TABLE new_lines RENAME TO bank_lines")
        if sequence:
            db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='bank_decisions'", (sequence[0],))
    columns = {r[1] for r in db.execute("PRAGMA table_info(bank_lines)")}
    for name in ("bank_text", "deposit_memo"):
        if name not in columns:
            db.execute(f"ALTER TABLE bank_lines ADD COLUMN {name} TEXT")
    columns = {r[1] for r in db.execute("PRAGMA table_info(bank_decisions)")}
    if "refund_payee" not in columns:
        # Earlier refunds have no recorded payee. Keep the imported bank row untouched.
        db.execute("ALTER TABLE bank_decisions ADD COLUMN refund_payee TEXT NOT NULL DEFAULT ''")
    if "income_description" not in columns:
        db.execute("ALTER TABLE bank_decisions ADD COLUMN income_description TEXT NOT NULL DEFAULT ''")
    if "recorded_name" not in columns:
        db.execute("ALTER TABLE bank_decisions ADD COLUMN recorded_name TEXT NOT NULL DEFAULT ''")
    # A later bank match has its own undo ID. The original transfer owns the posting.
    if "matched_transfer" not in columns:
        db.execute("ALTER TABLE bank_decisions ADD COLUMN matched_transfer INTEGER REFERENCES bank_decisions(id)")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_transfer_match ON bank_decisions(matched_transfer)
                  WHERE matched_transfer IS NOT NULL""")
    # The recorded repayment owns the opposite register entry. A later
    # import adds evidence to that entry, even when it has a different date.
    db.execute("""CREATE TABLE IF NOT EXISTS card_repayments (
        decision_id INTEGER PRIMARY KEY REFERENCES bank_decisions(id) ON DELETE CASCADE,
        statement_id INTEGER REFERENCES statements(id)
    )""")
    # The card import owns the credit. A bank offset can clear separately.
    # An equity offset has no second register entry or match.
    db.execute("""CREATE TABLE IF NOT EXISTS card_credits (
        decision_id INTEGER PRIMARY KEY REFERENCES bank_decisions(id) ON DELETE CASCADE,
        statement_id INTEGER REFERENCES statements(id),
        clearing TEXT NOT NULL DEFAULT 'Uncleared' CHECK(clearing IN ('Unknown','Uncleared','Cleared')),
        revision INTEGER NOT NULL DEFAULT 0
    )""")
    if "equity_description" not in {r[1] for r in db.execute("PRAGMA table_info(card_credits)")}:
        db.execute("ALTER TABLE card_credits ADD COLUMN equity_description TEXT NOT NULL DEFAULT ''")
    # Keep the suggestion as confirmed, even after the rule is replaced or deleted.
    for name, kind in (("category_rule_id", "INTEGER"), ("rule_account", "TEXT"),
                       ("rule_memo", "TEXT"), ("rule_category", "TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE bank_decisions ADD COLUMN {name} {kind}")
    db.execute("CREATE INDEX IF NOT EXISTS bank_amount ON bank_lines(posted_on, cents)")
    db.execute("CREATE INDEX IF NOT EXISTS bank_review ON bank_lines(decision_id)")


def parse_csv(content):
    if not isinstance(content, str) or not content or len(content.encode()) > MAX_FILE:
        raise ValueError("Choose a nonempty CSV file up to 256 KB.")
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
    try:
        headers = [name.strip().lower() for name in next(reader, [])]
        required = {"date", "description", "amount"}
        if len(set(headers)) != len(headers) or set(headers) - {"id", "bank_text", "deposit_memo"} != required:
            raise ValueError("Use date, description, amount and optionally id, bank_text and deposit_memo "
                             "as the column names.")
        rows = []
        seen = set()
        for fields in reader:
            if not fields:
                continue
            if len(rows) == MAX_ROWS:
                raise ValueError("Use a file with at most 1,000 transactions.")
            if len(fields) != len(headers) or any("\x00" in value for value in fields):
                raise ValueError(f"Check the columns on line {reader.line_num}.")
            row = {key: value.strip() for key, value in zip(headers, fields)}
            ref = row.get("id")
            if ref is not None:
                if not ref or len(ref) > 120 or ref in seen:
                    raise ValueError(f"Use a unique, nonempty id up to 120 characters on line {reader.line_num}.")
                seen.add(ref)
            if len(row["description"]) > TRANSACTION_DESCRIPTION_LIMIT:
                raise ValueError(f"Enter a description up to {TRANSACTION_DESCRIPTION_LIMIT} characters on line {reader.line_num}.")
            amount = row["amount"]
            try:
                validate_date(row["date"])
                cents = amount_in_cents(amount[1:] if amount.startswith(("-", "+")) else amount)
            except ValueError as exc:
                raise ValueError(f"Check the date or amount on line {reader.line_num}.") from exc
            raw = row.get("bank_text") or None
            if not row["description"]:
                if not ref:
                    raise ValueError(f"A blank description requires a unique id on line {reader.line_num}.")
                if amount.startswith("-") and not raw:
                    raise ValueError(f"Include bank_text for a debit without a description on line {reader.line_num}.")
            if raw and len(raw) > 500:
                raise ValueError(f"Use up to 500 characters of bank text on line {reader.line_num}.")
            # Omitted means use the bank description. An explicit empty memo must stay empty.
            deposit_memo = row.get("deposit_memo")
            if amount.startswith("-"):
                if deposit_memo:
                    raise ValueError(f"Leave deposit_memo empty for money out on line {reader.line_num}.")
                deposit_memo = None
                cents = -cents
            elif deposit_memo is not None:
                if not ref:
                    raise ValueError(f"Include a unique id for deposit_memo on line {reader.line_num}.")
                if len(deposit_memo) > TRANSACTION_DESCRIPTION_LIMIT:
                    raise ValueError(f"Deposit memo exceeds {TRANSACTION_DESCRIPTION_LIMIT} characters "
                                     f"on line {reader.line_num}.")
            rows.append((row["date"], row["description"], cents, ref, raw, deposit_memo))
    except csv.Error as exc:
        raise ValueError(f"Check CSV formatting near line {reader.line_num}.") from exc
    if not rows:
        raise ValueError("Add at least one transaction below the column names.")
    return rows


def import_csv(db, account, content):
    chart.check(db, account, "bank", "card")
    rows = sorted(parse_csv(content), key=lambda r: (*r[:4], r[4] or ""))
    # Without stable IDs, recognize a whole repeated batch, including multiplicities.
    # A subset or overlapping batch stays reviewable rather than losing a real payment.
    # Preserve the existing batch keys. Only rows with stable IDs can carry a deposit memo.
    width = 5 if any(r[4] for r in rows) else 4
    identity = [r[:width] for r in rows]
    batch = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    first = db.execute("SELECT coalesce(max(id),0)+1 FROM bank_lines").fetchone()[0]
    added = 0
    for index, (day, memo, cents, ref, raw, deposit_memo) in enumerate(rows):
        key = "id:" + ref if ref else f"batch:{batch}:{index}"
        prior = db.execute("""
            SELECT posted_on, memo, cents, bank_text, deposit_memo FROM bank_lines WHERE account = ? AND source_key = ?
        """, (account, key)).fetchone()
        if prior is not None:
            if tuple(prior) != (day, memo, cents, raw, deposit_memo):
                raise ValueError("An existing transaction id has different details. Check the file and account.")
            continue
        db.execute("""
            INSERT INTO bank_lines(account, source_key, posted_on, memo, cents, bank_text, deposit_memo)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (account, key, day, memo, cents, raw, deposit_memo))
        added += 1
    if added:
        db.row_factory = sqlite3.Row
        automation.process(db, first)
    return {"added": added, "skipped": len(rows) - added}


def queue(db):
    """One row per bank entry. Only a pair reviewed together shares a decision."""
    db.row_factory = sqlite3.Row
    lines = [dict(row) for row in db.execute("""
        SELECT l.id, l.account, l.posted_on, l.memo, l.bank_text, l.deposit_memo, l.source_key, l.cents, l.decision_id,
               CASE WHEN dep.id IS NOT NULL THEN 'payment' ELSE d.kind END AS kind,
               d.target, d.matched_transfer, d.income_description, dep.id AS deposit_id, dep.payment_id,
               dep.later_payment_on, dep.direct_account, rep.decision_id AS repayment_id,
               cc.decision_id AS card_credit_id, cc.equity_description,
               (cc.decision_id IS NOT NULL AND coalesce(destination.kind='equity',0)) AS equity_credit,
               p.invoice_id, p.invoice_numbers,
               p.invoice_labels, p.credit_remaining,
               CASE WHEN d.kind='refund' THEN d.refund_payee
                    WHEN rep.decision_id IS NOT NULL THEN repayment.recorded_name
                    WHEN d.kind IN ('income','transfer') THEN d.recorded_name ELSE e.payee END AS payee,
               d.category_rule_id, d.rule_account, d.rule_memo, d.rule_category,
               d.expense_id, e.category, other.account AS paired_account, other.id AS paired_id,
               other.source_key AS paired_key,
               coalesce(c.statement_id, pc.statement_id,
                        CASE WHEN d.matched_transfer IS NOT NULL THEN coalesce(rep.statement_id,cc.statement_id) END) AS statement_id,
               coalesce(c.statement_id, oc.statement_id, pc.statement_id, rep.statement_id, cc.statement_id) AS locked
        FROM bank_lines l
        LEFT JOIN deposit_summary dep ON dep.line_id = l.id
        LEFT JOIN payment_summary p ON p.id = dep.payment_id
        LEFT JOIN payment_clearances pc ON pc.payment_id=dep.payment_id
        LEFT JOIN bank_decisions d ON d.id = l.decision_id
        LEFT JOIN expenses e ON e.id = d.expense_id
        LEFT JOIN card_repayments rep ON rep.decision_id=coalesce(d.matched_transfer,d.id)
        LEFT JOIN card_credits cc ON cc.decision_id=coalesce(d.matched_transfer,d.id)
        LEFT JOIN chart destination ON destination.code=d.target
        LEFT JOIN bank_decisions repayment ON repayment.id=rep.decision_id
        LEFT JOIN bank_decisions later ON later.matched_transfer = d.id
        LEFT JOIN bank_lines other ON other.id != l.id
          AND other.decision_id = coalesce(d.matched_transfer, later.id, l.decision_id)
        LEFT JOIN cleared c ON c.line_id = l.id
        LEFT JOIN cleared oc ON oc.line_id = other.id AND other.decision_id = l.decision_id
        ORDER BY l.posted_on DESC, l.account, l.id
    """)]
    groups = {r["id"]: r for r in lines if r["deposit_id"] and not r["payment_id"]}
    if groups:
        for item in db.execute("""
            SELECT d.line_id, p.id, i.customer, p.paid_on, p.cents, p.invoice_labels
            FROM deposit_links d JOIN payment_summary p ON p.id=d.payment_id
            JOIN invoices i ON i.id=p.invoice_id ORDER BY d.line_id, p.id
        """):
            if item["line_id"] in groups:
                groups[item["line_id"]].setdefault("payments", []).append(dict(item))
    available = Counter((r["account"], r["posted_on"], r["cents"]) for r in lines if not r["kind"])
    waiting = Counter((r["target"], r["posted_on"], -r["cents"]) for r in lines
                      if r["kind"] == "transfer" and r["target"] and not r["paired_id"] and not r["equity_credit"])
    deposits = Counter()
    by_day = {}
    for payment in billing.payments_available(db, include_direct=True):
        if payment["statement_id"]:
            continue
        day, amount = payment["paid_on"], payment["cents"]
        deposits[payment["direct_account"], day, amount] += 1
        if not payment["direct_account"]:
            by_day.setdefault(day, []).append(amount)
    second = {day: sorted(values)[1] for day, values in by_day.items() if len(values) >= 2}
    rules = {(r["account"], r["normalized"]): r for r in db.execute("SELECT * FROM category_rules")}
    all_rows = Counter((r["account"], r["posted_on"], r["cents"]) for r in lines)
    expenses = Counter((row[0], -row[1], row[2]) for row in db.execute("""
        SELECT paid_on, cents, f.account FROM expenses e LEFT JOIN funding f ON f.expense=e.id
        WHERE e.id NOT IN (SELECT expense_id FROM bank_decisions WHERE expense_id IS NOT NULL)
    """))
    cards = set(chart.codes(db, "card"))
    accounts = [r[0] for r in db.execute("SELECT code FROM chart WHERE kind IN ('bank','card')")]
    marks = statements.clearing_marks(db)
    for line in lines:
        line["imported_id"] = imported_id(line["source_key"])
        line["paired_imported_id"] = imported_id(line.pop("paired_key"))
        if line["kind"]:
            # A paired transfer can be locked because its other side was
            # reconciled. Only this account's own entry supplies its status.
            key = line["id"]
            if line["direct_account"]:
                key = f"Payment #{line['payment_id']}"
            elif line["repayment_id"] and line["matched_transfer"]:
                key = f"Repayment #{line['repayment_id']}"
            elif line["card_credit_id"] and line["matched_transfer"]:
                key = f"Card credit #{line['card_credit_id']}"
            line["clearing"] = statements.clearing_status(marks, key, line["statement_id"])
            continue
        account, day, cents = line["account"], line["posted_on"], line["cents"]
        line["similar"] = all_rows[account, day, cents] > 1
        line["transfers"] = (waiting[account, day, cents]
                             + sum(available[a, day, -cents] for a in accounts if a != account))
        line["matches"] = expenses[day, cents, account] + expenses[day, cents, None]
        if account not in cards:
            line["matches"] += deposits[None, day, cents] + deposits[account, day, cents]
            if day in second and cents > second[day]:
                line["check_group"] = True
        if cents < 0:
            rule = rules.get((account, line["memo"].casefold()))
            line["suggested"] = rule["category"] if rule else None
            line["suggested_rule_id"] = rule["id"] if rule else None
    automation.explain(db, lines)
    return lines


def pending(db, key):
    db.row_factory = sqlite3.Row
    line = db.execute("""
        SELECT * FROM bank_lines WHERE id = ? AND decision_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM deposit_links WHERE line_id = bank_lines.id)
    """, (identifier(key),)).fetchone()
    if line is None:
        raise ValueError("This transaction is no longer pending. Refresh the list.")
    return line


def candidates(db, key, near=False):
    line = pending(db, key)
    day = line["posted_on"]
    values = day, 7 if near else 0, -line["cents"]
    expenses = db.execute("""
        SELECT id, payee, category, description, paid_on FROM expenses
        WHERE abs(julianday(paid_on)-julianday(?)) <= ? AND cents = ?
          AND NOT EXISTS (SELECT 1 FROM bank_decisions WHERE expense_id = expenses.id)
          AND NOT EXISTS (SELECT 1 FROM funding WHERE expense=expenses.id AND account!=?)
        ORDER BY id
    """, (*values, line["account"]))
    result = transfer_candidates(db, line, near)
    result["match"] = with_items(db, expenses)
    result["match"].sort(key=lambda r: r["paid_on"] != day)
    carry = [r for r in opening.available(db) if r["account"] == line["account"] and r["cents"] == line["cents"]]
    if carry:
        result["carry"] = carry
    if line["cents"] > 0 and line["account"] not in chart.codes(db, "card"):
        posted = date.fromisoformat(day)
        eligible = [dict(p) for p in billing.payments_available(db, include_direct=True)
                    if p["direct_account"] in (None, line["account"])
                    and abs((posted - date.fromisoformat(p["paid_on"])).days) <= (7 if near else 0)]
        eligible.sort(key=lambda r: r["paid_on"] != day)
        exact = [p for p in eligible if p["cents"] == line["cents"]]
        result["payment"] = [p for p in exact if not p["statement_id"]]
        # Also hold automatic rules when a direct receipt is already reconciled.
        if any(p["statement_id"] for p in exact):
            result["cleared_payments"] = [p for p in exact if p["statement_id"]]
        # Never guess a subset. A possible batch also holds automatic posting for review.
        # Only individual matches can explain a receipt dated after the credit.
        smaller = [p for p in eligible if not p["direct_account"] and p["paid_on"] <= day and p["cents"] < line["cents"]]
        if len(smaller) >= 2:
            result["payment_group"] = smaller
    return result


def transfer_candidates(db, line, near):
    day = line["posted_on"]
    values = day, 7 if near else 0, -line["cents"]
    transfers = db.execute("""
        SELECT id, account, memo, posted_on, bank_text, source_key FROM bank_lines
        WHERE abs(julianday(posted_on)-julianday(?)) <= ? AND cents = ? AND account != ? AND decision_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM deposit_links WHERE line_id = bank_lines.id) ORDER BY id
    """, (*values, line["account"]))
    result = {"transfer": [dict(row) for row in transfers]}
    recorded = db.execute("""
        SELECT b.id, b.decision_id, b.account, b.memo, b.posted_on, b.bank_text, b.source_key,
               rep.decision_id AS repayment_id, cc.decision_id AS card_credit_id,
               coalesce(rep.statement_id,cc.statement_id) AS statement_id, d.recorded_name
        FROM bank_decisions d JOIN bank_lines b ON b.decision_id=d.id
        LEFT JOIN card_repayments rep ON rep.decision_id=d.id
        LEFT JOIN card_credits cc ON cc.decision_id=d.id
        WHERE d.kind='transfer' AND d.target=? AND b.account!=d.target
          AND (cc.decision_id IS NULL OR EXISTS (SELECT 1 FROM chart WHERE code=d.target AND kind='bank'))
          AND abs(julianday(b.posted_on)-julianday(?)) <= ? AND b.cents=?
          AND NOT EXISTS (SELECT 1 FROM bank_decisions m WHERE m.matched_transfer=d.id)
        ORDER BY b.posted_on!=?, b.id
    """, (line["account"], *values, day))
    for row in recorded:
        item = dict(row)
        item["imported_id"] = imported_id(item.pop("source_key"))
        result.setdefault("match_transfer", []).append(item)
    if result["transfer"]:
        # A repayment moves money out of a bank account and onto a card.
        kinds = dict(db.execute("SELECT code, kind FROM chart"))
        for other in result["transfer"]:
            other["imported_id"] = imported_id(other.pop("source_key"))
            pair = (kinds[line["account"]], kinds[other["account"]])
            other["card_repayment"] = pair == (("bank", "card") if line["cents"] < 0 else ("card", "bank"))
    result["transfer"].sort(key=lambda r: r["posted_on"] != day)
    return result


def recording_options(db, key):
    """Exclude accounts with an available counterpart, even during same-day review."""
    line = pending(db, key)
    banks, cards = chart.codes(db, "bank"), chart.codes(db, "card")
    nearby = transfer_candidates(db, line, near=True)
    unavailable = {r["account"] for kind in ("transfer", "match_transfer") for r in nearby.get(kind, [])}
    unavailable.add(line["account"])
    available_banks = [a for a in banks if a not in unavailable]
    options = {}
    if line["account"] in banks:
        options["transfer_accounts"] = available_banks
        if line["cents"] < 0:
            options["repayment_accounts"] = [a for a in cards if a not in unavailable]
    elif line["account"] in cards and line["cents"] > 0:
        options["repayment_accounts"] = available_banks
        options["card_credit_accounts"] = available_banks
        options["card_credit_equity"] = [a for a in chart.codes(db, "equity") if a != "Retained earnings"]
    return {k: v for k, v in options.items() if v}


def transfer_accounts(db, key):
    return recording_options(db, key).get("transfer_accounts", [])


def decide(db, fields):
    line = pending(db, fields.get("id"))
    rule_choice = automation.confirm(db, line, fields) if "bank_rule" in fields else None
    kind = fields.get("kind")
    ids = [line["id"]]
    expense_id = target_code = matched_transfer = None
    income_description = ""
    recorded_name = ""
    suggestion = (None, None, None, None)
    if "category_rule_id" in fields:
        if kind != "create" or line["cents"] >= 0:
            raise ValueError("Only a new expense can confirm a category suggestion.")
        rule = db.execute("""
            SELECT id, account, memo, category FROM category_rules
            WHERE id=? AND account=? AND normalized=?
        """, (identifier(fields["category_rule_id"]), line["account"], line["memo"].casefold())).fetchone()
        if rule is None or rule["category"] != fields.get("category"):
            raise ValueError("This suggestion no longer matches. Refresh and review the category again.")
        suggestion = tuple(rule)
    near = fields.get("near") is True
    repayment = kind == "record_repayment"
    credit = kind in ("record_card_credit", "link_card_credit")
    offset = None
    if credit:
        if fields.get("payee") or rule_choice:
            raise ValueError("Confirm the card credit and offset account manually.")
        if kind == "link_card_credit":
            target = identifier(fields.get("target"))
            pairs = transfer_candidates(db, line, near)["transfer"]
            if "account" in fields or not any(r["id"] == target and r["card_repayment"] for r in pairs):
                raise ValueError("Check both rows and dates before linking a card credit.")
            other = pending(db, target)
            # The positive card entry owns the date and identity in either review order.
            if line["cents"] < 0:
                line, other = other, line
            ids = [line["id"]]
            offset = other["id"]
            target_code = chart.check(db, other["account"], "bank")
        else:
            target_code = fields.get("account")
            options = recording_options(db, line["id"])
            allowed = options.get("card_credit_accounts", []) + options.get("card_credit_equity", [])
            if "target" in fields or target_code not in allowed:
                raise ValueError("Choose active owner equity or a bank without an existing match within seven days.")
        equity_description = fields.get("description", "")
        if (not isinstance(equity_description, str) or "\x00" in equity_description
                or len(equity_description) > TRANSACTION_DESCRIPTION_LIMIT):
            raise ValueError(f"Use up to {TRANSACTION_DESCRIPTION_LIMIT} characters for the equity line.")
        if equity_description and target_code not in chart.codes(db, "equity"):
            raise ValueError("Only a card credit against equity can have an equity line description.")
        chart.check(db, line["account"], "card")
        kind = "transfer"
    elif repayment:
        target_code = fields.get("account")
        if "target" in fields or target_code not in recording_options(db, line["id"]).get("repayment_accounts", []):
            raise ValueError("Check the bank and card accounts and look for an existing repayment within seven days.")
        recorded_name = validated_payee(fields.get("payee", ""))
        kind = "transfer"
    elif kind == "record_transfer":
        target_code = fields.get("account")
        if target_code not in transfer_accounts(db, line["id"]) or "target" in fields or fields.get("payee"):
            raise ValueError("Choose a different bank account or check for an existing transfer within seven days.")
        kind = "transfer"
    elif kind == "match_transfer":
        matched_transfer = identifier(fields.get("target"))
        options = candidates(db, line["id"], near).get("match_transfer", [])
        chosen = next((r for r in options if r["decision_id"] == matched_transfer), None)
        if not chosen or "account" in fields or fields.get("payee"):
            raise ValueError("That transfer match is unavailable. Refresh and check both bank references.")
        if chosen["repayment_id"] or chosen["card_credit_id"]:
            if chosen["statement_id"]:
                raise ValueError("Reopen the statement for this account before matching.")
            source, target = ("bank", "card") if line["cents"] < 0 else ("card", "bank")
            chart.check(db, line["account"], source)
            chart.check(db, chosen["account"], target)
        else:
            chart.check(db, line["account"], "bank")
            chart.check(db, chosen["account"], "bank")
        kind = "transfer"
    elif kind == "carry":
        target_code = fields.get("ref")
        if not any(row["ref"] == target_code for row in candidates(db, line["id"]).get("carry", [])):
            raise ValueError("Check the outstanding reference, account and amount.")
    elif kind == "owner":
        target_code = chart.check(db, fields.get("account"), "equity")
        if target_code == "Retained earnings":
            raise ValueError("Select an owner account.")
    elif kind in ("income", "refund") and line["cents"] > 0:
        if kind == "income":
            chart.check(db, line["account"], "bank")
            recorded_name = validated_payee(fields.get("payee", ""))
            income_description = fields.get("description", "")
            if (not isinstance(income_description, str) or "\x00" in income_description
                    or len(income_description) > TRANSACTION_DESCRIPTION_LIMIT):
                raise ValueError(f"Use up to {TRANSACTION_DESCRIPTION_LIMIT} characters for the income line.")
        target_code = chart.check(db, fields.get("account"), "income" if kind == "income" else "expense")
    elif kind in ("payment", "payment_group"):
        ids = [identifier(fields.get("target"))] if kind == "payment" else selection(fields.get("payment_ids"))
        if kind == "payment_group" and len(ids) < 2:
            raise ValueError("Select at least two payments for a combined deposit.")
        options = {p["id"]: p["cents"] for p in candidates(db, line["id"], near).get(kind, [])}
        if any(key not in options for key in ids):
            raise ValueError("That match is unavailable. Refresh and check the date, amount and account.")
        if sum(options[key] for key in ids) != line["cents"]:
            raise ValueError("Payments must equal the deposit. Leave any difference pending.")
        db.execute("UPDATE arrivals SET blocked='Previously reviewed' WHERE line=?", (line["id"],))
        db.executemany("INSERT INTO deposit_links(payment_id, line_id) VALUES (?, ?)",
                       [(key, line["id"]) for key in ids])
        return
    elif kind in ("match", "transfer"):
        target = identifier(fields.get("target"))
        options = candidates(db, line["id"], near).get(kind, [])
        chosen = next((item for item in options if item["id"] == target), None)
        if chosen is None:
            raise ValueError("That match is unavailable. Refresh and check the date, amount and account.")
        if kind == "match":
            expense_id = target
        else:
            if chosen["card_repayment"]:
                recorded_name = validated_payee(fields.get("payee", ""))
            elif fields.get("payee"):
                raise ValueError("Only a card repayment can have a recorded transfer name.")
            ids.append(target)
    elif kind == "create" and line["cents"] < 0:
        matches = candidates(db, line["id"], near)["match"]
        check_reviewed_matches(fields, (item["id"] for item in matches))
        dollars, cents = divmod(-line["cents"], 100)
        purchase = {
            "paid_on": line["posted_on"], "amount": f"{dollars}.{cents:02d}",
            "payee": fields.get("payee"), "category": fields.get("category"),
            "description": fields.get("expense_memo", line["memo"]),
        }
        description = fields.get("expense_description", "")
        if description != "":
            purchase["items"] = [{"description": description, "amount": purchase["amount"]}]
        expense_id = record(db, purchase)
    else:
        raise ValueError("Choose an available review action.")
    refund_payee = validated_payee(fields.get("payee", "")) if kind == "refund" else ""
    decision = db.execute("""
        INSERT INTO bank_decisions(kind, expense_id, target, refund_payee, income_description, recorded_name,
                                   category_rule_id, rule_account, rule_memo, rule_category, matched_transfer)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
    """, (kind, expense_id, target_code, refund_payee, income_description, recorded_name, *suggestion, matched_transfer))
    db.executemany("UPDATE bank_lines SET decision_id = ? WHERE id = ?",
                   [(decision.lastrowid, key) for key in ids])
    if repayment:
        db.execute("INSERT INTO card_repayments(decision_id) VALUES (?)", (decision.lastrowid,))
    if credit:
        db.execute("INSERT INTO card_credits(decision_id,equity_description) VALUES (?,?)",
                   (decision.lastrowid, equity_description))
        if offset is not None:
            # Keep a separate undo for the bank evidence, just like a later match.
            decide(db, dict(id=offset, kind="match_transfer", target=decision.lastrowid, near=near))
    if rule_choice:
        automation.record_rule(db, line["id"], rule_choice, manual=True)


def undo_deposit(db, key):
    if not db.execute("""
        DELETE FROM deposit_links WHERE line_id = (SELECT line_id FROM deposit_summary WHERE id = ?)
        AND line_id NOT IN (SELECT line_id FROM cleared)
        AND payment_id NOT IN (SELECT payment_id FROM payment_clearances)
    """, (identifier(key),)).rowcount:
        raise ValueError("Check the deposit link or reopen its statement first.")


def undo(db, key):
    # A distinct, never-reused decision ID prevents an old tab from undoing a new match.
    key = identifier(key)
    if db.execute("SELECT 1 FROM cleared JOIN bank_lines ON id=line_id WHERE decision_id=?", (key,)).fetchone():
        raise ValueError("Reopen the relevant statement before changing a cleared transaction.")
    if db.execute("""
        SELECT 1 FROM bank_decisions d JOIN card_repayments r ON r.decision_id=coalesce(d.matched_transfer,d.id)
        WHERE d.id=? AND r.statement_id IS NOT NULL
    """, (key,)).fetchone():
        raise ValueError("Reopen the statement for the other side of the repayment first.")
    if db.execute("""
        SELECT 1 FROM bank_decisions d JOIN card_credits c ON c.decision_id=coalesce(d.matched_transfer,d.id)
        WHERE d.id=? AND c.statement_id IS NOT NULL
    """, (key,)).fetchone():
        raise ValueError("Reopen the bank statement before changing this card credit.")
    decision = db.execute("SELECT kind, expense_id FROM bank_decisions WHERE id = ?", (key,)).fetchone()
    if decision is None:
        raise ValueError("That decision has already been undone. Refresh the list.")
    if db.execute("SELECT 1 FROM bank_decisions WHERE matched_transfer=?", (key,)).fetchone():
        raise ValueError("Undo the later bank match before removing the original transfer.")
    if decision[0] == "owner" and db.execute(
        "SELECT 1 FROM receipts WHERE withdrawal_id = ?", (key,)
    ).fetchone():
        raise ValueError("Unlink all receipts before removing the owner withdrawal.")
    if decision[0] == "refund" and db.execute(
        "SELECT 1 FROM receipts WHERE refund_id = ?", (key,)
    ).fetchone():
        raise ValueError("Unlink all receipts before removing the card refund.")
    if decision[0] == "create" and db.execute(
        "SELECT 1 FROM receipts WHERE expense_id = ?", (decision[1],)
    ).fetchone():
        raise ValueError("Unlink the receipt before removing the expense.")
    db.execute("""UPDATE arrivals SET blocked='Previously reviewed' WHERE line IN
                  (SELECT id FROM bank_lines WHERE decision_id=?)""", (key,))
    db.execute("UPDATE bank_lines SET decision_id = NULL WHERE decision_id = ?", (key,))
    db.execute("DELETE FROM bank_decisions WHERE id = ?", (key,))
    if decision[0] == "create":
        db.execute("INSERT INTO retired_expense_ids (id) VALUES (?)", (decision[1],))
        db.execute("DELETE FROM expenses WHERE id = ?", (decision[1],))
