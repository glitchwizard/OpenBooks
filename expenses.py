"""Validation and storage shared by manual and bank-entered expenses."""

import re
from datetime import date

from fields import TRANSACTION_DESCRIPTION_LIMIT, selection

CATEGORIES = (
    "Advertising", "Equipment", "Insurance", "Meals", "Office supplies",
    "Professional services", "Rent", "Software", "Transport", "Travel",
    "Utilities", "Other",
)


def amount_in_cents(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Enter a dollar amount with up to nine digits and two decimal places.")
    dollars, _, fraction = value.partition(".")
    cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
    if cents == 0:
        raise ValueError("The amount must be greater than zero.")
    return cents


def valid_category(category, db=None):
    if db is not None:
        import chart
        return chart.check(db, category, "expense")
    if category not in CATEGORIES:
        raise ValueError("Choose a category.")
    return category


def validate_date(paid_on):
    if not isinstance(paid_on, str) or not re.fullmatch(r"[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}", paid_on):
        raise ValueError("Choose a payment date.")
    try:
        date.fromisoformat(paid_on)
    except ValueError:
        raise ValueError("Choose a valid payment date.") from None


def check_reviewed_matches(fields, available_ids):
    # A receipt and a bank debit can be reviewed in separate tabs. Check inside
    # the write transaction so a new candidate cannot appear before the insert.
    reviewed = selection(fields.get("reviewed_matches", []), allow_empty=True)
    if set(reviewed) != set(available_ids):
        raise ValueError("Possible matches changed. Refresh and check the purchases before creating an expense.")


def purchase_items(fields, total):
    if "items" not in fields:
        return []
    items = fields["items"]
    if not isinstance(items, list) or not items:
        raise ValueError("Enter at least one item or remove the item list.")
    lines = []
    for item in items:
        if not isinstance(item, dict) or item.keys() != {"description", "amount"}:
            raise ValueError("Each item needs just a description and an amount.")
        description = item["description"]
        if (not isinstance(description, str) or not description.strip() or "\x00" in description
                or len(description) > TRANSACTION_DESCRIPTION_LIMIT):
            raise ValueError(f"Enter an item description of up to {TRANSACTION_DESCRIPTION_LIMIT} characters.")
        lines.append((description, amount_in_cents(item["amount"])))
    if sum(cents for _, cents in lines) != total:
        raise ValueError("Item amounts must add up to the purchase amount.")
    return lines


def with_items(db, rows, *, expense_key="id"):
    """Attach detail after selecting purchases so joins never multiply their totals."""
    purchases = [dict(row) for row in rows]
    for start in range(0, len(purchases), 500):
        batch = {}
        for row in purchases[start:start + 500]:
            # Several receipts can share a purchase. Pending receipts and refunds have no expense.
            if row[expense_key] is not None:
                batch.setdefault(row[expense_key], []).append(row)
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        for key, description, cents in db.execute(f"""
            SELECT expense, description, cents FROM expense_items
            WHERE expense IN ({marks}) ORDER BY expense, position
        """, tuple(batch)):
            for row in batch[key]:
                row.setdefault("items", []).append({"description": description, "cents": cents})
    return purchases


def validated_payee(value):
    # An explicit empty string preserves an unknown name. Never infer it from a memo.
    if (not isinstance(value, str) or "\x00" in value
            or (value != "" and not 1 <= len(value.strip()) <= 100)):
        raise ValueError("Enter a payee of up to 100 characters.")
    return value.strip()


def record(db, fields):
    paid_on = fields.get("paid_on")
    validate_date(paid_on)
    payee = validated_payee(fields.get("payee"))
    description = fields.get("description", "")
    if not isinstance(description, str) or "\x00" in description or len(description) > TRANSACTION_DESCRIPTION_LIMIT:
        raise ValueError(f"Use up to {TRANSACTION_DESCRIPTION_LIMIT} characters for the description.")
    category = valid_category(fields.get("category"), db)
    cents = amount_in_cents(fields.get("amount"))
    lines = purchase_items(fields, cents)
    # Allocate in the same statement as the insert, even for simultaneous saves.
    cursor = db.execute("""
        INSERT INTO expenses (id, paid_on, payee, category, description, cents)
        SELECT 1 + max(coalesce((SELECT max(id) FROM expenses), 0),
                       coalesce((SELECT max(id) FROM retired_expense_ids), 0)),
               ?, ?, ?, ?, ?
        """,
        (paid_on, payee, category, description.strip(), cents),
    )
    key = cursor.lastrowid
    if lines:
        db.executemany("INSERT INTO expense_items (expense, position, description, cents) VALUES (?, ?, ?, ?)",
                       ((key, pos, description, amount) for pos, (description, amount) in enumerate(lines)))
    return key
