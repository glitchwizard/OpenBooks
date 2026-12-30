"""Input checks shared across the local workflows."""

ACCOUNTS = ("Checking", "Savings")
TIME_DESCRIPTION_LIMIT = 2000
TRANSACTION_DESCRIPTION_LIMIT = 2000
LABEL_LIMIT = 500


def valid_label(value, limit=LABEL_LIMIT):
    """Optional single-line labels must round-trip through the editor."""
    return (isinstance(value, str) and len(value) <= limit
            and (value == "" or bool(value.strip())) and not any(c in value for c in "\r\n\x00"))


def imported_id(key):
    """Only id: keys carry a bank-supplied reference. Batch fingerprints are internal."""
    return key[3:] if key and key.startswith("id:") else None


def identifier(value):
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError("Choose a valid record.")
    return value


def selection(values, allow_empty=False):
    if not isinstance(values, list) or (not allow_empty and not values):
        raise ValueError("Select at least one entry.")
    ids = [identifier(v) for v in values]
    if len(set(ids)) != len(ids):
        raise ValueError("Each entry can be selected only once.")
    return ids


def required_text(fields, name, limit):
    text = fields.get(name)
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= limit or "\x00" in text:
        raise ValueError(f"Enter a {name} up to {limit} characters.")
    return text.strip()


def validate_account(value):
    if value not in ACCOUNTS:
        raise ValueError("Choose Checking or Savings.")
    return value
