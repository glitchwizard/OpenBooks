"""Ordered bank rules. Only rows arriving after explicit opt-in can post."""

import json
from collections import Counter

import activity
import chart
from fields import TRANSACTION_DESCRIPTION_LIMIT, identifier, required_text


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS bank_rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL,
        name TEXT NOT NULL UNIQUE, priority INTEGER NOT NULL UNIQUE,
        account TEXT NOT NULL REFERENCES chart(code), direction TEXT NOT NULL,
        field TEXT NOT NULL, operator TEXT NOT NULL, pattern TEXT NOT NULL,
        kind TEXT NOT NULL, destination TEXT NOT NULL REFERENCES chart(code),
        memo TEXT NOT NULL, enabled INTEGER NOT NULL, auto INTEGER NOT NULL)""")
    columns = {r[1] for r in db.execute("PRAGMA table_info(bank_rules)")}
    if "post_first" not in columns:
        db.execute("ALTER TABLE bank_rules ADD COLUMN post_first INTEGER NOT NULL DEFAULT 0")
    if "copy_description" not in columns:
        db.execute("ALTER TABLE bank_rules ADD COLUMN copy_description INTEGER NOT NULL DEFAULT 0")
    # Freeze the suggestion at arrival. Editing a rule cannot enable it retroactively.
    db.execute("""CREATE TABLE IF NOT EXISTS arrivals(
        line INTEGER PRIMARY KEY REFERENCES bank_lines(id), rule TEXT, blocked TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS rule_decisions(
        decision INTEGER PRIMARY KEY REFERENCES bank_decisions(id) ON DELETE CASCADE,
        rule TEXT NOT NULL, reason TEXT NOT NULL, confirmed_line INTEGER REFERENCES bank_lines(id))""")
    if "confirmed_line" not in {r[1] for r in db.execute("PRAGMA table_info(rule_decisions)")}:
        # Previous versions recorded only automatic actions in this table.
        db.execute("ALTER TABLE rule_decisions ADD COLUMN confirmed_line INTEGER REFERENCES bank_lines(id)")


def rules(db):
    return [dict(r) for r in db.execute("SELECT * FROM bank_rules ORDER BY priority")]


FIELDS = ("name", "priority", "account", "direction", "field", "operator",
          "pattern", "kind", "destination", "memo", "enabled", "auto")


def definition(db, data):
    if set(data) - set(FIELDS) - {"id", "revision"}:
        raise ValueError("Unsupported rule fields. Review all conditions before enabling.")
    name = required_text(data, "name", 80)
    priority = identifier(data.get("priority"))
    account = chart.check(db, data.get("account"), "bank", "card")
    direction = data.get("direction")
    field, operator = data.get("field"), data.get("operator")
    if direction not in ("in", "out") or field not in ("description", "bank_text") or operator not in (
            "contains", "exact"):
        raise ValueError("Use one direction and one exact or contains condition on description or bank text.")
    pattern = required_text(data, "pattern", 200)
    kind = data.get("kind")
    if kind == "income" and direction == "in":
        chart.check(db, account, "bank")
        dest = chart.check(db, data.get("destination"), "income")
    elif kind == "transfer":
        dest = chart.check(db, data.get("destination"), "bank", "card")
        if dest == account:
            raise ValueError("Choose a different transfer account.")
    elif kind == "owner" and data.get("destination") != "Retained earnings":
        dest = chart.check(db, data.get("destination"), "equity")
    else:
        raise ValueError("Choose incoming income, a transfer or an owner movement.")
    memo = data.get("memo", "")
    if not isinstance(memo, str) or len(memo) > 200 or "\x00" in memo:
        raise ValueError("Enter a memo of up to 200 characters.")
    return (name, priority, account, direction, field, operator, pattern, kind, dest, memo,
            data.get("enabled") is True, data.get("auto") is True)


def configure(db, data):
    key = identifier(data["id"]) if "id" in data else None
    # Never infer local posting choices from imported rule definitions.
    fields = dict(data)
    post_first = fields.pop("post_first", False)
    copy_description = fields.pop("copy_description", False)
    values = definition(db, fields)
    if type(copy_description) is not bool:
        raise ValueError("Choose whether to copy the bank description to the income line.")
    if copy_description and (fields["kind"] != "income" or fields.get("auto") is not True):
        raise ValueError("Copying the bank description requires an automatic income rule.")
    if type(post_first) is not bool:
        raise ValueError("Choose whether to record the transfer before the other bank entry arrives.")
    if post_first:
        if fields["kind"] != "transfer" or fields.get("auto") is not True:
            raise ValueError("Recording the first entry requires an automatic bank transfer rule.")
        chart.check(db, fields["account"], "bank")
        chart.check(db, fields["destination"], "bank")
    values = (*values, post_first, copy_description)
    name, priority = values[:2]
    if db.execute("SELECT 1 FROM bank_rules WHERE (name=? OR priority=?) AND id!=?",
                  (name, priority, key or 0)).fetchone():
        raise ValueError("Choose a unique rule name and priority.")
    if key is None:
        db.execute("INSERT INTO bank_rules VALUES(NULL,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
    elif not db.execute("""UPDATE bank_rules SET revision=revision+1, name=?,priority=?,account=?,
                        direction=?,field=?,operator=?,pattern=?,kind=?,destination=?,memo=?,enabled=?,auto=?,
                        post_first=?,copy_description=?
                        WHERE id=? AND revision=?""", (*values, key, identifier(data.get("revision")))).rowcount:
        raise ValueError("Refresh the rules before changing this version.")


def matches(ordered, line):
    for rule in ordered:
        if not rule["enabled"] or rule["account"] != line["account"]:
            continue
        if (line["cents"] > 0) != (rule["direction"] == "in"):
            continue
        value = (line["memo"] if rule["field"] == "description" else line["bank_text"]) or ""
        needle = rule["pattern"].casefold()
        if needle == value.casefold() or (rule["operator"] == "contains" and needle in value.casefold()):
            yield rule


def reason(rule):
    return (f'{rule["name"]} · {rule["field"].replace("_", " ")} {rule["operator"]} '
            f'“{rule["pattern"]}” → {rule["kind"]} · {rule["destination"]}'
            + (" · " + rule["memo"] if rule["memo"] else "")
            + (" · Post on first entry" if rule.get("post_first") else "")
            + (" · Copy bank description on automatic posts" if rule.get("copy_description") else ""))


def explain(db, lines):
    ordered = rules(db)
    posted = {key: (text, line) for key, text, line in db.execute(
        "SELECT decision,reason,confirmed_line FROM rule_decisions")}
    blocked = dict(db.execute("SELECT line,blocked FROM arrivals WHERE blocked IS NOT NULL"))
    for line in lines:
        if line["kind"]:
            text, confirmed = posted.get(line["decision_id"], (None, None))
            line["automatic"] = text if confirmed is None else None
            line["confirmed_rule"] = text if confirmed is not None else None
        else:
            rule = next(matches(ordered, line), None)
            if rule:
                line["proposal"] = reason(rule)
                line["proposal_rule"] = {k: rule[k] for k in ("id", "revision", "kind", "destination")}
                line["hold"] = blocked.get(line["id"])


def confirm(db, line, fields):
    """Recheck an explicit choice inside the bank decision transaction."""
    selection = fields["bank_rule"]
    action = fields.get("kind")
    kind = "transfer" if action == "record_transfer" else action
    rule = next(matches(rules(db), line), None)
    if (not isinstance(selection, dict) or set(selection) != {"id", "revision"} or not rule
            or identifier(selection["id"]) != rule["id"] or identifier(selection["revision"]) != rule["revision"]
            or kind != rule["kind"]):
        raise ValueError("Refresh bank review and check the suggested rule before confirming.")
    chart.check(db, line["account"], "bank", "card")
    if action == "transfer":
        target = db.execute("SELECT account FROM bank_lines WHERE id=?", (identifier(fields.get("target")),)).fetchone()
        destination = chart.check(db, target[0] if target else None, "bank", "card")
    else:
        destination = fields.get("account")
    if destination != rule["destination"]:
        raise ValueError("Check the destination before confirming this bank rule.")
    return rule


def record_rule(db, line_id, rule, *, manual):
    text = reason(rule)
    if manual or rule["post_first"] or rule["copy_description"]:
        text = f'Rule #{rule["id"]} v{rule["revision"]} · {rule["account"]} · Bank #{line_id} · {text}'
    db.execute("""INSERT INTO rule_decisions(decision, rule, reason, confirmed_line)
                  SELECT decision_id, ?, ?, ? FROM bank_lines WHERE id=?""",
               (json.dumps(rule), text, line_id if manual else None, line_id))


def arrival_snapshot(rule):
    # Older pending rows omit local options that default to off.
    if rule:
        rule = {k: v for k, v in rule.items() if v or k not in ("post_first", "copy_description")}
    return json.dumps(rule, sort_keys=True)


def process(db, first):
    """Evaluate only fresh arrivals and their still-eligible transfer counterparts."""
    import bank
    ordered = rules(db)
    if not ordered:
        return
    active = {r[0] for r in db.execute("SELECT code FROM chart WHERE active")}
    pending = {r["id"]: r for r in bank.queue(db) if not r["kind"]}
    fresh = {key for key in pending if key >= first}
    if not fresh:
        return
    frozen = dict(db.execute("SELECT line,rule FROM arrivals WHERE blocked IS NULL"))
    plans = {}
    for key, row in pending.items():
        matching = list(matches(ordered, row))
        rule = matching[0] if matching else None
        snapshot = arrival_snapshot(rule)
        if key in fresh:
            frozen[key] = snapshot
            db.execute("INSERT INTO arrivals VALUES (?,?,NULL)", (key, snapshot))
        if rule and rule["auto"] and frozen.get(key) == snapshot:
            plans[key] = (rule, len(matching))
    # Evaluate all conflicts before posting anything in this batch.
    def conflict(row, choices):
        return (not row["memo"] or row["similar"] or row.get("suggested") or not row["source_key"].startswith("id:")
                or any(v for k, v in choices.items() if k != "transfer")
                or db.execute("SELECT 1 FROM statements WHERE account=? AND ended_on>=?",
                              (row["account"], row["posted_on"])).fetchone())

    ready = []
    for key, (rule, count) in plans.items():
        transfer = rule["kind"] == "transfer"
        if key not in fresh and not transfer:
            continue
        row = pending[key]
        choices = bank.candidates(db, key, near=True)
        pairs = choices["transfer"]
        if key not in fresh and not any(x["id"] in fresh for x in pairs):
            continue
        payload = dict(id=key, kind=rule["kind"], account=rule["destination"], near=True)
        if not row["memo"]:
            direction = "debit" if row["cents"] < 0 else "credit"
            hold = f"Review this {direction} without a description"
        elif (count > 1 or conflict(row, choices) or (not transfer and pairs)
                or rule["destination"] not in active or row["account"] not in active):
            hold = "Check overlapping rules, matches, dates and bank IDs"
        elif transfer and not pairs:
            if not rule["post_first"] or key not in fresh:
                continue
            # This entry would post to both accounts on the same date.
            if db.execute("SELECT 1 FROM statements WHERE account=? AND ended_on>=?",
                          (rule["destination"], row["posted_on"])).fetchone():
                hold = "Check the other bank account's closed statement"
            else:
                payload["kind"] = "record_transfer"
                hold = None
        elif transfer:
            other = pending[pairs[0]["id"]]
            back = bank.candidates(db, other["id"], near=True)
            if (len(pairs) != 1 or other["account"] != rule["destination"]
                    or len(back["transfer"]) != 1 or conflict(other, back)
                    or other.get("proposal") or frozen.get(other["id"]) != "null"):
                hold = "Check both sides of the transfer"
            else:
                payload["target"] = other["id"]
                hold = None
        else:
            hold = None
        if hold:
            db.execute("UPDATE arrivals SET blocked=? WHERE line=?", (hold, key))
        else:
            if rule["kind"] == "income" and rule["copy_description"]:
                payload["description"] = row["memo"]
            ready.append((payload, rule))
    for payload, rule in ready:
        with activity.actor(db, "Rule · " + rule["name"]):
            bank.decide(db, payload)
            record_rule(db, payload["id"], rule, manual=False)

def mapped(db):
    """Resolve explicit source account references without guessing from names."""
    sources = [json.loads(r[0]) for r in db.execute(
        "SELECT payload FROM source_latest WHERE ref GLOB 'rule:*' ORDER BY ref")]
    if not sources:
        return []
    codes = {k: json.loads(raw).get("code") for k, raw in db.execute(
        "SELECT ref,payload FROM source_latest WHERE ref GLOB 'account:*'")}
    local = {r["name"]: r for r in rules(db)}
    order = Counter(r.get("priority") for r in sources if type(r.get("priority")) is int)
    names = Counter(r["name"].strip() for r in sources)
    rows = []
    for record in sources:
        item = dict(ref=record["id"], name=record["name"])
        rows.append(item)
        try:
            extra = set(record) - set(FIELDS) - {"id", "links", "date"}
            if extra:
                raise ValueError("Unsupported rule fields · " + ", ".join(sorted(extra)))
            if any(type(record.get(k)) is not bool for k in ("enabled", "auto")):
                raise ValueError("Check the original enabled and automatic settings.")
            rule = {k: record[k] for k in FIELDS if k in record}
            for key in ("account", "destination"):
                ref = rule[key]
                if not codes.get(ref):
                    raise ValueError("Missing local code for " + ref)
                rule[key] = codes[ref]
            match = dict(zip(FIELDS, definition(db, rule)))
            if order[match["priority"]] > 1 or names[match["name"]] > 1:
                raise ValueError("Repeated name or priority. Check the original order.")
            saved = local.get(match["name"])
            item["definition"] = match
            item["summary"] = reason(match)
            item["differences"] = [k for k in FIELDS if saved[k] != match[k]] if saved else None
            if saved and saved["post_first"]:
                item["differences"].append("local first-entry timing")
            if saved and saved["copy_description"]:
                item["differences"].append("local income description copy")
        except ValueError as exc:
            item["problem"] = str(exc)
    return sorted(rows, key=lambda r: r.get("definition", {}).get("priority", 2**63))


def preview(db, fields):
    account = chart.check(db, fields.get("account"), "bank", "card")
    direction = fields.get("direction")
    if direction not in ("in", "out"):
        raise ValueError("Select money in or money out.")
    line = dict(account=account, cents=1 if direction == "in" else -1,
                memo=required_text(fields, "description", TRANSACTION_DESCRIPTION_LIMIT),
                bank_text=fields.get("bank_text", ""))
    if not isinstance(line["bank_text"], str) or len(line["bank_text"]) > 500:
        raise ValueError("Use up to 500 characters of original bank text.")
    line["bank_text"] = line["bank_text"].strip()
    source = mapped(db)
    supported = [r["definition"] for r in source if "definition" in r]

    def evaluate(ordered):
        return [dict(summary=reason(rule), priority=rule["priority"], auto=bool(rule["auto"]))
                for rule in matches(ordered, line)]

    return dict(local=evaluate(rules(db)), original=evaluate(supported), source_count=len(source),
                skipped=[r["ref"] for r in source if "problem" in r])
