"""Derive cash activity from source links, without revising the imported journal."""

from collections import Counter, defaultdict
from datetime import date, timedelta

from source_checks import kind

INCOME = ("income", "other_income")
RESULTS = INCOME + ("expense", "other_expense")


class LinkError(ValueError):
    def __init__(self, ref, message):
        super().__init__(message)
        self.ref = ref


def check(ref, condition, message):
    if not condition:
        raise LinkError(ref, message)


def add(lines, account, cents):
    lines.append(dict(account=account, cents=cents))


def application_date(payment, part, invoice):
    if "applied_on" in part:
        return part["applied_on"]
    if payment["date"] >= invoice["date"] and "unapplied" not in part:
        return payment["date"]
    return None


def sale(records, invoice):
    key = invoice["id"]
    entry = records[invoice["entry"]]
    check(key, entry["kind"].strip().casefold() == "invoice" and invoice["status"] != "void"
          and entry["date"] == invoice["date"]
          and entry.get("party") == invoice["customer"], "Check invoice posting kind, date, status and customer.")
    receivable = None
    income = Counter()
    for p in entry["postings"]:
        account, cents = p["account"], p["cents"]
        section = records[account]["section"]
        if section == "asset" and cents == invoice["cents"] and receivable is None:
            receivable = account
        else:
            check(key, section in INCOME and cents < 0, "Check receivable and invoice income postings.")
            income[account] -= cents
    check(key, receivable and sum(income.values()) == invoice["cents"], "Check invoice posting total.")
    identified = Counter()
    for line in invoice["lines"]:
        if "income" in line:
            identified[line["income"]] += line["cents"]
    check(key, identified <= income, "Invoice line income differs from the original posting.")
    return receivable, income


def invoice_adjustment(records, invoice, income, advances):
    """Only accept the separate, balanced classification shown on the original invoice date."""
    key = invoice["id"]
    check(key, key not in advances, "Check for an existing reclassification of an advance.")
    adjusted, postings = Counter(), []
    for item in invoice["cash_adjustments"]:
        source, target, cents = item["unapplied"], item["income"], item["cents"]
        check(key, records[source]["section"] in INCOME and source not in income,
              "Check the separate unapplied income account.")
        adjusted[target] += cents
        check(key, adjusted <= income, "Adjustment exceeds the original invoice income.")
        if "reversed_by" in item:
            payment = records[item["reversed_by"]]
            check(key, payment.get("entry") and any(p["invoice"] == key for p in payment["allocations"]),
                  "Link the original receipt reversing this invoice adjustment.")
        add(postings, source, cents)
        add(postings, target, -cents)
    return dict(id=invoice["entry"], date=invoice["date"], postings=postings)


def categories(part, invoice, income, used):
    key = invoice["id"]
    if "categories" in part:
        split = Counter()
        for row in part["categories"]:
            split[row["income"]] += row["cents"]
    elif part["cents"] == invoice["cents"]:
        split = income
    elif len(income) == 1:
        split = Counter({next(iter(income)): part["cents"]})
    else:
        return None
    used[key].update(split)
    check(key, used[key] <= income, "Payment categories exceed the invoice income postings.")
    return split


