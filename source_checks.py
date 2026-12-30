"""Validation for the non-posting history library. Identities are never inferred from labels."""

import re
from collections import Counter, defaultdict
from datetime import datetime

from expenses import validate_date
from fields import TIME_DESCRIPTION_LIMIT, required_text, valid_label

TYPES = ("account", "customer", "vendor", "entry", "bank", "receipt", "bill", "attachment", "attachment_list",
         "reviewed_receipts", "rule", "time", "timesheet", "invoice", "payment", "deposit", "statement",
         "reconciliation", "activity", "deleted_entry", "cash_detail", "statement_list")
SECTIONS = ("bank", "card", "income", "expense", "other_income", "other_expense", "asset", "liability", "equity")
DOCUMENTS = ("receipt", "bill", "attachment")
DELETED_POSTING = "This saved entry is marked deleted but still has postings. Check the archived balances."


def marked_deleted(row):
    return row.get("status", "").strip().casefold() == "deleted"


def kind(key):
    if not isinstance(key, str) or not key.isprintable() or len(key) > 180:
        raise ValueError("Use a stable type:id reference.")
    entity, _, ref = key.partition(":")
    if entity not in TYPES or not ref or ref != ref.strip():
        raise ValueError("Unsupported record or missing source identifier.")
    return entity


def require(condition, message):
    if not condition:
        raise ValueError(message)


def amount(n, signed=False):
    require(type(n) is int and abs(n) <= 99_999_999_999 and (signed or n > 0), "Check integer cents.")
    return n


def lines(row, key):
    result = row.get(key)
    require(isinstance(result, list) and result and all(isinstance(x, dict) for x in result),
            "Supply " + key + " with their original references.")
    return result


def timesheet_key(row):
    """Row positions belong to one fixed report, never to a customer or date."""
    report = required_text(row, "report", 140)
    position = row.get("row")
    require(report == row["report"] and report.isprintable(), "Check the report reference.")
    require(type(position) is int and 1 <= position < 2**63, "Use a positive report row number.")
    return f"timesheet:@{report}:{position}"


def check_time(row, warning, *, observation=False):
    """A register can show a zero total without disclosing duration or rate."""
    description = row.get("description")
    if description is None or (isinstance(description, str) and not description.strip()):
        warning("Description unavailable.")
    else:
        require(isinstance(description, str) and "\x00" not in description, "Check time description.")
        if row.get("status") == "unbilled" and len(description) > TIME_DESCRIPTION_LIMIT:
            warning("Original description exceeds the invoice editor limit. Preserved in History only.")
    if row.get("status") == "unbilled":
        for field, label in (("service_customer_label", "Service customer"), ("service", "Service name")):
            if row.get(field) is not None and not valid_label(row[field]):
                warning(label + " cannot be copied to the time editor. Preserved in History only.")
    complete = True
    for field, label in (("minutes", "Minutes"), ("rate", "Hourly rate"), ("cents", "Amount")):
        value = row.get(field)
        if value is None:
            if not observation or field == "minutes":
                warning(label + " unavailable.")
        else:
            limit = 1440 if field == "minutes" else 99_999_999_999
            require(type(value) is int and 0 <= value <= limit, "Check " + field + ".")
            if value == 0:
                warning(label + " recorded as zero.")
        if not value:
            complete = False
    if complete and (row["minutes"] * row["rate"] + 30) // 60 != row["cents"]:
        warning("Duration and hourly rate differ from the line amount after rounding.")


def check_report_line(item):
    validate_date(item.get("date"))
    required_text(item, "type", 100)
    for field in ("reference", "payee"):
        label = item.get(field, "")
        require(isinstance(label, str) and "\x00" not in label, "Check the reconciliation line text.")


def check_changed_lines(report, warning):
    """Compare visible rows within this session without assigning transaction identities."""
    def key(row, signed, original):
        return (row["date"], row["type"], row.get("reference"), row.get("payee"), signed, abs(original))

    changes = defaultdict(list)
    for position, row in enumerate(report.get("change_lines", []), 1):
        if row["change"].strip().casefold() in ("deleted", "moved"):
            # Removing a cleared amount reverses its direction, even when it was moved intact.
            changes[key(row, -row["amount_change"], row["original"])].append(position)
    if not changes:
        return
    cleared = Counter(key(row, row["cents"], row["cents"]) for row in report["lines"]
                      if row["group"] in ("cleared_in", "cleared_out"))
    for fields, positions in changes.items():
        available = cleared[fields]
        if available == len(positions) == 1:
            continue
        numbers = ", ".join(map(str, positions))
        subject = "Change row " if len(positions) == 1 else "Change rows "
        if not available:
            warning(f"{subject}{numbers} · no cleared line matches the original details in this report.")
        elif available < len(positions):
            noun = "line" if available == 1 else "lines"
            warning(f"{subject}{numbers} · only {available} cleared {noun} with matching details in this report.")
        else:
            warning(f"{subject}{numbers} · multiple cleared lines match. Check the original transaction references.")


