import json
import sqlite3
from contextlib import closing

import feed
import openbooks
from test_openbooks import LocalServer


class ParityTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def post(self, path, status=200, **fields):
        return self.api("POST", fields, status=status, path="/api/" + path)

    def upload(self, rows, account="Checking", status=200):
        return self.post("bank/import", status, account=account, csv="date,description,amount,id\n" + rows)

    def test_opening_advance_keeps_receipt_and_application_dates_on_restore(self):
        opening = dict(day="2024-02-29", csv="account,balance,statement\nChecking,125,100\nOwner equity,-125,",
                       carry="account,reference,amount\nChecking,advance,25")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        invoice = dict(reference="X-40", customer="Fir", amount="90", issued_on="2024-02-03", due="2024-02-15")
        header = "date,amount,reference,applied_on\n"
        for fields in ("date,amount\n2024-01-29,25", header + "2024-01-29,25,,",
                       header + "2024-01-29,25,,2024-02-02", header + "2024-02-12,25,,2024-02-11",
                       header + "2024-01-29,25,,2024-03-01", header + "2024-01-29,25,,2024-02-30"):
            self.post("books/invoice", 400, **invoice, history=fields)
        payment = header + "2024-01-29,25,advance,2024-02-07"
        self.post("books/invoice", **invoice, history=payment)
        self.post("books/invoice", 400, **dict(invoice, reference="X-41"), history=payment)
        restored = self.server.db_path.with_name("advance.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(restored)) as db:
            source.backup(db)
        self.server.db_path = restored
        openbooks.initialize(restored)
        inv, = self.get("invoices")["invoices"]
        prior, = inv["earlier"]
        self.assertEqual((prior["day"], prior["applied_on"], inv["balance"]), ("2024-01-29", "2024-02-07", 6500))

        def aging(end):
            rows = self.get("books?start=2024-01-01&end=" + end)["aging"]
            return sorted((r["cents"], r["group"], r.get("received_on")) for r in rows)

        credit = (-2500, "1–30", "2024-01-29")
        self.assertEqual(aging("2024-01-28"), [])
        self.assertEqual(aging("2024-01-29"), [(-2500, "Current", "2024-01-29")])
        self.assertEqual(aging("2024-01-31"), [credit])
        self.assertEqual(aging("2024-02-03"), [credit, (9000, "Current", None)])
        self.assertEqual(aging("2024-02-07"), [(6500, "Current", None)])
        self.upload("2024-03-01,Collection,25,arrival")
        self.post("bank/decide", id=1, kind="carry", ref="advance")
        self.post("invoices/pay", invoice_id=inv["id"], paid_on="2024-03-03", amount="65", expected_balance=6500)
        self.assertEqual(aging("2024-03-03"), [])
        self.assertEqual(aging("2024-01-31"), [credit])
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute("SELECT sum(cents) FROM postings WHERE account='Services'").fetchone()[0], -6500)

    def test_opening_credits_age_independently_until_each_is_applied(self):
        opening = dict(day="2024-03-31", csv="account,balance,statement\nChecking,100,100\nOwner equity,-100,")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        self.post("books/invoice", customer="Pine", reference="F1", amount="100", issued_on="2024-03-01",
                  history="\ufeffdate,amount,reference,applied_on\n2024-01-01,20,,2024-03-01\n2024-03-01,15,,2024-03-31")

        def rows(end):
            result = self.get("books?start=2024-01-01&end=" + end)["aging"]
            return sorted((r["cents"], r["group"]) for r in result)

        self.assertEqual(rows("2024-02-29"), [(-2000, "31–60")])
        self.assertEqual(rows("2024-03-01"), [(-1500, "Current"), (8000, "Missing due date")])
        self.assertEqual(rows("2024-03-31"), [(6500, "Missing due date")])

    def test_payment_crossing_opening_and_reopen_survive_restore(self):
        opening = dict(day="2024-01-31", csv="account,balance,statement\nChecking,160,100\nOwner equity,-160,",
                       carry="account,reference,amount\nChecking,incoming,60")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        invoice = dict(reference="F1", customer="Pine", amount="100", issued_on="2024-01-10", income="Interest")
        payment = "date,amount,reference\n2024-01-31,60,"
        self.post("books/invoice", 400, history=payment + "unknown", **invoice)
        self.post("books/invoice", 400, history=payment.replace(",60,", ",30,") + "incoming", **invoice)
        self.post("books/invoice", history=payment + "incoming", **invoice)
        self.post("books/invoice", 400, history=payment + "incoming", **dict(invoice, reference="F2"))
        self.upload("2024-02-01,Collection,60,paid")
        self.assertEqual(self.get("bank?id=1")["carry"][0]["invoice_ref"], "F1")
        self.post("bank/decide", id=1, kind="carry", ref="incoming")
        self.post("invoices/pay", invoice_id=1, paid_on="2024-02-05", amount="40", expected_balance=4000)
        close = dict(account="Checking", opening="100", closing="160", ended_on="2024-02-29", entries=[1])
        self.post("reconcile/finish", **close)
        self.post("bank/undo", 400, decision_id=1)
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", decision_id=1)
        self.assertIsNone(self.get("invoices")["invoices"][0]["earlier"][0]["line"])
        self.post("bank/decide", id=1, kind="carry", ref="incoming")
        self.post("reconcile/finish", **close)
        restored = self.server.db_path.with_name("copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(restored)) as db:
            source.backup(db)
            self.assertEqual(db.execute("SELECT sum(cents) FROM postings WHERE account='Interest'").fetchone()[0], -4000)
        self.server.db_path = restored
        openbooks.initialize(restored)
        sessions = self.get("reconcile")
        self.assertEqual(sessions["retired"][0]["lines"][0]["source_key"], "id:paid")
        self.assertEqual(sessions["history"][0]["id"], 2)
        result = self.get("invoices")["invoices"][0]
        self.assertEqual((result["balance"], result["earlier"][0]["statement_id"]), (0, 2))
        audit = self.get("activity?entity=statements&action=delete")["events"]
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["before_data"]["closing"], 16000)

    def rule(self, status=200, **changes):
        fields = dict(name="Interest", priority=10, account="Checking", direction="in", field="description",
                      operator="contains", pattern="interest", kind="income", destination="Interest",
                      enabled=True, auto=True)
        return self.post("rules/configure", status, **dict(fields, **changes))

    def test_blank_credit_needs_review_even_with_a_matching_automatic_rule_or_transfer(self):
        self.rule(field="bank_text")
        self.rule(name="Move", priority=20, direction="out", pattern="sweep", kind="transfer", destination="Savings")
        self.post("bank/import", account="Checking",
                  csv="date,description,amount,id,bank_text\n2024-02-01,,18.75,r1,Interest credit")
        self.upload("2024-02-02,Sweep,-20,t1")
        self.upload("2024-02-02,,20,t2", "Savings")
        lines = self.get("bank")["lines"]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(not line["kind"] for line in lines))
        self.assertIn("without a description", next(r for r in lines if r["bank_text"])["hold"])
        self.assertFalse(self.get("books?start=2024-02-01&end=2024-02-29")["entries"])

    def test_blank_debit_stays_pending_even_with_a_raw_text_rule_and_later_transfer(self):
        self.rule(name="Owner", direction="out", field="bank_text", pattern="Owner",
                  kind="owner", destination="Owner equity")
        self.rule(name="Sweep", priority=20, direction="in", account="Savings", pattern="Sweep",
                  kind="transfer", destination="Checking")
        self.post("bank/import", account="Checking",
                  csv="date,description,amount,id,bank_text\n2024-02-01,,-15,d1,Owner draw\n2024-02-02,,-25,d2,Vendor")
        self.upload("2024-02-02,Sweep,25,t1", "Savings")
        lines = self.get("bank")["lines"]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(not line["kind"] for line in lines))
        self.assertIn("debit without a description", next(r for r in lines if r["bank_text"] == "Owner draw")["hold"])
        self.assertFalse(self.get("books?start=2024-02-01&end=2024-02-29")["entries"])

    def test_automatic_rules_transfer_retry_lock_and_undo(self):
        self.rule()
        self.rule(name="Move", priority=20, direction="out", kind="transfer", destination="Savings",
                  pattern="sweep", field="bank_text", memo="Monthly")
        self.upload("2024-01-01,Interest credit,6,i")
        self.post("bank/import", account="Checking",
                  csv="date,description,amount,id,bank_text\n2024-01-31,Moving,-40,m,SWEEP 31")
        self.assertFalse(self.get("bank")["lines"][0]["kind"])
        self.upload("2024-02-01,Incoming,40,s", "Savings")
        openbooks.initialize(self.server.db_path)
        self.upload("2024-01-01,Interest credit,6,i")
        self.upload("2024-02-01,Incoming,40,s", "Savings")
        a, b, c = self.get("bank")["lines"]
        self.assertEqual((a["decision_id"], b["decision_id"], c["kind"]), (2, 2, "income"))
        self.assertIn("Monthly", a["automatic"])
        self.assertEqual(self.get("books?start=2024-01-01&end=2024-02-29")["financials"]["income"], 600)
        close = dict(account="Checking", opening="0", closing="-34", ended_on="2024-01-31", entries=[1, 2])
        self.post("reconcile/finish", **close)
        self.post("bank/undo", 400, decision_id=2)
        self.upload("2024-01-08,Interest,1,late")
        self.assertIsNone(next(r for r in self.get("bank")["lines"] if r["id"] == 4)["kind"])
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", decision_id=2)
        self.upload("2024-02-01,Incoming,40,s", "Savings")
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.assertEqual(len(self.get("activity?entity=rule_decisions&action=insert")["events"]), 2)
        self.assertEqual(self.get("activity?entity=rule_decisions&action=delete")["events"][0]["actor"], "Manual")

    def test_overlapping_disabled_and_suggest_only_rules(self):
        self.rule(400, operator="regex")
        self.rule(400, conditions=["unrecognized second condition"])
        self.rule()
        self.rule(priority=1, name="First", pattern="credit")
        self.rule(priority=2, name="Off", pattern="bank", enabled=False)
        self.rule(priority=3, name="Owner", pattern="move", kind="owner", destination="Owner equity", auto=False)
        self.upload("2024-01-01,Interest Credit,6,i\n2024-01-02,Bank,1,b\n2024-01-03,Move,10,m")
        self.upload("2024-01-04,Interest,-6,d")
        self.upload("2024-01-05,Interest,6,x", "Savings")
        x, d, owner, off, first = self.get("bank")["lines"]
        self.assertTrue(first["proposal"].startswith("First"))
        self.assertIn("Owner equity", owner["proposal"])
        self.assertFalse(any(r.get("proposal") for r in (off, d, x)))
        self.assertFalse(any(r["kind"] for r in (first, owner, off, d, x)))
        self.rule(id=4, revision=1, priority=3, name="Owner", pattern="move", kind="owner", destination="Owner equity")
        self.upload("2024-01-03,Move,10,m")
        self.assertFalse(any(r["kind"] for r in self.get("bank")["lines"]))

    def test_feed_failure_recovery_overlap_and_gap(self):
        path = self.server.db_path
        file = path.with_suffix(".json")

        def poll(start, end, rows=None):
            file.write_text(json.dumps(dict(start=start, end=end,
                                          csv="date,description,amount,id\n" + rows if rows else None)))
            feed.poll(path, "Checking", file)
            return self.get("bank")["feeds"][0]

        first = "2024-01-01,Kit,-25,a"
        poll("2024-01-01", "2024-01-01", first)
        self.post("bank/decide", id=1, kind="owner", account="Owner equity")
        self.post("reconcile/finish", account="Checking", opening="100", closing="75",
                  ended_on="2024-01-01", entries=[1])
        self.assertEqual(self.upload(first)["added"], 0)
        missing = file.with_suffix(".absent")
        feed.poll(path, "Checking", missing)
        self.assertTrue(self.get("bank")["feeds"][0]["error"])
        both = first + "\n2024-01-01,Kit,-25,b"
        self.assertTrue(poll("2024-01-01", "2024-01-01", both)["recovered"])
        self.assertEqual(poll("2024-01-05", "2024-01-05")["gaps"], [["2024-01-02", "2024-01-04"]])
        self.assertTrue(poll("2024-01-01", "2024-01-05", "2024-01-01,A,-5,c\n" + first.replace("25", "26"))["error"])
        self.assertFalse(poll("2024-01-01", "2024-01-05", both)["gaps"])
        old, new = sorted(self.get("bank")["lines"], key=lambda r: r["id"])
        self.assertEqual((new["kind"], old["locked"]), (None, 1))

    def test_local_source_sections_and_mapping_replay(self):
        header = "code,name,type,parent,active,source_id,section\n"
        rows = header + ("fee,Fees,expense,,yes,F,expense\nextra,Other fees,expense,,yes,X,other_expense\n"
                         "yield,Interest,income,,yes,I,other_income")

        def apply(csv):
            token = self.post("books/preview", csv=csv)["token"]
            self.post("books/chart", csv=csv, token=token)

        apply(rows)
        apply(rows)
        self.assertFalse(self.get("activity?entity=chart&action=update")["events"])
        self.assertTrue(self.post("books/preview", csv=rows.replace(",X,", ",F,"))["errors"])
        self.assertTrue(self.post("books/preview", csv=rows.replace(",I,", ",changed,"))["errors"])
        self.upload("2024-01-01,Service,120,a\n2024-01-02,Bank,4,b\n2024-01-03,Tools,-30,c\n"
                    "2024-01-04,Workshop,-5,d\n2025-01-01,Credit,2,e")
        self.post("bank/decide", id=1, kind="income", account="Services")
        self.post("bank/decide", id=2, kind="income", account="yield")
        for i, code in [(3, "fee"), (4, "extra")]:
            self.post("bank/decide", id=i, kind="create", category=code, payee=code)
        self.post("bank/decide", id=5, kind="refund", account="fee")

        def report(start="2024-01-01", end="2024-12-31"):
            return self.get("books?start=" + start + "&end=" + end)["financials"]

        self.assertEqual(report()["sections"], dict(income=12000, other_income=400, expense=3000,
                                                     other_expense=500, operating=9000))
        self.assertEqual(report()["profit"], 8900)
        apply(rows.replace("X,other_expense", "X,expense"))
        self.assertEqual(report()["profit"], 8900)
        self.assertEqual(report()["sections"]["expense"], 3500)
        self.assertEqual(report()["sections"]["other_expense"], 0)
        apply(rows.replace("Other fees,expense,,yes", "Former fees,expense,,no"))
        self.assertEqual(report()["sections"]["other_expense"], 500)
        self.assertEqual(report("2025-01-01", "2025-01-10")["expense"], -200)
        self.assertEqual(len(self.get("activity?entity=chart&action=update")["events"]), 2)

    def test_transfer_reverse_order_missing_id_and_match_conflicts(self):
        self.rule(name="To savings", direction="out", kind="transfer", pattern="move", destination="Savings")
        self.upload("2024-01-10,Credit,40,a", "Savings")
        self.upload("2024-01-09,Move,-40,b")
        self.assertTrue(all(r["kind"] == "transfer" for r in self.get("bank")["lines"]))
        self.upload("2024-02-01,Move,-50,c")
        self.upload("2024-02-01,Credit,50,d\n2024-02-02,Credit,50,e", "Savings")
        self.post("bank/import", account="Checking", csv="date,description,amount\n2024-03-01,Move,-60")
        self.upload("2024-03-01,Credit,60,f", "Savings")
        self.api("POST", dict(paid_on="2024-04-01", payee="Sample", amount="70", category="Software"), status=201)
        self.upload("2024-04-01,Move,-70,g")
        self.upload("2024-04-01,Credit,70,h", "Savings")
        self.assertEqual(sum(1 for r in self.get("bank")["lines"] if r["kind"]), 2)
        self.assertEqual(len(self.get("activity?entity=rule_decisions")["events"]), 1)
