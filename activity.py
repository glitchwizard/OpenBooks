"""Local change history. Triggers run inside the same transaction as the change."""

import json
from contextlib import contextmanager

# These are application-owned table names. Never copy attachments or raw imports into the log.
TABLES = ("expenses", "expense_items", "bank_lines", "bank_decisions", "deposit_links", "receipts", "category_rules",
          "chart", "funding", "invoices", "terms", "time_entries", "payments", "payment_allocations", "earlier_payments", "invoice_income",
          "payment_credits", "credit_applications", "opening_credits", "opening_applications",
          "direct_payments", "payment_clearances", "card_repayments", "card_credits", "clearing_marks",
          "statements", "coverage", "cleared", "outstanding", "cutover")
OMIT = {"attachment", "file_hash", "token", "source_key"}


def initialize(db, extra=()):
    db.execute("""CREATE TABLE IF NOT EXISTS activity (
        id INTEGER PRIMARY KEY, recorded TEXT DEFAULT CURRENT_TIMESTAMP,
        actor TEXT NOT NULL, action TEXT NOT NULL, entity TEXT NOT NULL,
        before_data TEXT, after_data TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS activity_context (id INTEGER PRIMARY KEY CHECK(id=1), actor TEXT)")
    db.execute("INSERT OR IGNORE INTO activity_context VALUES (1,'Manual')")
    for table in (*TABLES, *extra):
        columns = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")') if r[1] not in OMIT]
        # Recreate after a schema upgrade so new fields are represented.
        for op in ("INSERT", "UPDATE", "DELETE"):
            trigger = f"log_{table}_{op}"
            db.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            def payload(side):
                if side == "old" and op == "INSERT" or side == "new" and op == "DELETE":
                    return "NULL"
                pairs = ", ".join(f"'{c}',{side}.\"{c}\"" for c in columns)
                return f"json_object({pairs})"
            db.execute(f"""CREATE TRIGGER {trigger} AFTER {op} ON {table} BEGIN
                INSERT INTO activity(actor,action,entity,before_data,after_data)
                SELECT actor,'{op.lower()}','{table}',{payload('old')},{payload('new')}
                FROM activity_context WHERE id=1;
            END""")


@contextmanager
def actor(db, name):
    previous = db.execute("SELECT actor FROM activity_context WHERE id=1").fetchone()[0]
    db.execute("UPDATE activity_context SET actor=? WHERE id=1", (name,))
    try:
        yield
    finally:
        db.execute("UPDATE activity_context SET actor=? WHERE id=1", (previous,))


def source_coverage(db, query):
    """Known gaps are evidence supplied with the source, never inferred from a quiet interval."""
    start, end = query.get("from", "1000-01-01"), query.get("to", "9999-12-31")
    gaps = []
    recorded = unknown = 0
    for raw, in db.execute("SELECT payload FROM source_latest WHERE ref GLOB 'activity:*' ORDER BY ref"):
        item = json.loads(raw)
        if item.get("status") == "unavailable" and "start" in item and "action" not in item:
            if item["start"] <= end and item["date"] >= start:
                gaps.append(dict(ref=item["id"], start=item["start"], end=item["date"], reason=item.get("reason")))
        elif start <= item["date"] <= end:
            recorded += 1
            if not item.get("actor"):
                unknown += 1
    return dict(gaps=sorted(gaps, key=lambda r: r["start"]), recorded=recorded, unknown=unknown)


def listing(db, query):
    conditions, args = [], []
    for col, key in (("actor", "actor"), ("entity", "entity"), ("action", "action")):
        if query.get(key):
            conditions.append(col + "=?")
            args.append(query[key])
    for key, op in (("from", ">="), ("to", "<=")):
        if query.get(key):
            conditions.append("substr(recorded,1,10)" + op + "?")
            args.append(query[key])
    if query.get("q"):
        conditions.append("instr(lower(coalesce(before_data,'')||coalesce(after_data,'')),lower(?))>0")
        args.append(query["q"])
    if query.get("before"):
        conditions.append("id<?")
        args.append(int(query["before"]))
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    rows = [dict(r) for r in db.execute("SELECT * FROM activity" + where + " ORDER BY id DESC LIMIT 101", args)]
    for item in rows:
        for field in ("before_data", "after_data"):
            item[field] = json.loads(item[field]) if item[field] else None
    return {"source": source_coverage(db, query), "events": rows[:100], "more": len(rows) > 100,
            "actors": [r[0] for r in db.execute("SELECT DISTINCT actor FROM activity ORDER BY actor")],
            "entities": [r[0] for r in db.execute("SELECT DISTINCT entity FROM activity ORDER BY entity")]}