def check_reconciliation_detail(row):
    """Compare a report snapshot without assigning source rows to bank entries."""
    report = row["detail"]
    require(isinstance(report, dict), "Supply a reconciliation breakdown.")
    end = row["date"]
    groups = ("cleared_out", "cleared_in", "outstanding")
    for key in ("opening", "register"):
        amount(report.get(key), True)
    later_fields = {"as_of", "later_register", "later_cleared", "later_uncleared"}
    has_later = bool(later_fields.intersection(report))
    if has_later:
        require(later_fields.issubset(report), "Supply the later register date, balance and both activity totals.")
        try:
            validate_date(report["as_of"])
        except ValueError:
            raise ValueError("Check the later register date.") from None
        require(report["as_of"] >= end, "The register date precedes the statement ending date.")
        amount(report["later_register"], True)
        groups += ("later_cleared", "later_uncleared")
    items = report.get("lines")
    require(isinstance(items, list), "Supply the original reconciliation lines.")
    totals = Counter()
    counts = Counter()
    for item in items:
        require(isinstance(item, dict) and item.get("group") in groups, "Check the reconciliation line group.")
        group = item["group"]
        value = amount(item.get("cents"), True)
        check_report_line(item)
        require((end < item["date"] <= report["as_of"] if group.startswith("later_") else item["date"] <= end),
                "Check which side of the statement date the transaction belongs to.")
        require((group != "cleared_out" or value <= 0) and (group != "cleared_in" or value >= 0),
                "Check the direction of cleared payments and deposits.")
        totals[group] += value
        counts[group] += 1
    if "cleared_counts" in report:
        original = report["cleared_counts"]
        require(isinstance(original, dict) and original and set(original) <= {"cleared_out", "cleared_in"},
                "Supply the original count for at least one cleared section.")
        for group, expected in original.items():
            require(type(expected) is int and expected >= 0, "Use a nonnegative whole number for a cleared count.")
            require(counts[group] == expected,
                    f"Check {group.replace('_', ' ')} lines. The report lists {expected} and you supplied {counts[group]}.")
    for group in groups:
        # An absent section is different from rows that happen to net to zero.
        if group == "outstanding" and group not in report:
            require(group not in totals, "Supply the outstanding total when there are outstanding lines.")
            continue
        require(totals[group] == amount(report.get(group), True),
                "Check total for " + group.replace("_", " ") + " transactions.")
    require(report["opening"] + totals["cleared_out"] + totals["cleared_in"] == row["closing"],
            "Cleared activity does not explain the statement ending balance.")
    require(row["closing"] + totals["outstanding"] == report["register"],
            "Check the register balance at the statement date.")
    if has_later:
        require(report["register"] + totals["later_cleared"] + totals["later_uncleared"] == report["later_register"],
                "Check the register balance after later activity.")
    if "change_lines" in report:
        # Changes describe this historical session. Never add them to either balance.
        changes = report["change_lines"]
        require(isinstance(changes, list) and "changes" in row, "Supply change rows and their session total.")
        total = 0
        for item in changes:
            require(isinstance(item, dict), "Check the reconciliation change row.")
            check_report_line(item)
            required_text(item, "change", 100)
            amount(item.get("original"), True)
            amount(item.get("current"), True)
            total += amount(item.get("amount_change"), True)
        require(total == row["changes"], "The change rows do not add up to this reconciliation's changes.")


def check_cash_detail(report, link):
    """Validate the observed sequence independently of the grouped journal movements."""
    link(report.get("account"), "account")
    previous = report.get("start")
    validate_date(previous)
    rows = lines(report, "rows")
    require(type(report.get("row_count")) is int and len(rows) == report["row_count"],
            "Check the number of source report rows.")
    balance = 0
    for i, item in enumerate(rows, 1):
        validate_date(item.get("date"))
        require(previous <= item["date"] <= report["date"], f"Check the date and order of source row {i}.")
        previous = item["date"]
        link(item.get("document"), "invoice", "payment")
        link(item.get("entry"), "entry")
        if "split" in item:
            link(item["split"], "account")
        for field in ("name", "number", "description"):
            text = item.get(field, "")
            require(isinstance(text, str) and "\x00" not in text, f"Check {field} on source row {i}.")
        balance += amount(item.get("cents"), True)
        require(type(item.get("balance")) is int and item["balance"] == balance,
                f"Check the running balance on source row {i}.")
    require(type(report.get("total")) is int and report["total"] == balance, "Check the source report total.")


def check_document_reference(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,179}", value),
            "Supply a short document reference without a URL or file path.")


def check_observation(row, link):
    if "transaction" not in row:
        return
    observed = row["transaction"]
    require("link_label" in row and isinstance(observed, dict)
            and set(observed) - {"document_refs"} == {"entry", "date", "cents"},
            "Include the displayed link and the observed transaction reference, date and amount.")
    link(observed["entry"], "entry")
    validate_date(observed["date"])
    amount(observed["cents"])
    if "document_refs" in observed:
        require(isinstance(observed["document_refs"], list),
                "Use an ordered list of document references on a checked transaction.")
        for value in observed["document_refs"]:
            check_document_reference(value)
        return observed["document_refs"]


def reviewed_preview_repeats(visits):
    """Group exact references within one saved list, keeping each visit in observation order."""
    by_preview = defaultdict(list)
    for number, visit in enumerate(visits, 1):
        for position, row in enumerate(visit["rows"], visit["first"]):
            if "preview_ref" in row:
                by_preview[row["preview_ref"]].append((number, position))
    return [dict(preview_ref=ref, appearances=[dict(visit=n, position=p) for n, p in readings])
            for ref, readings in by_preview.items() if len({p for _, p in readings}) > 1]


def reviewed_position_changes(visits):
    """Compare observations within one capture. An unchecked destination says nothing about identity."""
    by_position = defaultdict(list)
    for number, visit in enumerate(visits, 1):
        for position, row in enumerate(visit["rows"], visit["first"]):
            by_position[position].append((number, row))
    changes = []
    for position, readings in sorted(by_position.items()):
        if len(readings) < 2:
            continue
        values = {(row["date"], row["cents"]) for _, row in readings}
        purchases = {row["transaction"]["entry"] for _, row in readings if "transaction" in row}
        actions = {row["action_label"] for _, row in readings if "action_label" in row}
        descriptions = {row["description"] for _, row in readings if "description" in row}
        previews = {row["preview_ref"] for _, row in readings if "preview_ref" in row}
        documents = {tuple(row["transaction"]["document_refs"]) for _, row in readings
                     if "document_refs" in row.get("transaction", {})}
        if any(len(observed) > 1 for observed in (values, purchases, actions, descriptions, previews, documents)):
            changes.append(dict(position=position, visits=[number for number, _ in readings]))
    return changes


