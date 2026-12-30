import sqlite3
from contextlib import closing

import openbooks
from test_openbooks import LocalServer


def accounts():
    return [dict(id="account:" + name, name=name, code=name, section=section, active=True)
            for name, section in (("Checking", "bank"), ("Savings", "bank"), ("Interest", "income"),
                                  ("Owner equity", "equity"))]


def rule(**fields):
    base = dict(id="rule:credit", name="Interest credit", account="account:Checking", direction="in",
                field="description", operator="contains", pattern="earned", priority=10, enabled=True,
                kind="income", destination="account:Interest", auto=True, memo="Monthly")
    return dict(base, **fields)


class EvidenceTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def post(self, path, body, status=200):
        return self.api("POST", body, status=status, path="/api/" + path)

    def save(self, items):
        body = dict(source="Example", records=items)
        result = self.post("history/preview", body)
        self.assertTrue(result["ready"], result["items"])
        return self.post("history/save?token=" + result["token"], body)

    def preview(self, **fields):
        return self.post("rules/preview", dict(dict(account="Checking", description="Interest earned",
                                                     direction="in", bank_text=""), **fields))

    def test_copying_an_income_description_is_a_local_rule_choice(self):
        self.save(accounts() + [rule()])
        original, = self.get("rules")["source_rules"]
        self.assertNotIn("copy_description", original["definition"])
        self.post("rules/configure", dict(original["definition"], copy_description=True))
        compared, = self.get("rules")["source_rules"]
        self.assertEqual(compared["differences"], ["local income description copy"])
        result = self.preview()
        self.assertIn("Copy bank description", result["local"][0]["summary"])
        self.assertNotIn("Copy bank description", result["original"][0]["summary"])

    def test_first_entry_timing_stays_local_when_comparing_an_automatic_transfer_rule(self):
        self.save(accounts() + [rule(kind="transfer", name="Move", pattern="Sweep", direction="out",
                                     destination="account:Savings")])
        original, = self.get("rules")["source_rules"]
        self.assertNotIn("post_first", original["definition"])
        self.post("rules/configure", dict(original["definition"], auto=True, post_first=True))
        compared, = self.get("rules")["source_rules"]
        self.assertEqual(compared["differences"], ["local first-entry timing"])
        result = self.preview(direction="out", description="Sweep")
        self.assertIn("Post on first entry", result["local"][0]["summary"])
        self.assertNotIn("Post on first entry", result["original"][0]["summary"])
        self.assertFalse(self.get("bank")["lines"])

    def test_rule_comparison_uses_stable_codes_and_never_posts(self):
        rows = [rule(), rule(id="rule:early", name="First", pattern="interest", priority=1, auto=False),
                rule(id="rule:off", name="Disabled", priority=2, enabled=False),
                rule(id="rule:move", name="Sweep", priority=20, kind="transfer", destination="account:Savings",
                     pattern="move", direction="out", field="bank_text"),
                rule(id="rule:owner", name="Distribution", priority=30, kind="owner",
                     destination="account:Owner equity", pattern="transfer", direction="out")]
        self.save(accounts() + rows)
        self.assertEqual(self.get("rules")["ordered"], [])
        mapped = self.get("rules")["source_rules"]
        for r in mapped:
            self.post("rules/configure", dict(r["definition"], auto=False))
        self.assertEqual(self.get("rules")["source_rules"][2]["differences"], ["auto"])
        before = self.get("activity")["events"]
        for _ in range(2):
            result = self.preview()
            self.assertEqual([r["priority"] for r in result["original"]], [1, 10])
            self.assertEqual([r["priority"] for r in result["local"]], [1, 10])
            self.assertFalse(result["local"][1]["auto"])
            self.assertTrue(result["original"][1]["auto"])
        self.assertFalse(self.preview(direction="out")["local"])
        self.assertFalse(self.preview(account="Savings")["original"])
        self.assertFalse(self.preview(description="move", direction="out")["original"])
        move = self.preview(direction="out", bank_text="MOVE TO SAVINGS")
        self.assertIn("transfer · Savings", move["original"][0]["summary"])
        owner = self.preview(direction="out", description="Transfer")
        self.assertIn("owner · Owner equity", owner["local"][0]["summary"])
        self.assertEqual(self.get("activity")["events"], before)
        self.assertEqual(self.get("bank")["lines"], [])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for table in ("postings", "arrivals", "journal", "bank_decisions"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_unsupported_ambiguous_and_unmapped_rules_are_flagged(self):
        accts = accounts()
        del accts[1]["code"]
        self.save(accts + [rule(conditions=["another condition"]),
                           rule(id="rule:b", name="B", priority=30, account="account:Savings"),
                           rule(id="rule:c", name="C", priority=40),
                           rule(id="rule:d", name="D", priority=40)])
        items = self.get("rules")["source_rules"]
        self.assertTrue(all("problem" in r and "definition" not in r for r in items))
        self.assertEqual(set(self.preview()["skipped"]), {"rule:credit", "rule:b", "rule:c", "rule:d"})
        self.assertEqual(self.preview()["original"], [])
        self.post("rules/preview", dict(account="Checking", direction="in", description=""), 400)

    def test_explicit_coverage_gaps_overlap_query_without_inventing_activity(self):
        gap = dict(id="activity:gap", start="2023-12-30", date="2024-01-05", status="unavailable",
                   reason="Source history unavailable")
        event = dict(id="activity:1", date="2024-01-12", time="2024-01-12T12:00:00Z", action="Review",
                     links=["account:Checking"])
        items = [gap, event, accounts()[0]]
        self.save(items)
        self.assertEqual(self.save(items)["counts"], {"unchanged": 3})
        result = self.get("activity?from=2024-01-01&to=2024-01-31")
        self.assertFalse(result["events"])
        self.assertEqual(result["source"]["unknown"], 1)
        self.assertEqual(result["source"]["recorded"], 1)
        self.assertEqual(result["source"]["gaps"][0]["start"], "2023-12-30")
        self.assertEqual(self.get("activity?from=2024-01-06")["source"]["gaps"], [])
        self.assertEqual(self.get("activity?to=2023-12-30")["source"]["recorded"], 0)
        self.assertFalse(self.post("history/compare", dict(source="Example", records=items))["agrees"])
        for bad in (dict(gap, actor="Ghost"), dict(gap, start="2024-01-08")):
            self.assertFalse(self.post("history/preview", dict(source="Example", records=[bad]))["ready"])
