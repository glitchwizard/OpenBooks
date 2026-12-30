"""Immutable source revisions in a non-posting library, separate from the cash ledger."""

import base64
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime

import billing
import chart
import history_cash
import receipts
import statements
from expenses import validate_date
from fields import required_text
from source_checks import (DELETED_POSTING, DOCUMENTS, TYPES, check_links, check_reconciliation_detail,
                           kind, marked_deleted, received_layout, references, require, reviewed_position_changes,
                           reviewed_preview_repeats, timesheet_key)

LIMIT = 16 * 1024 * 1024
IMPORT_RECORDS = 10_000
COMPARE_BATCHES = 3
COMPARE_RECORDS = COMPARE_BATCHES * IMPORT_RECORDS
COMPARE_LIMIT = COMPARE_BATCHES * LIMIT


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS source_revisions (
        version INTEGER PRIMARY KEY, source TEXT NOT NULL, ref TEXT NOT NULL,
        payload TEXT NOT NULL, content BLOB, recorded TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS restored_work (
        ref TEXT PRIMARY KEY, version INTEGER UNIQUE REFERENCES source_revisions(version),
        local_id INTEGER UNIQUE REFERENCES time_entries(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS revisions_by_ref ON source_revisions(ref,version)")
    db.execute("""CREATE VIEW IF NOT EXISTS source_latest AS SELECT * FROM source_revisions
               WHERE version IN (SELECT max(version) FROM source_revisions GROUP BY ref)""")


def current(db):
    return {ref: json.loads(text) for ref, text in db.execute("SELECT ref,payload FROM source_latest")}


def identity(db):
    value = db.execute("SELECT source FROM source_revisions LIMIT 1").fetchone()
    return value[0] if value else None


def prepare(row):
    entity = kind(row["id"])
    require("sha256" not in row and "format" not in row, "Reserve sha256 and format for computed file details.")
    if "file" not in row:
        return None
    require(entity in DOCUMENTS and isinstance(row["file"], str), "Check document data.")
    content = base64.b64decode(row.pop("file"), validate=True)
    extension = next((ext for sig, ext in receipts.FORMATS.items() if content.startswith(sig)), None)
    require(extension and len(content) <= receipts.MAX_BYTES, "Supply PDF, JPEG or PNG up to 5 MB.")
    row.update(sha256=hashlib.sha256(content).hexdigest(), format=extension)
    return content


def validate(records, db, problems, incoming=()):
    refs, warnings = {}, defaultdict(list)
    for key, row in records.items():
        if key in problems:
            continue
        try:
            refs[key] = references(row, warnings[key].append, incoming=key in incoming)
        except ValueError as exc:
            problems[key] = str(exc)
    parents, _, layout_errors = received_layout(records)
    for child, parent in parents.items():
        if child in refs and parent not in refs[child]:
            refs[child].append(parent)
    for key, message in layout_errors.items():
        parent = records[key].get("received_parent")
        if key in incoming or (isinstance(parent, str) and parent in incoming):
            problems.setdefault(key, message)
        else:
            warnings[key].append(message)
    check_links(records, refs, chart.records(db), problems, warnings)
    if not problems:
        try:
            projection = history_cash.project(records)
            history_cash.check_details(records, projection[0], warnings)
            for key, message in projection[1].items():
                warnings[key].append(message)
            if any(kind(e["id"]) == "account" and e["original"] for e in projection[0]):
                reports(records, "1000-01-01", "9999-12-31", projection)
        except history_cash.LinkError as exc:
            problems[exc.ref] = str(exc)
    return refs, {k: v for k, v in warnings.items() if v}


def plan(db, fields, compare=False, save=False, period=None):
    require(not set(fields) - {"records", "source", "token", "accept_changes"}, "Unexpected package fields.")
    source = required_text(fields, "source", 120)
    require(identity(db) in (None, source), "Use a separate company copy for another source.")
    rows = fields.get("records")
    # A comparison needs the complete inventory, including earlier imports.
    require(not (compare and save), "Comparisons cannot save records.")
    limit = COMPARE_RECORDS if compare else IMPORT_RECORDS
    scope = "comparison" if compare else "batch"
    require(isinstance(rows, list) and 0 < len(rows) <= limit, f"Supply 1–{limit:,} records per {scope}.")
    before = current(db)
    changes, files, problems, invalid = {}, {}, {}, []
    for n, raw in enumerate(rows, 1):
        try:
            require(isinstance(raw, dict), "Expected a record.")
            if raw.get("type") == "timesheet" and "id" not in raw:
                raw = dict(raw, id=timesheet_key(raw))
            key = raw.get("id")
            entity = kind(key)
            if raw.get("type") == "timesheet":
                require(entity == "timesheet", "Use a timesheet reference for a report row.")
            if entity == "timesheet" and key in before:
                require(timesheet_key(raw) == timesheet_key(before[key]),
                        "Keep the original report and row for this timesheet reference.")
        except ValueError as exc:
            invalid.append(dict(id=f"Row {n}", state="unsupported", problem=str(exc)))
            continue
        if key in changes:
            problems[key] = "Duplicate source identity in this batch."
            continue
        row = changes[key] = dict(raw)
        try:
            files[key] = prepare(row)
            if key in before and before[key].get("sha256") and not files[key]:
                problems[key] = "Original file is missing from the new copy."
        except ValueError as exc:
            problems[key] = str(exc)
    combined = changes if compare else {**before, **changes}
    _, warnings = validate(combined, db, problems, changes)
    # An intervening open register entry cannot erase a past conversion.
    if not compare:
        for key, row in changes.items():
            if key in before and kind(key) == "time" and row.get("status") == "unbilled":
                converted = db.execute("""SELECT 1 FROM source_revisions WHERE ref=?
                                        AND json_extract(payload, '$.status')='converted' LIMIT 1""", (key,))
                if converted.fetchone():
                    problems[key] = "Previously converted work cannot be marked unbilled."
    for key, in db.execute("SELECT ref FROM restored_work"):
        if key in changes and changes[key] != before[key]:
            problems[key] = "Work already restored to Invoices. Check the local copy before changing its source."
    if compare:
        for key, content in db.execute("SELECT ref, content FROM source_latest"):
            if before[key].get("sha256") != (hashlib.sha256(content).hexdigest() if content else None):
                problems[key] = "Stored file differs from its original checksum."
    report = list(invalid)
    for key in sorted(set(changes) | set(problems) | (set(before) if compare else set())):
        old, row = before.get(key), changes.get(key)
        fields_changed = []
        if row is None:
            state = "unexpected" if compare else "affected"
        elif old is None:
            state = "missing" if compare else "new"
        else:
            fields_changed = sorted(k for k in old.keys() | row.keys()
                                    if k not in old or k not in row or chart.fingerprint(old[k]) != chart.fingerprint(row[k]))
            state = "changed" if fields_changed else "unchanged"
        item = dict(id=key, state=state, fields=fields_changed)
        if key in problems:
            issue = problems[key]
            item["problem"] = issue
            item["state"] = ("unlinked" if issue.startswith("Unlinked") else
                             "duplicate" if issue.startswith("Duplicate") else "unsupported")
        if fields_changed:
            item["differences"] = [{"field": k, "stored": old.get(k), "incoming": row.get(k)}
                                   for k in fields_changed if k != "file"]
        report.append(item)
    counts = Counter(item["state"] for item in report)
    latest = db.execute("SELECT max(version) FROM source_revisions").fetchone()[0]
    token = chart.fingerprint([latest, source, changes, chart.records(db)])
    clear = not (invalid or problems)
    if save:
        require(clear and fields.get("token") == token, "Review the current preview and resolve problems first.")
        require(not counts["changed"] or fields.get("accept_changes") is True, "Review and accept the changed fields.")
        for item in report:
            if item["state"] in ("new", "changed"):
                key = item["id"]
                db.execute("INSERT INTO source_revisions(source,ref,payload,content) VALUES (?,?,?,?)",
                           (source, key, json.dumps(changes[key], sort_keys=True), files[key]))
    differences = []
    if compare and clear:
        period = period or {}
        start, end = period.get("start", "1000-01-01"), period.get("end", date.today().isoformat())
        validate_date(start)
        validate_date(end)
        require(start <= end, "Check the comparison dates.")
        stored = controls(reports(before, start, end))
        expected = controls(reports(changes, start, end))
        for key in sorted(stored.keys() | expected.keys()):
            if stored.get(key) != expected.get(key):
                differences.append(dict(field=key, stored=stored.get(key), expected=expected.get(key)))
    return dict(items=report, counts=dict(counts), differences=differences,
                warnings=warnings, token=token, ready=clear and not compare,
                agrees=compare and clear and not warnings and all(r["state"] == "unchanged" for r in report))


def restore_time(db, fields):
    """Only explicitly selected, verified unbilled work may cross into the invoice editor."""
    ref = required_text(fields, "ref", 180)
    require(kind(ref) == "time", "Select an unbilled time record.")
    source = db.execute("SELECT version,payload FROM source_latest WHERE ref=?", (ref,)).fetchone()
    require(source and fields.get("version") == source[0], "Refresh and review this time entry.")
    row = json.loads(source[1])
    warnings = []
    references(row, warnings.append)
    require(row["status"] == "unbilled" and not warnings,
            "Verify the source details and unbilled status before restoring time.")
    require(not db.execute("SELECT 1 FROM restored_work WHERE ref=?", (ref,)).fetchone(),
            "Time already restored.")
    party = json.loads(db.execute("SELECT payload FROM source_latest WHERE ref=?", (row["customer"],)).fetchone()[0])
    # Keep same-name customers distinct. Reuse the label even after a source rename.
    label = db.execute("""SELECT t.customer FROM restored_work w JOIN source_revisions r ON r.version=w.version
                       JOIN time_entries t ON t.id=w.local_id
                       WHERE json_extract(r.payload,'$.customer')=? ORDER BY w.version LIMIT 1""",
                       (row["customer"],)).fetchone()
    dollars, cents = divmod(row["rate"], 100)
    key = billing.save_time(db, dict(customer=label[0] if label else f'{party["name"]} [{row["customer"]}]',
                                    description=row["description"], worked_on=row["date"],
                                    service_customer_label=row.get("service_customer_label") or "",
                                    service=row.get("service") or "",
                                    minutes=row["minutes"], rate=f"{dollars}.{cents:02d}"))
    db.execute("INSERT INTO restored_work VALUES (?,?,?)", (ref, source[0], key))


def download(db, version):
    row = db.execute("SELECT payload,content FROM source_revisions WHERE version=?", (version,)).fetchone()
    if not row or not row[1]:
        raise ValueError("Original file unavailable.")
    details = json.loads(row[0])
    require(details.get("sha256") == hashlib.sha256(row[1]).hexdigest(), "File verification failed.")
    return row[1], f"document-{version}." + details["format"]


def controls(report):
    values = dict(report["totals"])
    values.update(report["balances"])
    for row in report["accounts"]:
        for field in ("opening", "debit", "credit", "carry", "ending"):
            values[row["id"] + " · " + field] = row[field]
    for row in report["aging"]:
        label = row["id"] + " · " + row["customer"] + " · " + row["group"]
        values[label] = row["cents"]
        values[label + " · aging date"] = row["due"]
        values[label + " · transaction date"] = row["date"]
        values[label + " · reference"] = row["reference"]
        values[label + " · original cents"] = row["original_cents"]
        values[label + " · customer name"] = row["customer_name"]
    for item in report["allocations"]:
        prefix = item["payment"] + " · " + item["invoice"] + " · "
        for name in ("received", "applied", "unapplied", "cents"):
            values[prefix + name] = item[name]
    for change in report["adjustments"]:
        prefix = change["invoice"] + " · adjustment " + change["id"] + " · "
        for name in ("date", "income", "unapplied", "cents", "reversed_by", "reversed_on"):
            values[prefix + name] = change.get(name)
    for item in report["boundaries"]:
        values["Year start · " + item["date"] + " · " + item["account"]] = item["cents"]
    return values


def aging_row(record, cutoff, day, cents):
    """Invoices age from their due date. Outstanding credits age from receipt."""
    group = "Missing due date"
    if day:
        days = (date.fromisoformat(cutoff) - date.fromisoformat(day)).days
        group = next((label for limit, label in (
            (0, "Current"), (30, "1–30"), (60, "31–60"), (90, "61–90")) if days <= limit), "Over 90")
    reference = record.get("reference")
    return dict(id=record["id"], customer=record["customer"], due=day, group=group, cents=cents,
                date=record["date"], reference=str(reference) if type(reference) in (str, int) else None,
                original_cents=-record["cents"] if kind(record["id"]) == "payment" else record["cents"])


def reports(records, start, end, projection=None):
    accounts = {}
    customer = Counter()
    sections = Counter(dict.fromkeys((*history_cash.RESULTS, "assets", "liabilities", "equity", "debits", "credits"), 0))
    paid = Counter()
    aging, allocations, boundaries, adjustments = [], [], [], []
    credits = []
    events, review = projection or history_cash.project(records)
    review = dict(review)
    for key, r in records.items():
        if kind(key) == "account":
            accounts[key] = dict(id=key, name=r["name"], section=r["section"], opening=0, debit=0,
                                 credit=0, carry=0, ending=0, entries=[], activity=[])
        elif kind(key) == "entry" and marked_deleted(r):
            review[key] = (review.get(key, "") + " " + DELETED_POSTING).strip()
        elif kind(key) == "payment" and r["date"] <= end:
            # Credits are as-of balances, even for receipts before the period start.
            outstanding = r.get("unallocated", {}).get("cents", 0)
            unknown = False
            for part in r["allocations"]:
                invoice = records[part["invoice"]]
                applied = history_cash.application_date(r, part, invoice)
                if not applied:
                    unknown = True
                elif applied <= end:
                    paid[part["invoice"]] += part["cents"]
                else:
                    outstanding += part["cents"]
                if r["date"] >= start or (applied and start <= applied <= end):
                    allocations.append(dict(payment=key, invoice=part["invoice"], received=r["date"],
                                            applied=applied, unapplied=part.get("unapplied"), cents=part["cents"]))
            if "unallocated" in r and r["date"] >= start:
                allocations.append(dict(payment=key, invoice="", received=r["date"], applied=None,
                                        unapplied=r["unallocated"]["income"], cents=r["unallocated"]["cents"]))
            if unknown or (outstanding and key in review):
                reason = review.get(key, "Application date unknown.")
                review[key] = reason + " Verify the customer credit before including it in aging."
            elif outstanding:
                credits.append(aging_row(r, end, r["date"], -outstanding))
    for event in events:
        day = event["date"]
        if day > end:
            break
        boundary = kind(event["id"]) == "account"
        key = event["id"]
        postings = history_cash.carry(event, accounts) if boundary else event["postings"]
        if boundary:
            original = event["original"]
            boundaries.append(dict(date=day, account=key, entry=original["id"] if original else None,
                                   cents=sum(p["cents"] for p in postings if p["account"] == key)))
            if original:
                key = original["id"]
        for part in postings:
            account = accounts[part["account"]]
            cents = part["cents"]
            account["ending"] += cents
            if day < start or (boundary and day == start):
                account["opening"] += cents
                continue
            # One collection can affect the same account on different report dates.
            account["entries"].append(key)
            account["activity"].append(dict(date=day, entry=key if kind(key) == "entry" else None,
                                            cents=cents, balance=account["ending"], carry=boundary))
            if boundary:
                account["carry"] += cents
            else:
                account["debit" if cents > 0 else "credit"] += abs(cents)
                section = account["section"]
                if section in history_cash.RESULTS:
                    sections[section] += cents if section.endswith("expense") else -cents
    for key, r in records.items():
        if r.get("date", "") > end:
            continue
        if kind(key) == "invoice":
            for item in r.get("cash_adjustments", []):
                payment = records.get(item.get("reversed_by"))
                reversal = payment["date"] if payment and payment["date"] <= end else None
                if r["date"] >= start or (reversal and reversal >= start):
                    adjustments.append(dict(invoice=key, id=item["id"], date=r["date"], income=item["income"],
                                            unapplied=item["unapplied"], cents=item["cents"], reversed_on=reversal,
                                            reversed_by=payment["id"] if reversal else None))
        if kind(key) == "invoice" and r["status"] != "void" and r["cents"] != paid[key]:
            aging.append(aging_row(r, end, r.get("due"), r["cents"] - paid[key]))
    aging.extend(credits)
    # A new revision can change retrieval order without changing the balance.
    aging.sort(key=lambda r: (kind(r["id"]) == "payment", r["date"], r["reference"] or "", r["id"]))
    for row in aging:
        row["customer_name"] = records[row["customer"]]["name"]
        customer[row["customer"]] += row["cents"]
    for a in accounts.values():
        sections["debits" if a["ending"] >= 0 else "credits"] += abs(a["ending"])
        section = a["section"]
        group = "assets" if section in ("bank", "asset") else "liabilities" if section in ("card", "liability") else "equity"
        sections[group] += a["ending"] if group == "assets" else -a["ending"]
    sections["operating"] = sections["income"] - sections["expense"]
    sections["profit"] = sections["operating"] + sections["other_income"] - sections["other_expense"]
    return dict(accounts=list(accounts.values()), totals=dict(sections), aging=aging, balances=dict(customer),
                review={key: message for key, message in review.items() if records[key]["date"] <= end},
                allocations=allocations, boundaries=boundaries, adjustments=adjustments)


def timesheet_report(records, report):
    """Use one source sequence across every page, regardless of the record search."""
    rows = [r for key, r in records.items() if kind(key) == "timesheet" and r["report"] == report]
    require(rows, "Unknown timesheet report.")
    items = []
    expected = 1
    running = 0
    for record in sorted(rows, key=lambda r: r["row"]):
        position = record["row"]
        gap = None
        if position != expected:
            gap = str(expected) if position == expected + 1 else f"{expected}–{position - 1}"
        minutes = record.get("minutes")
        if gap or minutes is None:
            running = None
        elif running is not None:
            running += minutes
        party = records.get(record.get("customer"), {})
        label = record.get("customer_label")
        # Source positions may exceed JavaScript's integer precision.
        items.append(dict(id=record["id"], row=str(position), date=record["date"],
                          customer=party.get("name") or (label if isinstance(label, str) else ""),
                          description=record.get("description") or "", minutes=minutes, running=running, gap=gap))
        expected = position + 1
    return dict(report=report, items=items, total_minutes=running)


def spending_comparison(db, records, report, start, end):
    """Explain the signed gap using only entries in this cash report."""
    expense_sections = {"expense", "other_expense"}
    # One original can appear under several categories, even twice under one.
    refs = {ref for account in report["accounts"] if account["section"] in expense_sections
            for ref in account["entries"] if kind(ref) == "entry"}
    entries = []
    for ref in sorted(refs, key=lambda key: (records[key]["date"], key)):
        original = records[ref]
        if "closes_on" in original:
            continue
        costs, equity = [], []
        for line in original["postings"]:
            section = records[line["account"]]["section"]
            if section in expense_sections:
                costs.append(line)
            elif section == "equity":
                equity.append(line)
        # A bank leg or mixed allocation leaves the funding ambiguous.
        if not costs or not equity or len(costs) + len(equity) != len(original["postings"]):
            continue
        sign = 1 if costs[0]["cents"] > 0 else -1
        if any(p["cents"] * sign <= 0 for p in costs) or any(p["cents"] * sign >= 0 for p in equity):
            continue
        entries.append(dict(id=ref, date=original["date"], description=original["description"],
                            costs=costs, equity=equity, cents=sum(p["cents"] for p in costs)))

    historical = report["totals"]["expense"] + report["totals"]["other_expense"]
    working = statements.spending_total(db, start, end)
    difference = historical - working
    funded = sum(item["cents"] for item in entries)
    return dict(start=start, end=end, historical=historical, working=working, difference=difference,
                funded=funded, remaining=difference - funded, entries=entries)


def unique_account_labels(records):
    """A journal label must identify just one account in the current chart."""
    labels = {}
    for key, record in records.items():
        if not key.startswith("account:"):
            continue
        details = record.get("account_list")
        name = details.get("full_name", record["name"]) if isinstance(details, dict) else record["name"]
        if isinstance(name, str) and name.strip():
            labels[key] = name
    counts = Counter(labels.values())
    return {key: name for key, name in labels.items() if counts[name] == 1}


def matches_posting(line, day, cents):
    # A zero transfer can carry an explicit zero on either side of each line.
    debit = cents > 0 or (cents == 0 and line.get("Debit") == "0.00")
    amount, blank = ("Debit", "Credit") if debit else ("Credit", "Debit")
    dollars, fraction = divmod(abs(cents), 100)
    formatted = f"{dollars:,}.{fraction:02d}"
    return (line.get("Transaction date") == day and line.get(blank) == ""
            and line.get(amount) in (formatted, formatted.replace(",", "")))


def clearing_status(entry, account, label):
    """Read only the selected account's original lines, without clearing any transactions."""
    lines = entry.get("source_lines")
    if not isinstance(lines, list) or len(lines) != len(entry["postings"]):
        return "other"
    day = date.fromisoformat(entry["date"]).strftime("%m/%d/%Y")
    states = set()
    for posting, line in zip(entry["postings"], lines):
        selected = posting["account"] == account
        if not isinstance(line, dict) or (line.get("Account Name") == label) != selected:
            return "other"
        if not selected:
            continue
        status = line.get("Cleared")
        if (not matches_posting(line, day, posting["cents"])
                or status not in ("Cleared", "Reconciled", "Uncleared")):
            return "other"
        states.add(status.lower())
    return "mixed" if len(states) > 1 else next(iter(states), "other")


def transaction_fields(records, record):
    entry = records.get(record["entry"], {}) if isinstance(record.get("entry"), str) else {}
    source = entry.get("transaction_list")
    return source if isinstance(source, dict) else {}


def received_document(records, key):
    record = records[key]
    source = transaction_fields(records, record)
    invoice = key.startswith("invoice:")
    number = record["reference"] if invoice else source.get("Num")
    memo = source.get("Memo")
    return dict(id=key, date=record["date"], kind="Invoice" if invoice else "Payment",
                number=number if isinstance(number, str) else None,
                memo=memo if isinstance(memo, str) else None, cents=record["cents"])


def invoice_review(invoice, balance, source, unknown_application):
    status = invoice["status"]
    if status in ("void", "disputed"):
        return "Check the " + status + " invoice."
    if unknown_application:
        return "Check when the receipt was applied."
    if ((status in ("paid", "deposited")) != (balance == 0)
            or (status == "partial" and balance == invoice["cents"])):
        return "Invoice status and available payments disagree."
    if "Open balance" in source:
        dollars, fraction = divmod(balance, 100)
        amount = f"{dollars:,}.{fraction:02d}"
        if source["Open balance"] not in (amount, amount.replace(",", "")):
            return "Check the original open balance against the linked payments."
    return None


def invoice_lists(records, start, end):
    """The dates select invoices. These two lists use all saved allocations, unlike aging."""
    paid, unknown = Counter(), set()
    for key, payment in records.items():
        if key.startswith("payment:"):
            for part in payment["allocations"]:
                ref = part["invoice"]
                paid[ref] += part["cents"]
                if not history_cash.application_date(payment, part, records[ref]):
                    unknown.add(ref)

    items, review, groups = [], [], defaultdict(list)
    invoices = (r for k, r in records.items() if k.startswith("invoice:") and r["date"] <= end)
    for invoice in sorted(invoices, key=lambda r: (r["date"], r["reference"], r["id"])):
        key, customer = invoice["id"], invoice["customer"]
        balance = invoice["cents"] - paid[key]
        source = transaction_fields(records, invoice)
        reason = invoice_review(invoice, balance, source, key in unknown)
        if reason:
            review.append(dict(id=key, date=invoice["date"], reason=reason))
            continue
        terms = invoice.get("terms")
        item = received_document(records, key)
        status = {field: source[field] for field in ("Sent", "Sales printed", "A/R paid")
                  if isinstance(source.get(field), str)}
        item.update(customer=customer, due=invoice.get("due"), balance=balance, source_status=status,
                    terms=terms if isinstance(terms, str) else None)
        if item["date"] >= start:
            items.append(item)
        if balance:
            groups[customer].append(item)

    opened = []
    for customer in sorted(groups, key=lambda k: (records[k]["name"].casefold(), k)):
        original = running = 0
        lines = []
        for item in groups[customer]:
            original += item["cents"]
            running += item["balance"]
            lines.append(dict(item, running=running))
        opened.append(dict(customer=customer, items=lines, original=original, balance=running))
    return dict(items=items, amount=sum(row["cents"] for row in items), balance=sum(row["balance"] for row in items),
                open_groups=opened, open_original=sum(group["original"] for group in opened),
                open_balance=sum(group["balance"] for group in opened), review=review)


def received_payments(records, start, end):
    """Select by receipt date alone. Each linked invoice appears in full once."""
    documents = defaultdict(dict)
    children = defaultdict(set)
    parents, positions, _ = received_layout(records)
    for key, payment in records.items():
        if not key.startswith("payment:") or not start <= payment["date"] <= end:
            continue
        customer = payment["customer"]
        group = documents[customer]
        group[key] = payment["date"]
        for part in payment["allocations"]:
            ref = part["invoice"]
            group[ref] = min(group.get(ref, payment["date"]), payment["date"])
        if customer in parents:
            children[parents[customer]].add(customer)

    def by_name(key):
        return records[key]["name"].casefold(), key

    def section(customer, prefix=""):
        docs = documents[customer]

        def position(key):
            if key in positions:
                return (0, positions[key], key)
            return (1, docs[key], key)

        name = records[customer]["name"]
        return dict(customer=customer, name=name.removeprefix(prefix) or name,
                    items=[received_document(records, k) for k in sorted(docs, key=position)])

    groups = []
    for parent in sorted((documents.keys() - parents.keys()) | children.keys(), key=by_name):
        group = section(parent)
        group["children"] = [section(child, group["name"] + ":") for child in sorted(children[parent], key=by_name)]
        groups.append(group)
    return groups


def deposit_lines(entry, records, labels):
    """Only project the two supported bank-first layouts from original journal lines."""
    postings, source = entry["postings"], entry.get("source_lines")
    if marked_deleted(entry) or len(postings) != 2 or not isinstance(source, list) or len(source) != 2:
        return None
    bank, offset = postings
    deposit = entry["kind"] == "Deposit"
    sections = ("income", "other_income", "equity") if deposit else ("asset",)
    if (bank["cents"] <= 0 or offset["cents"] != -bank["cents"]
            or records[bank["account"]]["section"] != "bank"
            or records[offset["account"]]["section"] not in sections):
        return None
    day = date.fromisoformat(entry["date"]).strftime("%m/%d/%Y")
    lines = []
    for posting, line in zip(postings, source):
        account = posting["account"]
        if (not isinstance(line, dict) or account not in labels or line.get("Account Name") != labels[account]
                or line.get("Transaction type") != entry["kind"] or not matches_posting(line, day, posting["cents"])
                or line.get("Cleared") not in ("", "Cleared", "Reconciled", "Uncleared")
                or not all(isinstance(line.get(field), str) for field in ("Num", "Name", "Description"))):
            return None
        # The detail report displays deposit credits as positive and payment credits as negative.
        lines.append(dict(account=labels[account], number=line["Num"], name=line["Name"],
                          description=line["Description"], cleared=line["Cleared"],
                          display_cents=abs(posting["cents"]) if deposit else posting["cents"]))
    return lines


def deposit_detail(records, labels, start, end):
    groups, review = defaultdict(list), []
    entries = (r for key, r in records.items() if key.startswith("entry:") and start <= r["date"] <= end
               and r["kind"].strip().casefold() in ("deposit", "payment"))
    for entry in sorted(entries, key=lambda r: (r["date"], r["id"])):
        lines = deposit_lines(entry, records, labels) if entry["kind"] in ("Deposit", "Payment") else None
        if lines is None:
            review.append(entry["id"])
            continue
        account = entry["postings"][0]["account"]
        groups[account].append(dict(id=entry["id"], date=entry["date"], kind=entry["kind"], lines=lines))
    return dict(groups=[dict(account=k, name=labels[k], items=groups[k]) for k in sorted(groups, key=labels.get)],
                review=review)


def reconciliation_section(db, account):
    """Only use account-specific labels when the saved classifications agree."""
    if not isinstance(account, str) or not account.startswith("account:"):
        return None
    sections = {json.loads(payload)["section"] for payload, in db.execute(
        "SELECT payload FROM source_revisions WHERE ref=?", (account,))}
    return sections.pop() if len(sections) == 1 else None


def include_source_order(summary, record):
    # Older imports could preserve arbitrary extra fields.
    position = record.get("source_order")
    if type(position) is int and position > 0:
        summary["source_order"] = position


def history_order(item):
    """Keep dates and record types together. Only compare times on a common basis."""
    key = item["id"]
    prefix = (item["date"] or "", kind(key))
    position = item.get("source_order")
    if kind(key) == "reconciliation":
        return (*prefix, item["reconciled_on"], position is not None, -(position or 0), key)
    if kind(key) != "activity" or not item.get("time"):
        return (*prefix, 0, key)
    stamp = datetime.fromisoformat(item["time"].replace("Z", "+00:00"))
    return (*prefix, 2 if stamp.tzinfo else 1, stamp, position is not None, -(position or 0), key)


def activity_summary(record):
    event = dict(id=record["id"], date=record["date"], action=record.get("action", "Activity unavailable"))
    if "sent_invoice" in record:
        event["sent_invoice"] = record["sent_invoice"]
    if record.get("time"):
        event["time"] = record["time"]
        include_source_order(event, record)
    return event


def listing(db, query):
    bills = query.get("view") == "bills"
    start = query.get("start", "1000-01-01")
    end = query.get("end", "9999-12-31" if bills else date.today().isoformat())
    validate_date(start)
    validate_date(end)
    require(end >= start, "Select dates in order.")
    records = current(db)
    problems = {}
    refs, warnings = validate(records, db, problems)
    require(not problems, "Stored history needs review. Compare against an independent source copy.")
    if "timesheet" in query:
        return timesheet_report(records, query["timesheet"])
    related = defaultdict(set)
    for key, targets in refs.items():
        for ref in targets:
            related[key].add(ref)
            related[ref].add(key)
    selected = query.get("ref")
    if selected:
        require(selected in records, "Unknown history item.")
        versions = [dict(version=v, record=json.loads(payload), recorded=recorded) for v, payload, recorded in
                    db.execute("""SELECT version,payload,recorded FROM source_revisions
                                  WHERE ref=? ORDER BY version DESC""", (selected,))]
        if kind(selected) == "reviewed_receipts":
            for version in versions:
                version["position_changes"] = reviewed_position_changes(version["record"]["visits"])
                version["preview_repeats"] = reviewed_preview_repeats(version["record"]["visits"])
        if kind(selected) == "reconciliation":
            for version in versions:
                if "detail" in version["record"]:
                    try:
                        check_reconciliation_detail(version["record"])
                    except ValueError:
                        version["checked_detail"] = False
                    else:
                        version["checked_detail"] = True
                        version["account_section"] = reconciliation_section(db, version["record"].get("account"))
        work = db.execute("SELECT local_id FROM restored_work WHERE ref=?", (selected,)).fetchone()
        receipt = db.execute("SELECT id FROM receipts WHERE source_ref=?", (selected,)).fetchone()
        events = (activity_summary(records[k]) for k in related[selected] if kind(k) == "activity")
        linked = {e["id"]: e for e in sorted(events, key=history_order, reverse=True)}
        links = sorted(related[selected].difference(linked)) + list(linked)
        return dict(receipt=receipt[0] if receipt else None, versions=versions, related=links,
                    linked_activity=linked, warnings=warnings.get(selected, []),
                    restored=work[0] if work else None)
    found, counts = [], Counter()
    account = query.get("account")
    labels = unique_account_labels(records)
    label = labels.get(account) if account in labels and records[account]["section"] in ("bank", "card") else None
    default_status = {"timesheet": "observed", "attachment_list": "observed", "cash_detail": "observed",
                      "statement_list": "observed",
                      "reviewed_receipts": "observed", "reconciliation": "summary", "deleted_entry": "deleted"}
    needle = query.get("q", "").casefold()
    names = {k: v["name"] for k, v in records.items() if kind(k) in ("account", "customer", "vendor", "rule")}
    aliases = defaultdict(list)
    if needle:
        for k, payload in db.execute("SELECT ref,payload FROM source_revisions"):
            if k in names:
                aliases[k].append(json.loads(payload)["name"])
    for key, row in records.items():
        if bills and kind(key) != "bill":
            continue
        if query.get("type") and query["type"] != kind(key):
            continue
        if "date" in row and not start <= row["date"] <= end:
            continue
        if account and account not in refs[key] + [key]:
            continue
        if needle and needle not in json.dumps(row, ensure_ascii=False).casefold() and not any(
                needle in alias.casefold() for r in refs[key] + [key] for alias in aliases.get(r, [])):
            continue
        state = row.get("status", default_status.get(kind(key), "other"))
        requested = query.get("status")
        if label and kind(key) == "entry" and "status" not in row:
            state = clearing_status(row, account, label)
            if requested:
                requested = requested.casefold()
        counts[str(state)] += 1
        if requested and requested != state:
            continue
        if kind(key) == "cash_detail":
            title = f"Cash income detail · {names[row['account']]} · {row['row_count']} rows"
            found.append(dict(id=key, date=row["date"], label=title, status=state))
            continue
        if kind(key) == "reviewed_receipts":
            count = sum(len(v["rows"]) for v in row["visits"])
            found.append(dict(id=key, date=row["date"], label=f"Reviewed receipts · Appearances · {count}", status=state))
            continue
        if kind(key) == "statement_list":
            found.append(dict(id=key, date=row["date"], label="Statement list · " + names[row["account"]], status=state))
            continue
        if kind(key) == "attachment_list":
            size = len(row["rows"])
            label_text = "1 row" if size == 1 else f"{size} rows"
            found.append(dict(id=key, date=row["date"], label="Attachment list · " + label_text, status=state))
            continue
        if kind(key) == "deleted_entry":
            found.append(dict(id=key, date=row["date"], label=row["kind"] + " · Deleted " + row["deleted_on"],
                              status=state, cents=row.get("cents")))
            continue
        if kind(key) == "reconciliation":
            found.append(dict(id=key, date=row["date"], label=names[row["account"]], status=state,
                              has_detail="detail" in row, reconciled_on=row["reconciled_on"], closing=row["closing"], changes=row.get("changes"),
                              auto_adjustment=row.get("auto_adjustment"), attachments_listed=row.get("attachments_listed")))
            include_source_order(found[-1], row)
            continue
        found.append(dict(id=key, date=row.get("date"), label=row.get("reference") or names.get(key)
                          or row.get("description") or row.get("filename") or row.get("action") or key,
                          status=state, party=names.get(str(row.get("customer") or row.get("party"))) or row.get("vendor"),
                          due=row.get("due"), category=row.get("category"), source=row.get("source"),
                          cents=row.get("cents") if type(row.get("cents")) is int else None))
        if kind(key) == "activity":
            found[-1].update(activity_summary(row))
    found.sort(key=history_order, reverse=True)
    offset = max(0, int(query.get("offset", 0)))
    sheets = sorted({r["report"] for key, r in records.items() if kind(key) == "timesheet"})
    report = reports(records, start, end) if records and not bills else None
    if report:
        accounts = {a["id"]: a for a in report["accounts"]}
        for key, source in records.items():
            if kind(key) == "cash_detail" and source["start"] <= end and source["date"] >= start:
                account = accounts[source["account"]]
                account.setdefault("cash_details", []).append(
                    {field: source[field] for field in ("id", "start", "date", "row_count")})
    comparison = spending_comparison(db, records, report, start, end) if report else None
    return dict(source=identity(db), types=TYPES, names=names, counts=dict(counts), total=len(found), warnings=warnings,
                timesheets=sheets, deposit_detail=deposit_detail(records, labels, start, end) if report else None,
                received_payments=received_payments(records, start, end) if report else None,
                invoice_lists=invoice_lists(records, start, end) if report else None,
                bill_count=sum(kind(k) == "bill" for k in records),
                items=found[offset:offset + 100], report=report, spending_comparison=comparison)