def check_reviewed_receipts(record, link, warning):
    """Keep even contradictory page labels. A displayed position cannot identify a document."""
    require(set(record) == {"id", "date", "visits"} and isinstance(record["visits"], list)
            and record["visits"], "Supply the dated Reviewed list with its page visits in order.")
    totals, positions = set(), set()
    appearances = inconsistent = 0
    for number, visit in enumerate(record["visits"], 1):
        require(isinstance(visit, dict) and set(visit) == {"first", "last", "total", "rows"}
                and isinstance(visit["rows"], list), f"Visit {number}. Include the page range, total and visible rows.")
        first, last, total = visit["first"], visit["last"], visit["total"]
        rows = visit["rows"]
        require(all(type(n) is int and 0 <= n < 2**53 for n in (first, last, total))
                and (not rows or 1 <= first <= 2**53 - len(rows)),
                f"Visit {number}. Check the displayed row numbers.")
        totals.add(total)
        if rows:
            if first + len(rows) - 1 != last or last > total:
                inconsistent += 1
        elif total or last or first > 1:
            inconsistent += 1
        for index, row in enumerate(rows, 1):
            try:
                require(isinstance(row, dict) and not set(row) - {
                    "date", "cents", "description", "amount_text", "link_label", "action_label", "preview_ref", "transaction"
                }, "Supply only the visible receipt fields and optional transaction.")
                validate_date(row.get("date"))
                amount(row.get("cents"))
                for name in ("description", "amount_text", "link_label", "action_label"):
                    if name in row:
                        required_text(row, name, 500)
                if "preview_ref" in row:
                    check_document_reference(row["preview_ref"])
                documents = check_observation(row, link)
                if "preview_ref" in row and documents is not None and row["preview_ref"] not in documents:
                    warning(f"Visit {number}, row {index}. The preview reference differs from the observed documents.")
            except ValueError as exc:
                raise ValueError(f"Visit {number}, row {index}. {exc}") from exc
            positions.add(first + index - 1)
            appearances += 1

    warning("Reviewed list only. Receipt identities, original files and coverage remain unverified.")
    if len(totals) > 1:
        warning("Displayed totals differ across visits.")
    if inconsistent:
        warning(f"Visits with empty or inconsistent page ranges · {inconsistent}")
    repeats = reviewed_preview_repeats(record["visits"])
    if repeats:
        warning(f"Previews at multiple positions · {len(repeats)}")
    if appearances > len(positions):
        warning(f"Repeated positions · {appearances - len(positions)} additional appearances.")
        changes = reviewed_position_changes(record["visits"])
        if changes:
            warning(f"Positions with different dates, amounts, descriptions, actions, previews, purchases or purchase documents · {len(changes)}")
    largest = max(totals)
    missing = largest - sum(position <= largest for position in positions)
    if missing:
        warning(f"Positions unseen within the largest displayed total · {missing}")


def check_statement_list(record, link, warning):
    """Preserve the viewer's lists without inferring file or reconciliation identities."""
    groups = ("unreconciled", "reconciled")
    require(set(record) <= {"id", "account", "date", *groups} and any(k in record for k in groups),
            "Include at least one checked category and keep statement balances separate.")
    link(record.get("account"), "account")
    for group in groups:
        if group not in record:
            continue
        rows = record[group]
        require(isinstance(rows, list), f"Supply {group} statements in display order.")
        for position, item in enumerate(rows, 1):
            try:
                require(isinstance(item, dict), "Expected a statement listing.")
                validate_date(item.get("downloaded"))
                if set(item) == {"downloaded", "label"}:
                    label = required_text(item, "label", 255)
                    require(label.isprintable() and "/" not in label and "\\" not in label,
                            "Use a display label without an address or path.")
                else:
                    require(set(item) == {"downloaded", "start", "end"},
                            "Supply either the displayed label or the complete statement period.")
                    validate_date(item["start"])
                    validate_date(item["end"])
                    require(item["start"] <= item["end"], "Statement dates out of order.")
            except ValueError as exc:
                raise ValueError(f"{group.capitalize()} row {position}. {exc}") from exc
    warning("Statement list only. Original files, balances and reconciliation links remain unverified.")


def check_attachment_list(record, link, warning):
    """One ordered observation of the register. Displayed rows have no inferred file identity."""
    require(set(record) - {"row_count"} == {"id", "date", "rows"}, "Keep files and references separate from the list.")
    rows = record["rows"]
    require(isinstance(rows, list) and rows, "Supply the observed attachment rows in order.")
    expected = record.get("row_count")
    if expected is not None:
        require(type(expected) is int and 0 <= expected < 2**53,
                "Use a nonnegative whole number for the independent row count.")
        if expected != len(rows):
            warning(f"Independent count: {expected}. Listed rows: {len(rows)}. Check for missing or repeated rows.")
    by_entry = defaultdict(list)
    for position, row in enumerate(rows, 1):
        try:
            require(isinstance(row, dict), "Expected attachment details.")
            require(not set(row) - {"uploaded", "file_type", "size", "name", "link_label", "transaction",
                                    "thumbnail_shown", "thumbnail_ref", "preview_ref"},
                    "Use only the displayed attachment details.")
            try:
                validate_date(row.get("uploaded"))
            except ValueError as exc:
                raise ValueError("Check the upload date.") from exc
            required_text(row, "file_type", 100)
            required_text(row, "size", 100)
            for field in ("name", "link_label"):
                if field in row:
                    required_text(row, field, 255)
            if "thumbnail_shown" in row:
                require(type(row["thumbnail_shown"]) is bool, "Use true or false for thumbnail display.")
                require(row["thumbnail_shown"] or "thumbnail_ref" not in row,
                        "A thumbnail reference requires a displayed thumbnail.")
            documents = check_observation(row, link)
            if "transaction" in row:
                by_entry[row["transaction"]["entry"]].append((position, row))
            for source in ("thumbnail", "preview"):
                field = source + "_ref"
                if field in row:
                    check_document_reference(row[field])
                    if documents is not None and row[field] not in documents:
                        warning(f"Attachment row {position}. The {source} reference differs from the observed documents.")
        except ValueError as exc:
            raise ValueError(f"Attachment row {position}. {exc}") from exc

    # Only compare complete groups. An unchecked row could account for another document.
    for group in by_entry.values():
        first, row = group[0]
        transaction = row["transaction"]
        documents = transaction.get("document_refs", [])
        if len(group) < 2 or len(group) != len(documents):
            continue
        if any("preview_ref" not in item or item["transaction"] != transaction for _, item in group):
            continue
        previews = Counter(item["preview_ref"] for _, item in group)
        expected = Counter(documents)
        # A reference outside the list already has a more specific row warning.
        if previews.keys() <= expected.keys() and previews != expected:
            warning(f"Attachment row {first}. Preview counts by reference differ from the observed documents for this transaction.")


