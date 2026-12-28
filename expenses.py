"""Validation and storage shared by manual and bank-entered expenses."""

import re
from datetime import date

from fields import selection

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


def record(db, fields):
    paid_on = fields.get("paid_on")
    validate_date(paid_on)
    payee = fields.get("payee")
    # An explicit empty string preserves an unknown name. Never infer it from a memo.
    if not isinstance(payee, str) or (payee != "" and not 1 <= len(payee.strip()) <= 100):
        raise ValueError("Enter a payee of up to 100 characters.")
    description = fields.get("description", "")
    if not isinstance(description, str) or len(description) > 200:
        raise ValueError("Use up to 200 characters for the description.")
    category = valid_category(fields.get("category"), db)
    cents = amount_in_cents(fields.get("amount"))
    # Allocate in the same statement as the insert, even for simultaneous saves.
    cursor = db.execute("""
        INSERT INTO expenses (id, paid_on, payee, category, description, cents)
        SELECT 1 + max(coalesce((SELECT max(id) FROM expenses), 0),
                       coalesce((SELECT max(id) FROM retired_expense_ids), 0)),
               ?, ?, ?, ?, ?
        """,
        (paid_on, payee.strip(), category, description.strip(), cents),
    )
    return cursor.lastrowid