def collection(records, payment, sales, used, review):
    """Return balanced report events only when the entire collection is supported."""
    key, day = payment["id"], payment["date"]
    parts = payment["allocations"]
    held = payment.get("unallocated")
    interim_accounts = {p["unapplied"] for p in parts if "unapplied" in p}
    if held:
        interim_accounts.add(held["income"])
    for ref in interim_accounts:
        check(key, records[ref]["section"] in INCOME, "Check the unapplied income account.")
    if not payment.get("entry"):
        review[key] = "Missing collection posting. Check cash income separately."
        return []
    ref = payment["entry"]
    entry = records[ref]
    check(key, entry["kind"].strip().casefold() != "invoice", "Link a collection, not the invoice posting.")
    credits = Counter()
    proceeds = []
    for p in entry["postings"]:
        account, cents = p["account"], p["cents"]
        if cents < 0:
            credits[account] -= cents
        else:
            check(key, records[account]["section"] in ("bank", "asset"), "Check the collection destination.")
            proceeds.append(p)
    check(key, sum(credits.values()) == payment["cents"], "Check income against payment.")
    direct = all(records[a]["section"] in INCOME for a in credits)
    reversals = {p["invoice"]: [a for a in records[p["invoice"]].get("cash_adjustments", [])
                                if a.get("reversed_by") == key] for p in parts}
    if direct and not held and not any(reversals.values()) and all(
            not {"categories", "unapplied"} & p.keys()
            and application_date(payment, p, records[p["invoice"]]) == day for p in parts):
        # The original already records cash income. Still check the invoice categories
        # when every sale has an accrual posting with independently identified income.
        if all(p["invoice"] in sales for p in parts):
            assigned = Counter()
            for part in parts:
                target = part["invoice"]
                split = categories(part, records[target], sales[target][1], used)
                if not split:
                    review[key] = "Check the original cash split against the invoice. Using recorded cash."
                    return [entry]
                assigned.update(split)
            if assigned != credits:
                review[key] = "Cash categories differ from the invoice. Using recorded cash."
        return [entry]
    check(key, direct or all(records[a]["section"] == "asset" for a in credits),
          "Check collection credits against receivables.")
    expected, recognized, later = Counter(), Counter(), []
    if held:
        recognized[held["income"]] += held["cents"]
    for part in parts:
        target = part["invoice"]
        invoice = records[target]
        if target not in sales:
            review[key] = "Missing original invoice posting. Collection held for review."
            return []
        receivable, income = sales[target]
        expected[receivable] += part["cents"]
        split = categories(part, invoice, income, used)
        applied = application_date(payment, part, invoice)
        interim = part.get("unapplied")
        if not split or not applied or (applied > day and not interim):
            review[key] = "Verify income categories, application date and any unapplied cash. Collection held."
            return []
        if interim:
            check(key, interim not in income, "Use a distinct unapplied income account.")
            recognized[interim] += part["cents"]
            lines = []
            add(lines, interim, part["cents"])
            for account, cents in split.items():
                add(lines, account, -cents)
            later.append(dict(id=ref, date=applied, postings=lines))
        else:
            # Reassign only the evidenced part of this receipt. Keep gross activity
            # intact without adding a synthetic debit and credit for the reversal.
            remaining = split.copy()
            for change in reversals[target]:
                account, cents = change["income"], change["cents"]
                check(key, remaining[account] >= cents, "Reversal exceeds the linked payment category.")
                remaining[account] -= cents
                recognized[change["unapplied"]] += cents
            recognized.update(+remaining)
    if held and not direct:
        check(key, len(credits) == 1, "Check the unallocated receivable.")
        expected[next(iter(credits))] += held["cents"]
    check(key, credits == (recognized if direct else expected), "Collection and source accounts disagree.")
    check(key, not set(credits).intersection(p["account"] for p in proceeds), "Check the receipt destination.")
    for account, cents in recognized.items():
        add(proceeds, account, -cents)
    return [dict(id=ref, date=day, postings=proceeds), *later]