def references(row, warning, *, incoming=True):
    """Return typed source links. Validate shape before checking relationships."""
    entity = kind(row.get("id"))
    refs = set()
    if "status" in row:
        required_text(row, "status", 100)

    def link(key, *allowed):
        require(not allowed or kind(key) in allowed, "Unexpected reference type.")
        kind(key)
        refs.add(key)
        return key

    def status(*options):
        require(row.get("status") in options, "Expected status " + " / ".join(options))
        return row["status"]

    def many(field):
        keys = row.get(field, [])
        require(isinstance(keys, list), "Check " + field + " references.")
        for key in keys:
            link(key)
        require(len(set(keys)) == len(keys), "Repeated reference in " + field)
        return keys

    many("links")
    require(not any(kind(ref) == "attachment_list" for ref in refs),
            "Use the original document reference for an attachment link.")
    require(not any(kind(ref) == "statement_list" for ref in refs),
            "Use an identified statement or document for a link.")
    require(not any(kind(ref) == "reviewed_receipts" for ref in refs),
            "Use an identified receipt for a document link.")
    require(not any(kind(ref) == "timesheet" for ref in refs),
            "Record a verified charge on the timesheet row instead of a general link.")
    undated = entity in ("receipt", "bill") and row.get("status") == "pending" and "date" not in row
    if undated:
        warning("Bill date unknown." if entity == "bill" else "Purchase date unknown.")
    elif entity not in ("account", "vendor", "customer", "rule") or "date" in row:
        validate_date(row.get("date"))
    if entity in ("account", "vendor", "customer", "rule"):
        required_text(row, "name", 240)
    if entity == "account":
        require(row.get("section") in SECTIONS, "Unsupported account section.")
        require(type(row.get("active")) is bool, "Preserve active status.")
        if "year_starts" in row:
            starts = row["year_starts"]
            require(row["section"] == "equity" and isinstance(starts, list) and starts,
                    "Supply verified fiscal starts on the retained earnings account.")
            for day in starts:
                validate_date(day)
            require(len(starts) == len(set(starts)), "Duplicate year boundary.")
        if row.get("parent") is not None:
            link(row["parent"], "account")
        if "code" in row:
            required_text(row, "code", 80)
    elif entity == "deleted_entry":
        required_text(row, "kind", 80)
        validate_date(row.get("deleted_on"))
        require("postings" not in row and row.get("status", "deleted") == "deleted",
                "Keep a deleted transaction without postings or an active status.")
        if "cents" in row:
            amount(row["cents"], True)
    elif entity == "cash_detail":
        check_cash_detail(row, link)
    elif entity == "entry":
        if marked_deleted(row):
            require(not incoming, "Use a deleted_entry record without postings for a deleted transaction.")
            warning(DELETED_POSTING)
        required_text(row, "description", 500)
        required_text(row, "kind", 80)
        if row.get("party") is not None:
            link(row["party"], "customer", "vendor")
        if "closes_on" in row:
            validate_date(row["closes_on"])
        postings = lines(row, "postings")
        for p in postings:
            link(p.get("account"), "account")
            amount(p.get("cents"), True)
        accounts = {p["account"] for p in postings}
        values = [p["cents"] for p in postings]
        label = row["kind"].strip().casefold()
        if label == "transfer" and values == [0, 0] and len(accounts) == 2:
            warning("Zero transfer. Both original lines are present. No funds moved.")
        else:
            require(all(values), "Empty posting.")
            require(not sum(values), "Debits must equal credits.")
            if label == "credit card credit" and len(values) == 2 and len(accounts) == 1:
                warning("Same card on both lines. Review the debit and credit. Net change is zero.")
            else:
                require(len(accounts) >= 2, "Check the register entry. Use distinct accounts.")
    elif entity == "bank":
        link(row.get("account"), "account")
        require(amount(row.get("cents"), True), "Bank amount is zero.")
        if status("pending", "matched", "posted", "excluded") in ("matched", "posted"):
            link(row.get("entry"), "entry")
        else:
            require("entry" not in row, "Pending and excluded bank rows cannot post.")
        if row.get("rule"):
            link(row["rule"], "rule")
    elif entity == "rule":
        link(row.get("account"), "account")
        link(row.get("destination"), "account")
        if (row.get("field") not in ("description", "bank_text") or row.get("operator") not in ("contains", "exact")
                or row.get("direction") not in ("in", "out") or row.get("kind") not in ("owner", "income", "transfer")
                or type(row.get("priority")) is not int or type(row.get("auto")) is not bool
                or type(row.get("enabled")) is not bool or not row.get("pattern") or "conditions" in row):
            warning("Unsupported rule. Preserved for review only.")
    elif entity == "reviewed_receipts":
        check_reviewed_receipts(row, link, warning)
    elif entity == "attachment_list":
        check_attachment_list(row, link, warning)
        warning("Attachment list only. Original file identities, contents and receipt coverage remain unverified.")
    elif entity in DOCUMENTS:
        if (entity == "receipt" and row.get("status") == "reviewed"
                and "filename" not in row and not row.get("sha256")):
            warning("Original filename unknown.")
        elif entity != "bill" or row.get("sha256") or "filename" in row:
            required_text(row, "filename", 255)
        if entity == "bill":
            status("pending")
            require(not any(k in row for k in ("entry", "payment", "paid_on", "postings")),
                    "A pending bill cannot record a payment or purchase.")
            for field in ("reference", "vendor", "source", "category"):
                if field in row:
                    required_text(row, field, 240)
            if "party" in row:
                link(row["party"], "vendor")
            if not row.get("party") and not row.get("vendor"):
                warning("Vendor unknown.")
            if not row.get("reference"):
                warning("Bill number unknown. Check the source ID.")
            if "due" in row:
                validate_date(row["due"])
                if "date" in row and row["due"] < row["date"]:
                    warning("Due date precedes bill date. Check the original.")
            if "cents" in row:
                amount(row["cents"])
            else:
                warning("Bill amount unknown.")
        elif entity == "receipt":
            if status("pending", "reviewed") == "reviewed":
                link(row.get("entry"), "entry")
                if "matched_bank" in row:
                    link(row["matched_bank"], "bank")
            else:
                require("entry" not in row, "Pending receipt cannot have a confirmed purchase.")
                require("matched_bank" not in row, "Pending receipt cannot have a confirmed bank match.")
            if row.get("party"):
                link(row["party"], "vendor")
            if "cents" in row:
                amount(row["cents"])
        elif not row.get("links"):
            warning("Attachment has no recorded link.")
        if not row.get("sha256"):
            warning("Original file unavailable.")
    elif entity == "timesheet":
        generated = timesheet_key(row)
        require(not row["id"].startswith("timesheet:@") or row["id"] == generated,
                "Check the report and row for this generated reference.")
        require(not refs and "invoice" not in row and "time" not in row,
                "Use a documented charge reference for a timesheet row.")
        check_time(row, warning, observation=True)
        if row.get("customer") is None:
            warning("Customer unknown.")
        else:
            link(row["customer"], "customer")
        if "charge" in row:
            link(row["charge"], "time")
            required_text(row, "charge_evidence", 500)
        else:
            require("charge_evidence" not in row, "Supply the documented charge reference.")
            warning("Time charge link unknown.")
    elif entity == "time":
        link(row.get("customer"), "customer")
        state = status("open", "billed", "unbilled", "converted")
        check_time(row, warning)
        if state == "billed" or (state == "converted" and "invoice" in row):
            link(row.get("invoice"), "invoice")
        elif state == "converted":
            warning("Converted time has no verified invoice line. Keep it out of billing.")
        else:
            require("invoice" not in row, "Only billed or converted time can be allocated.")
            if state == "open":
                warning("Open status does not establish whether this work is billable.")
    elif entity == "invoice":
        link(row.get("customer"), "customer")
        required_text(row, "reference", 160)
        if "entry" in row:
            link(row["entry"], "entry")
        status("open", "partial", "paid", "deposited", "overdue", "void", "disputed")
        if row.get("due") is not None:
            validate_date(row["due"])
            require(row["due"] >= row["date"], "Due date precedes issue.")
        else:
            warning("Due date unknown.")
        if "cash_adjustments" in row:
            require("entry" in row, "Link the original invoice posting for cash adjustments.")
            identifiers, pairs = set(), set()
            for change in lines(row, "cash_adjustments"):
                identifier = required_text(change, "id", 180)
                validate_date(change.get("date"))
                require(change["date"] == row["date"], "Check the original invoice adjustment date.")
                amount(change.get("cents"))
                pair = (link(change.get("income"), "account"), link(change.get("unapplied"), "account"))
                require(identifier not in identifiers and pair not in pairs, "Duplicate invoice adjustment.")
                identifiers.add(identifier)
                pairs.add(pair)
                if "reversed_by" in change:
                    link(change["reversed_by"], "payment")
        items = lines(row, "lines")
        seen = set()
        for item in items:
            name = required_text(item, "id", 180)
            require(name not in seen, "Duplicate invoice line.")
            seen.add(name)
            if "service_billing" in item:
                billing = item["service_billing"]
                require(isinstance(billing, dict), "Check the service billing details.")
                link(billing.get("service_customer"), "customer")
                require(billing.get("billed_customer") == row["customer"],
                        "Check the billed customer against the invoice.")
                required_text(billing, "evidence", 500)
            if "time" in item:
                link(item["time"], "time")
            if "income" in item:
                link(item["income"], "account")
        require(sum(amount(i.get("cents"), True) for i in items) == amount(row.get("cents")),
                "Invoice total differs from the lines.")
    elif entity == "payment":
        link(row.get("customer"), "customer")
        remainder = 0
        if "unallocated" in row:
            held = row["unallocated"]
            require(isinstance(held, dict), "Check the unallocated receipt.")
            link(held.get("income"), "account")
            remainder = amount(held.get("cents"))
        parts = [] if remainder and row.get("allocations") == [] else lines(row, "allocations")
        for p in parts:
            link(p.get("invoice"), "invoice")
            if "applied_on" in p:
                validate_date(p["applied_on"])
            if "unapplied" in p:
                link(p["unapplied"], "account")
            if "categories" in p:
                categories = lines(p, "categories")
                for split in categories:
                    link(split.get("income"), "account")
                require(sum(amount(x.get("cents")) for x in categories) == p.get("cents"),
                        "Check allocation categories.")
        require(remainder + sum(amount(p.get("cents")) for p in parts) == amount(row.get("cents")),
                "Check payment allocations.")
        require(len({p["invoice"] for p in parts}) == len(parts), "Repeated invoice allocation.")
        if row.get("deposit"):
            link(row["deposit"], "deposit")
        else:
            warning("Deposit not established.")
        if row.get("entry"):
            link(row["entry"], "entry")
        else:
            warning("Collection posting unknown.")
    elif entity == "deposit":
        amount(row.get("cents"))
        status("pending", "deposited", "cleared", "unknown")
        if row.get("bank"):
            link(row["bank"], "bank")
        else:
            warning("Bank posting unavailable.")
    elif entity == "statement_list":
        check_statement_list(row, link, warning)
    elif entity == "reconciliation":
        link(row.get("account"), "account")
        validate_date(row.get("reconciled_on"))
        if incoming and "source_order" in row:
            require(type(row["source_order"]) is int and row["source_order"] > 0,
                    "Use a positive whole number for the original reconciliation position.")
        amount(row.get("closing"), True)
        for field in ("changes", "auto_adjustment"):
            if field in row:
                amount(row[field], True)
        if "attachments_listed" in row:
            require(type(row["attachments_listed"]) is bool, "Check whether attachments were listed.")
        require(row.get("status", "summary") == "summary"
                and not {"cleared", "outstanding", "postings"}.intersection(row),
                "Use a statement record for a verified close and its entries.")
        if "detail" in row:
            try:
                check_reconciliation_detail(row)
            except ValueError as exc:
                # Older releases preserved arbitrary extra fields. Keep those books readable.
                if incoming:
                    raise
                warning("Unverified report detail. " + str(exc))
            else:
                warning("Report arithmetic checked. Original bank references and statement files remain unverified.")
                check_changed_lines(row["detail"], warning)
        else:
            warning("Summary only. Statement detail and file coverage remain unverified.")
    elif entity == "statement":
        link(row.get("account"), "account")
        validate_date(row.get("start"))
        require(row["start"] <= row["date"], "Statement dates out of order.")
        amount(row.get("opening"), True)
        amount(row.get("closing"), True)
        status("effective", "superseded", "unavailable")
        for ref in many("cleared") + many("outstanding"):
            link(ref, "bank")
        if "cleared" not in row or "outstanding" not in row or row["status"] == "unavailable":
            warning("Statement detail incomplete.")
    elif entity == "activity" and row.get("status") == "unavailable" and "action" not in row:
        validate_date(row.get("start"))
        require(row["start"] <= row["date"], "Check missing activity dates.")
        require(not any(k in row for k in ("actor", "time", "changes", "sent_invoice", "audit_payment", "audit_entry")),
                "An unavailable period is separate from an event.")
        if "reason" in row:
            required_text(row, "reason", 500)
        warning("Activity unavailable from " + row["start"] + " through " + row["date"] + ".")
    elif entity == "activity":
        required_text(row, "action", 200)
        if incoming and "source_order" in row:
            require(type(row["source_order"]) is int and row["source_order"] > 0,
                    "Use a positive whole number for the original activity position.")
        if not row.get("actor"):
            warning("Unknown actor.")
        if row.get("time"):
            stamp = datetime.fromisoformat(required_text(row, "time", 80).replace("Z", "+00:00"))
            require(stamp.date().isoformat() == row["date"], "Check event date.")
        else:
            warning("Event time unknown.")
        if "sent_invoice" in row:
            sent = link(row["sent_invoice"], "invoice")
            require(row.get("status") != "unavailable" and all(k == sent or kind(k) != "invoice" for k in refs),
                    "Identify one invoice for a recorded send.")
        require("audit_payment" not in row or "audit_entry" not in row,
                "Use one source history per audit event.")
        for field, targets in (("audit_payment", ("payment",)), ("audit_entry", ("entry", "deleted_entry"))):
            if field in row:
                owner = link(row[field], *targets)
                require(row.get("status") != "unavailable" and all(k == owner or kind(k) not in targets for k in refs),
                        f"Identify one {targets[0]} for an audit event.")
        if not refs:
            warning("Event references unknown.")
    return sorted(refs)


