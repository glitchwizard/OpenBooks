"""Account codes are permanent. Labels and parentage are descriptive only."""

import csv
import hashlib
import io
import json
import re
from collections import Counter

from expenses import CATEGORIES
from fields import ACCOUNTS

TYPES = ("bank", "card", "income", "expense", "asset", "liability", "equity")
SYSTEM = {
    **dict.fromkeys(ACCOUNTS, "bank"), **dict.fromkeys(CATEGORIES, "expense"),
    "Interest": "income", "Services": "income", "Owner equity": "equity",
    "Unapplied cash payment income": "income",
    "Retained earnings": "equity", "Unassigned funding": "asset",
    "Undeposited payments": "asset", "Transfers in transit": "asset",
}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS chart (
        code TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
        parent TEXT REFERENCES chart(code) DEFERRABLE INITIALLY DEFERRED,
        active INTEGER NOT NULL, builtin INTEGER NOT NULL
    )""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(chart)")}
    if "section" not in columns:
        db.execute("ALTER TABLE chart ADD COLUMN section TEXT")
        db.execute("ALTER TABLE chart ADD COLUMN source_id TEXT")
        db.execute("UPDATE chart SET section=kind")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS source_account ON chart(source_id)")
    db.executemany("INSERT OR IGNORE INTO chart(code,name,kind,parent,active,builtin,section) VALUES (?,?,?,NULL,1,1,?)",
                   [(key, key, kind, kind) for key, kind in SYSTEM.items()])


def codes(db, *kinds):
    return [code for code, kind in db.execute("SELECT code, kind FROM chart WHERE active") if kind in kinds]


def check(db, code, *kinds):
    if not isinstance(code, str) or code not in codes(db, *kinds):
        raise ValueError("Choose an active " + " or ".join(kinds) + " account.")
    return code


def records(db):
    return {r["code"]: dict(r) for r in db.execute("SELECT * FROM chart ORDER BY rowid")}


def labels(rows):
    def label(row):
        parts = [row["name"]]
        parent = row["parent"]
        while parent:
            parts.append(rows[parent]["name"])
            parent = rows[parent]["parent"]
        path = " / ".join(reversed(parts))
        return path if row["builtin"] else f'{path} [{row["code"]}]'
    return {k: label(v) for k, v in rows.items()}


def options(db):
    rows = records(db)
    return {"labels": labels(rows), "categories": codes(db, "expense"),
            "accounts": codes(db, "bank", "card"), "cards": codes(db, "card"),
            "income": codes(db, "income"), "equity": codes(db, "equity")}


def parse(text, header):
    if not isinstance(text, str) or len(text) > 110000 or "\x00" in text:
        raise ValueError("Use a smaller text file with the example columns.")
    try:
        reader = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
        if next(reader, []) != header.split(","):
            raise ValueError("Use the header " + header)
        rows = [[cell.strip() for cell in row] for row in reader if row]
    except csv.Error as exc:
        raise ValueError("Invalid CSV. Check quotes and commas.") from exc
    if not 1 <= len(rows) <= 1000 or any(len(r) != len(header.split(",")) for r in rows):
        raise ValueError("Use 1–1,000 rows with all columns present.")
    return rows


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preview(db, fields):
    existing = records(db)
    combined = dict(existing)
    changes = {}
    errors = []
    text = fields.get("csv")
    header = "code,name,type,parent,active"
    if isinstance(text, str) and text.lstrip("\ufeff").startswith(header + ","):
        header += ",source_id,section"
    for code, name, kind, parent, active, *mapping in parse(text, header):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", code) or not 1 <= len(name) <= 90:
            raise ValueError("Use a short stable code, such as bank2, and a name for each account.")
        if code in changes:
            raise ValueError(f"Repeated code {code}. Choose distinct codes.")
        if kind not in TYPES or active not in ("yes", "no"):
            errors.append(f"{code} needs a supported type and active status (yes or no).")
        prior = existing.get(code)
        if prior and (prior["builtin"] or prior["kind"] != kind):
            errors.append(f"{code} is reserved or would change account type.")
        source_id = (prior or {}).get("source_id")
        section = (prior or {}).get("section", kind)
        if mapping:
            ref, section = mapping
            if not ref or len(ref) > 170 or (source_id and ref != source_id):
                errors.append(f"{code} needs its original stable source ID.")
            source_id = ref
            if section != kind and not (kind in ("income", "expense") and section == "other_" + kind):
                errors.append(f"Choose a compatible report section for {code}.")
        changes[code] = combined[code] = dict(code=code, name=name, kind=kind, parent=parent or None,
                                               source_id=source_id, section=section,
                                               active=int(active == "yes"), builtin=0)
    refs = [r["source_id"] for r in combined.values() if r["source_id"]]
    if len(refs) != len(set(refs)):
        errors.append("A source account cannot map to more than one code.")
    for code, row in combined.items():
        seen = {code}
        parent = row["parent"]
        while parent:
            if parent in seen or parent not in combined or combined[parent]["section"] != row["section"]:
                errors.append(f"Check the type and parent chain for {code}.")
                break
            seen.add(parent)
            parent = combined[parent]["parent"]
    if len({k.casefold() for k in combined}) != len(combined):
        errors.append("Codes must be distinct even when compared without capitalization.")
    freq = Counter((r["name"].casefold(), r["parent"]) for r in combined.values())
    plan = []
    for code, row in changes.items():
        action = "New" if code not in existing else "Unchanged" if existing[code] == row else "Update"
        duplicate = freq[row["name"].casefold(), row["parent"]] > 1
        plan.append({**row, "action": action, "duplicate": duplicate})
    return {"rows": plan, "errors": errors, "token": fingerprint([existing, changes])}


def apply(db, fields):
    plan = preview(db, fields)
    if plan["errors"] or plan["token"] != fields.get("token"):
        raise ValueError("Review the current mapping and resolve errors first.")
    db.executemany("""INSERT INTO chart VALUES (:code,:name,:kind,:parent,:active,0,:section,:source_id)
        ON CONFLICT(code) DO UPDATE SET name=excluded.name,parent=excluded.parent,active=excluded.active,
        section=excluded.section,source_id=excluded.source_id
        WHERE name!=excluded.name OR parent IS NOT excluded.parent OR active!=excluded.active
            OR section!=excluded.section OR source_id IS NOT excluded.source_id""",
                   plan["rows"])