def project(records):
    """Return source or derived events, provisional rows and year boundaries."""
    sales, linked, starts, closing, review = {}, set(), {}, {}, {}
    used = defaultdict(Counter)
    events = []
    for key, row in records.items():
        entity = kind(key)
        if entity == "account":
            for day in row.get("year_starts", []):
                check(key, day not in starts, "Duplicate retained earnings target.")
                starts[day] = key
        if entity in ("invoice", "payment") and row.get("entry"):
            ref = row["entry"]
            check(key, ref not in linked and "closes_on" not in records[ref], "Repeated source posting.")
            linked.add(ref)
            if entity == "invoice":
                sales[key] = sale(records, row)
    advances = {p["invoice"] for key, row in records.items() if kind(key) == "payment"
                for p in row["allocations"] if "unapplied" in p or row["date"] < records[p["invoice"]]["date"]}
    for key, (_, income) in sales.items():
        if "cash_adjustments" in records[key]:
            events.append(invoice_adjustment(records, records[key], income, advances))
    retained = set(starts.values())
    for key, row in records.items():
        entity = kind(key)
        if entity == "payment":
            events.extend(collection(records, row, sales, used, review))
        if entity != "entry" or key in linked:
            continue
        if "closes_on" in row:
            day = row["closes_on"]
            gap = date.fromisoformat(day) - date.fromisoformat(row["date"])
            check(key, day in starts and day not in closing and gap in (timedelta(0), timedelta(days=1)),
                  "Link one original close to the verified year boundary.")
            closing[day] = row
            continue
        label = row["kind"].strip().casefold()
        if starts and any(p["account"] in retained for p in row["postings"]) and any(
                records[p["account"]]["section"] in RESULTS for p in row["postings"]):
            review[key] = "Confirm any original closing entry with closes_on. Excluded to avoid a second close."
            continue
        if label in ("invoice", "payment") and any(
                records[p["account"]]["section"] == "asset" and (p["cents"] > 0) == (label == "invoice")
                for p in row["postings"]):
            review[key] = "Missing invoice or payment link. Excluded from cash activity."
            continue
        events.append(row)
    if starts:
        check(next(iter(starts.values())), len({day[5:] for day in starts}) == 1,
              "Use a consistent verified fiscal year start.")
    for key in sales:
        for change in records[key].get("cash_adjustments", []):
            check(key, change.get("reversed_by") not in review,
                  "Resolve the collection split before verifying a reversal.")
    for day, target in starts.items():
        events.append(dict(id=target, date=day, original=closing.get(day)))
    events.sort(key=lambda e: (e["date"], kind(e["id"]) != "account", e["id"]))
    return events, review


def check_details(records, events, warnings):
    """A report credits income positively. Compare by effective date and posting, never by net alone."""
    reports = [r for k, r in records.items() if kind(k) == "cash_detail"]
    if not reports:
        return
    payments = {p["entry"]: p for k, p in records.items() if kind(k) == "payment" and "entry" in p}
    movements = defaultdict(lambda: defaultdict(int))
    for event in events:
        for posting in event.get("postings", []):
            movements[posting["account"]][event["date"], event["id"]] -= posting["cents"]
    for report in reports:
        key, account = report["id"], report["account"]
        check(key, records[account]["section"] in INCOME, "Choose a cash income account.")
        actual = defaultdict(int)
        for i, row in enumerate(report["rows"], 1):
            doc = records[row["document"]]
            entry, day = row["entry"], row["date"]
            linked = doc.get("entry") == entry and doc["date"] == day
            if not linked and kind(doc["id"]) == "invoice" and entry in payments:
                payment = payments[entry]
                linked = any(p["invoice"] == doc["id"] and application_date(payment, p, doc) == day
                             for p in payment["allocations"])
            check(key, linked, f"Check the document, date and source entry on row {i}.")
            actual[day, entry] += row["cents"]
        expected = {pair: cents for pair, cents in movements[account].items()
                    if report["start"] <= pair[0] <= report["date"]}
        if actual != expected:
            warnings[key].append("The dated amounts by entry differ from cash activity. Check the source report.")


def carry(event, accounts):
    """Zero only residual profit and loss balances at an evidenced opening."""
    changes = {key: -row["ending"] for key, row in accounts.items()
               if row["section"] in RESULTS and row["ending"]}
    if sum(changes.values()):
        changes[event["id"]] = -sum(changes.values())
    original = event["original"]
    if original:
        actual = Counter()
        for p in original["postings"]:
            actual[p["account"]] += p["cents"]
        check(original["id"], bool(changes) and dict(actual) == changes,
              "The source closing entry differs from the previous cash balances.")
    return [dict(account=key, cents=cents) for key, cents in changes.items()]