def check_activity_count(activity, field, actual, label, linked_label, warnings):
    expected = activity.get(field) if isinstance(activity, dict) else None
    if expected is None:
        return
    if type(expected) is not int or expected < 0:
        warnings.append(f"Check the recorded {label} count. Use a nonnegative whole number.")
    elif expected != actual:
        warnings.append(f"{label.capitalize()} events recorded: {expected}. Linked {linked_label}: {actual}. "
                        "Check the original invoice activity.")


def check_send_posting(records, event, invoice, refs, warnings):
    expected = records[invoice].get("entry")
    if not expected or expected in refs:
        return
    for ref in refs:
        if kind(ref) == "entry" and records[ref]["kind"].strip().casefold() == "invoice":
            note = (f"Check {event}. The send links to {ref}. "
                    f"The journal entry for {invoice} is {expected}.")
            warnings[event].append(note)
            warnings[invoice].append(note)


def check_last_send_date(activity, dates, warnings):
    recorded = activity.get("last_sent_date") if isinstance(activity, dict) else None
    if recorded is None:
        return
    try:
        validate_date(recorded)
    except ValueError:
        warnings.append("Check the recorded last send date. Use YYYY-MM-DD.")
        return
    latest = max(dates, default=None)
    if latest != recorded:
        evidence = f"Latest linked send: {latest}." if latest else "No linked send to verify this date."
        warnings.append(f"Last send date recorded: {recorded}. {evidence} Check the original invoice activity.")


def check_payment_details(activity, linked, warnings):
    """Compare the invoice's independent list with the portion of each payment received."""
    details = activity.get("payment_details") if isinstance(activity, dict) else None
    if details is None:
        return
    expected, identified = Counter(), {}
    try:
        require(isinstance(details, list), "Expected a payment list.")
        for item in details:
            require(isinstance(item, dict), "Expected a payment detail.")
            validate_date(item.get("date"))
            pair = (item["date"], amount(item.get("cents")))
            expected[pair] += 1
            if "payment" in item:
                key = item["payment"]
                require(kind(key) == "payment" and key not in identified, "Check payment reference.")
                identified[key] = pair
    except ValueError:
        warnings.append("Check the recorded payment details. Use a list of dates and positive integer cents "
                        "with a distinct payment reference when known.")
        return
    if expected != Counter(linked.values()) or any(linked.get(k) != v for k, v in identified.items()):
        warnings.append("Check the payment dates and amounts against the original invoice activity. "
                        "The linked payments differ in date, amount, count or reference.")


def check_audit_history(label, expected, positions, warnings):
    """Return true only for a complete, independently counted source history."""
    if expected is None:
        return False
    if type(expected) is not int or expected < 0:
        warnings.append(f"Check the {label} history count. Use a nonnegative whole number.")
    elif len(positions) != expected:
        noun = "event" if expected == 1 else "events"
        warnings.append(f"{label.capitalize()} history expects {expected} {noun} and has {len(positions)}. "
                        "Check all original pages.")
    elif any(type(p) is not int or not 1 <= p <= expected for p in positions) or len(set(positions)) != expected:
        warnings.append(f"Check {label} history positions. Include each source row from 1 to {expected} once.")
    else:
        return True
    return False


def transfer_values(fields):
    """Read explicit snapshots or the original US transfer summary."""
    if "effective_date" in fields or "amount_cents" in fields:
        return fields.get("effective_date"), fields.get("amount_cents")
    raw = fields.get("source_fields")
    if not isinstance(raw, dict) or raw.get("Type:") != "Transfer":
        return None, None
    day, amount_text = raw.get("Date:"), raw.get("Amount:")
    date_match = isinstance(day, str) and re.fullmatch(r"([0-9]{2})/([0-9]{2})/([0-9]{4})", day)
    day = "-".join(date_match.group(3, 1, 2)) if date_match else None
    cents = None
    if isinstance(amount_text, str) and re.fullmatch(r"(?:[0-9]{1,9}|[0-9]{1,3}(?:,[0-9]{3}){1,2})\.[0-9]{2}", amount_text):
        cents = int(amount_text.replace(",", "").replace(".", ""))
    return day, cents


def check_transfer_history(row, events, warnings):
    """Check only the newest transfer details. Earlier versions may legitimately differ."""
    if not events or row["kind"].strip().casefold() != "transfer":
        return
    deleted = kind(row["id"]) == "deleted_entry"
    latest = next(e for e in events if e["source_order"] == 1)
    fields = latest.get("changes")
    if not isinstance(fields, dict):
        return
    if deleted and latest["action"].strip().casefold() == "deleted" and fields.get("deletion_only") is True:
        # A deletion header has no posting. A same-minute edit may also be row 1 itself.
        fields = next((e.get("changes") for e in events if e["source_order"] == 2), None)
        if not isinstance(fields, dict):
            return

    day, cents = transfer_values(fields)
    try:
        validate_date(day)
    except ValueError:
        day = None
    if day and day != row["date"]:
        warnings.append("Transfer date differs from the latest linked history.")

    values = cents if isinstance(cents, list) else [cents]
    if len(values) not in (1, 2) or any(type(v) is not int or v < 0 for v in values):
        return
    if deleted:
        recorded = row.get("cents")
    elif len(row["postings"]) == 2:
        recorded = row["postings"][0]["cents"]
    else:
        return
    if recorded is not None and abs(recorded) != values[-1]:
        warnings.append("Transfer amount differs from the latest linked history.")


def check_deleted_history(row, events, warnings):
    """Count the deletion itself, even if the source shows no posting table for it."""
    expected = row.get("audit_event_count")
    if expected is None:
        warnings.append("Visible event count unknown. Check the original deleted transaction history.")
    deleted = [e for e in events if e["action"].strip().casefold() == "deleted"]
    # An edit and a deletion can share a minute, with the edit shown first.
    if len(deleted) != 1 or deleted[0]["date"] != row["deleted_on"]:
        warnings.append("Check the deletion event and its date against the original history.")
    added = [e for e in events if e["action"].strip().casefold() == "added"]
    if len(added) != 1 or added[0].get("source_order") != len(events):
        warnings.append("Original addition unverified. Earlier history may be unavailable.")


def receipt_amount_matches(purchase, records, cents):
    postings = [(records[p["account"]]["section"], p["cents"]) for p in purchase["postings"]]
    expenses = [value for section, value in postings if section in ("expense", "other_expense")]
    kind = purchase["kind"].strip().casefold()
    if kind in ("purchase", "expense") and len(postings) == 2 and ("equity", cents) in postings:
        # A personal card charge debits equity and adds no business expense.
        return ("card", -cents) in postings
    if kind != "credit card credit":
        return sum(expenses) == cents
    # A refund receipt shows the magnitude. Only reverse a supported card credit.
    cards = [value for section, value in postings if section == "card"]
    return (cards == [cents] and len(expenses) + 1 == len(postings)
            and all(value < 0 for value in expenses) and sum(expenses) == -cents)


def received_layout(records):
    """Older copies can have arbitrary extra fields. Use only unambiguous report hints."""
    parents, positions, errors = {}, {}, {}
    places = defaultdict(list)
    for key, row in records.items():
        if key.startswith("customer:") and "received_parent" in row:
            parent = row["received_parent"]
            if (isinstance(parent, str) and parent.startswith("customer:") and parent in records
                    and "received_parent" not in records[parent]):
                parents[key] = parent
            else:
                errors[key] = "Use a top-level customer as the received payments report parent."
        if key.startswith(("invoice:", "payment:")) and "received_order" in row:
            position = row["received_order"]
            if type(position) is int and position > 0:
                places[position].append(key)
            else:
                errors[key] = "Use a positive whole number for the received payments report position."
    for number, keys in places.items():
        if len(keys) == 1:
            positions[keys[0]] = number
        else:
            for key in keys:
                errors[key] = "Repeated received payments report position."
    return parents, positions, errors


def check_transaction_ids(records, problems, warnings):
    """Compare explicit transaction list identifiers across the current journal only."""
    owners = defaultdict(list)
    for key, row in records.items():
        if key in problems or kind(key) != "entry":
            continue
        source = row.get("transaction_list")
        original = source.get("Transaction ID") if isinstance(source, dict) else None
        if not isinstance(original, str) or not original.strip():
            continue
        owners[original].append(key)
        if original != key.partition(":")[2]:
            warnings[key].append("Transaction list ID differs from the entry reference.")
    for entries in owners.values():
        if len(entries) > 1:
            for key in entries:
                warnings[key].append("Multiple entries share this transaction list ID.")


def check_links(records, refs, chart, problems, warnings):
    used, mapped, effective, cleared, settled = {}, {}, {}, {}, {}
    positions, charges = {}, {}
    paid, deposited, payments = Counter(), Counter(), Counter()
    invoice_payments, invoice_sends = defaultdict(dict), defaultdict(list)
    audit_events = defaultdict(list)
    for key, row in records.items():
        if key in problems:
            continue
        missing = [ref for ref in refs[key] if ref not in records or ref in problems]
        if missing:
            problems[key] = "Unlinked · " + ", ".join(missing)
            continue
        entity = kind(key)

        def unique(index, ref):
            if ref in index:
                raise ValueError("Ambiguous reference also used by " + index[ref])
            index[ref] = key

        try:
            if entity == "account":
                current = row
                seen = {key}
                while current.get("parent"):
                    parent = current["parent"]
                    require(parent not in seen, "Circular account hierarchy.")
                    current = records[parent]
                    require(current["section"] == row["section"], "Inconsistent parent classification.")
                    seen.add(parent)
                if "code" in row:
                    code = row["code"]
                    unique(mapped, code)
                    require(code in chart and chart[code]["section"] == row["section"]
                            and chart[code]["source_id"] in (None, key.partition(":")[2]),
                            "Unmapped or incompatible local account.")
            elif entity == "deleted_entry":
                require("entry:" + key.partition(":")[2] not in records,
                        "The same source transaction has both a journal entry and a deleted history.")
            elif entity == "entry" and len({p["account"] for p in row["postings"]}) == 1:
                require(records[row["postings"][0]["account"]]["section"] == "card",
                        "Offsetting lines require the original card account.")
            elif entity in ("attachment_list", "reviewed_receipts"):
                if entity == "attachment_list":
                    items = ((f"Attachment row {i}", r) for i, r in enumerate(row["rows"], 1))
                else:
                    items = ((f"Visit {n}, row {i}", r) for n, visit in enumerate(row["visits"], 1)
                             for i, r in enumerate(visit["rows"], 1))
                for label, item in items:
                    if "transaction" not in item:
                        continue
                    observed = item["transaction"]
                    purchase = records[observed["entry"]]
                    require(purchase["kind"].strip().casefold() in ("purchase", "expense", "credit card credit"),
                            f"{label}. Link a purchase or credit card credit.")
                    if observed["date"] != purchase["date"]:
                        warnings[key].append(f"{label}. Check the linked transaction date.")
                    if not receipt_amount_matches(purchase, records, observed["cents"]):
                        warnings[key].append(f"{label}. Check the linked transaction amount.")
                    if entity == "reviewed_receipts" and observed["cents"] != item["cents"]:
                        warnings[key].append(f"{label}. Receipt and transaction amounts differ.")
            elif entity == "bank":
                require(records[row["account"]]["section"] in ("bank", "card"), "Check bank account.")
                if "entry" in row:
                    unique(settled, (row["entry"], row["account"]))
                    total = sum(p["cents"] for p in records[row["entry"]]["postings"] if p["account"] == row["account"])
                    require(total == row["cents"], "Bank amount differs from the linked account posting.")
            elif entity == "receipt" and row.get("entry"):
                purchase = records[row["entry"]]
                if "matched_bank" in row:
                    bank = records[row["matched_bank"]]
                    require(bank.get("entry") == row["entry"],
                            "The receipt and bank match must link to the same purchase.")
                if row.get("party") and purchase.get("party") != row["party"]:
                    raise ValueError("Check the vendor on the linked purchase.")
                if "cents" in row and not receipt_amount_matches(purchase, records, row["cents"]):
                    warnings[key].append("Review receipt and purchase amounts.")
            elif entity == "time" and row["status"] == "converted":
                for ref in row.get("links", []):
                    if kind(ref) == "invoice":
                        require(ref == row.get("invoice"), "Link converted time through its invoice line.")
            elif entity == "timesheet":
                unique(positions, (row["report"], row["row"]))
                if "charge" in row:
                    unique(charges, (row["report"], row["charge"]))
                    work = records[row["charge"]]
                    require(work["date"] == row["date"], "Check the charge date.")
                    if row.get("customer") is not None:
                        require(row["customer"] == work["customer"], "Check the charge customer.")
                    if work.get("minutes") is not None and row.get("minutes") is not None:
                        require(work["minutes"] == row["minutes"], "Check the charge duration.")
            elif entity == "invoice":
                for ref in row.get("links", []):
                    if kind(ref) == "time" and records[ref]["status"] == "converted":
                        require(records[ref].get("invoice") == key, "Link converted time through its invoice line.")
                for item in row["lines"]:
                    if "income" in item:
                        require(records[item["income"]]["section"] in ("income", "other_income"), "Check income account.")
                    if "time" in item:
                        unique(used, item["time"])
                        work = records[item["time"]]
                        service_customer = item.get("service_billing", {}).get("service_customer", row["customer"])
                        require(work.get("invoice") == key and work["customer"] == service_customer
                                and work["date"] <= row["date"], "Check billed work, date and customer.")
                        require(item.get("date", work["date"]) == work["date"], "Check the invoice service date.")
                        if work.get("cents") is not None and item["cents"] != work["cents"]:
                            delta = item["cents"] - work["cents"]
                            note = (f'{item["time"]} recorded {work["cents"]} cents. '
                                    f'{key} line {item["id"]} billed {item["cents"]} cents '
                                    f'({delta:+d} cents difference). Review both originals.')
                            warnings[key].append(note)
                            warnings[item["time"]].append(note)
            elif entity == "activity":
                if "sent_invoice" in row:
                    invoice = row["sent_invoice"]
                    invoice_sends[invoice].append(row["date"])
                    check_send_posting(records, key, invoice, refs[key], warnings)
                for field in ("audit_payment", "audit_entry"):
                    if field in row:
                        audit_events[row[field]].append(row)
            elif entity == "payment":
                for p in row["allocations"]:
                    invoice = records[p["invoice"]]
                    require(invoice["customer"] == row["customer"] and invoice["status"] != "void",
                            "Check invoice customer and status.")
                    if "applied_on" in p:
                        require(p["applied_on"] >= max(invoice["date"], row["date"]),
                                "Application precedes payment or invoice.")
                    paid[p["invoice"]] += p["cents"]
                    invoice_payments[p["invoice"]][key] = (row["date"], p["cents"])
                if row.get("deposit"):
                    require(records[row["deposit"]]["date"] >= row["date"], "Deposit precedes payment.")
                    deposited[row["deposit"]] += row["cents"]
                    payments[row["deposit"]] += 1
                if row.get("entry"):
                    event = records[row["entry"]]
                    unique(settled, ("collection", row["entry"]))
                    require(event["date"] == row["date"] and event.get("party") == row["customer"],
                            "Check collection posting date and customer.")
            elif entity == "deposit" and row.get("bank"):
                bank = records[row["bank"]]
                unique(settled, ("deposit", row["bank"]))
                require(row["cents"] == bank["cents"], "Check deposit amount.")
            elif entity == "statement_list":
                require(records[row["account"]]["section"] in ("bank", "card"), "Check statement list account.")
            elif entity == "reconciliation":
                require(records[row["account"]]["section"] in ("bank", "card"), "Check reconciliation account.")
            elif entity == "statement":
                if row["status"] == "effective":
                    unique(effective, (row["account"], row["date"]))
                    for ref in row.get("cleared", []):
                        unique(cleared, ref)
                require(not set(row.get("cleared", [])) & set(row.get("outstanding", [])), "Check outstanding list.")
                for ref in row.get("cleared", []) + row.get("outstanding", []):
                    require(records[ref]["account"] == row["account"] and records[ref]["date"] <= row["date"],
                            "Check statement references.")
                if "cleared" in row:
                    require(row["opening"] + sum(records[k]["cents"] for k in row["cleared"]) == row["closing"],
                            "Statement does not balance.")
        except (KeyError, TypeError, ValueError) as exc:
            problems[key] = str(exc) if isinstance(exc, ValueError) else "Check referenced record."
    check_transaction_ids(records, problems, warnings)
    for key, row in records.items():
        if key in problems:
            continue
        if kind(key) == "time" and "invoice" in row and key not in used:
            problems[key] = "Unlinked · missing billed invoice line."
        if kind(key) in ("payment", "entry", "deleted_entry") and "audit_event_count" in row:
            positions = [event.get("source_order") for event in audit_events[key]]
            complete = check_audit_history(kind(key).replace("_", " "), row["audit_event_count"], positions, warnings[key])
            if complete and kind(key) != "payment":
                check_transfer_history(row, audit_events[key], warnings[key])
        if kind(key) == "deleted_entry":
            check_deleted_history(row, audit_events[key], warnings[key])
        if kind(key) == "invoice":
            activity = row.get("invoice_activity")
            linked = invoice_payments[key]
            check_activity_count(activity, "payment_events", len(linked), "payment", "payments", warnings[key])
            check_payment_details(activity, linked, warnings[key])
            dates = invoice_sends[key]
            check_activity_count(activity, "sent_count", len(dates), "send", "sends", warnings[key])
            check_last_send_date(activity, dates, warnings[key])
            if paid[key] > row["cents"]:
                problems[key] = "Payment exceeds invoice."
            if row["status"] != "void" and (row["status"] in ("paid", "deposited")) != (paid[key] == row["cents"]):
                warnings[key].append("Invoice status and available payments disagree.")
        if kind(key) == "deposit" and (deposited[key] != row["cents"] or payments[key] != 1):
            warnings[key].append("Unresolved deposit. Check grouped payments and fees.")
