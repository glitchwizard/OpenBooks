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

    def credit_opening(self):
        opening = dict(day="2024-01-31", csv="account,balance,statement\nChecking,85,85\nOwner equity,-85,")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        return dict(customer="Fir", reference="PM-8", paid_on="2024-01-29", amount="25",
                    account="Unapplied cash payment income")

    def test_bring_forward_unused_credit_without_receiving_it_again(self):
        fields = self.credit_opening()
        january = "books?start=2024-01-01&end=2024-01-31"
        original = self.get(january)["entries"]
        self.post("books/credit", **fields)
        self.assertFalse(self.get("books?start=2024-01-01&end=2024-01-28")["aging"])
        self.assertFalse(self.get("invoices")["invoices"])
        self.post("invoices/time", customer="Fir", description="Design", worked_on="2024-02-01",
                  minutes=60, rate="40")
        self.post("invoices/issue", customer="Fir", entries=[1], issued_on="2024-02-03", expected_cents=4000)
        request = dict(opening_credit_id=1, invoice_id=1, expected_credit=2500, expected_balance=4000,
                       applied_on="2024-02-03", amount="10")
        self.post("invoices/apply-credit", 400, **dict(request, applied_on="2024-02-02"))
        self.post("invoices/apply-credit", **request)
        self.post("invoices/apply-credit", 400, **request)
        self.post("invoices/remove-credit", 400, id=1)
        self.post("invoices/void", 400, id=1)
        self.post("invoices/apply-credit", **dict(request, expected_credit=1500, expected_balance=3000,
                                                   applied_on="2024-02-06", amount="15"))
        self.upload("2024-02-01,Fir,25,other")
        self.assertFalse(self.get("bank?id=1&near=1")["payment"])
        self.post("bank/decide", 400, id=1, kind="payment", target=1, near=True)
        restored = self.server.db_path.with_name("prior-credit.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(restored)) as db:
            source.backup(db)
        self.server.db_path = restored
        openbooks.initialize(restored)
        self.assertEqual(self.get(january)["entries"], original)
        credit, = self.get(january)["aging"]
        self.assertEqual((credit["customer"], credit["reference"], credit["received_on"], credit["cents"]),
                         ("Fir", "PM-8", "2024-01-29", -2500))
        partial = self.get("books?start=2024-02-01&end=2024-02-05")
        self.assertEqual(sorted(r["cents"] for r in partial["aging"]), [-1500, 3000])
        self.assertEqual({r["account"]: r["cents"] for r in partial["entries"]},
                         {"Services": -1000, fields["account"]: 1000})
        final = self.get("books?start=2024-02-01&end=2024-02-28")
        self.assertEqual(final["financials"]["income"], 0)
        self.assertEqual([r["cents"] for r in final["aging"]], [1500])
        view = self.get("invoices")
        self.assertEqual(view["received"], 0)
        self.assertEqual(view["credits"][0]["remaining"], 0)
        self.assertEqual([p["opening_ref"] for p in view["invoices"][0]["payments"]], ["PM-8", "PM-8"])
        self.post("invoices/unapply-credit", id=2, opening_credit_id=1)
        self.post("invoices/unapply-credit", 400, id=2, opening_credit_id=1)
        self.assertEqual(self.get("invoices")["credits"][0]["remaining"], 1500)
        self.post("invoices/unapply-credit", id=1, opening_credit_id=1)
        self.post("invoices/remove-credit", id=1)
        self.assertEqual(self.get("invoices")["credits"], [])
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 4000)
        self.assertEqual(self.get(january)["entries"], original)

    def test_prior_credit_identity_and_dates_are_separate_from_current_payments(self):
        self.post("books/credit", 400, customer="Fir", reference="PM-8", paid_on="2024-01-29",
                  amount="25", account="Services")
        fields = self.credit_opening()
        for change in (dict(customer=" "), dict(reference=" "), dict(amount="0"), dict(account="Checking"),
                       dict(paid_on="2024-01-32"), dict(paid_on="2024-02-01")):
            self.post("books/credit", 400, **dict(fields, **change))
        self.post("books/credit", **fields)
        self.post("books/credit", 400, **fields)
        self.post("books/credit", 400, **dict(fields, reference=" PM-8 ", amount="30"))
        for name in ("Fir", "Oak"):
            self.post("books/invoice", reference=name, customer=name, issued_on="2024-01-20", amount="40")
        self.post("invoices/pay", paid_on="2024-02-01", amount="20", credit=dict(amount="10", account="Services"),
                  allocations=[dict(invoice_id=1, expected_balance=4000, amount="10")])
        prior = dict(opening_credit_id=1, invoice_id=1, amount="15", expected_credit=2500,
                     expected_balance=3000, applied_on="2024-02-01")
        for change in (dict(payment_id=1), dict(invoice_id=2, expected_balance=4000), dict(opening_credit_id=True),
                       dict(amount="25.01"), dict(applied_on="2024-01-31")):
            self.post("invoices/apply-credit", 400, **dict(prior, **change))
        self.post("invoices/apply-credit", **prior)
        self.post("invoices/apply-credit", payment_id=1, invoice_id=1, expected_credit=1000, expected_balance=1500,
                  amount="10", applied_on="2024-02-03")
        self.post("invoices/unapply-credit", 400, id=1, opening_credit_id=2)
        self.post("invoices/unapply-credit", id=1, opening_credit_id=1)
        view = self.get("invoices")
        self.assertEqual(view["received"], 2000)
        self.assertEqual(sorted(c["remaining"] for c in view["credits"]), [0, 2500])
        self.post("invoices/remove-credit", id=1)
        self.post("books/credit", **fields)
        self.post("invoices/remove-credit", 400, id=1)
        self.assertEqual(self.get("invoices")["received"], 2000)

    def test_two_opening_credits_with_equal_amounts_retain_their_references(self):
        fields = self.credit_opening()
        self.post("books/credit", **fields)
        self.post("books/credit", **dict(fields, reference="PM-9", account="Services"))
        self.post("books/invoice", reference="I", customer="Fir", issued_on="2024-01-20", amount="40")
        self.post("invoices/apply-credit", opening_credit_id=2, invoice_id=1, amount="25",
                  expected_balance=4000, expected_credit=2500, applied_on="2024-02-01")
        report = self.get("books?start=2024-02-01&end=2024-02-02")
        self.assertEqual(report["entries"], [])
        self.assertEqual({r["reference"]: r["cents"] for r in report["aging"]}, {"PM-8": -2500, "I": 1500})
        applied, = self.get("invoices")["invoices"][0]["payments"]
        self.assertEqual(applied["opening_ref"], "PM-9")
        self.post("invoices/unapply-credit", 400, id=applied["application_id"], opening_credit_id=1)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 1500)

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

    def test_working_and_opening_invoice_references_cannot_collide(self):
        opening = dict(day="2024-01-31", csv="account,balance,statement\nChecking,100,100\nOwner equity,-100,")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        prior = dict(customer="Pine", amount="40", issued_on="2024-01-10")
        self.post("books/invoice", reference="P-1", **prior)
        self.post("invoices/time", customer="Pine", worked_on="2024-02-01", description="Work", minutes=60, rate="40")
        issue = dict(customer="Pine", issued_on="2024-02-02", entries=[1], expected_cents=4000)
        self.post("invoices/issue", 400, reference="P-1", **issue)
        self.post("invoices/issue", reference="P-2", **issue)
        self.post("books/invoice", 400, reference="P-2", **prior)
        self.assertEqual({i["reference"] for i in self.get("invoices")["invoices"]}, {"P-1", "P-2"})

    def test_reopened_entries_follow_bank_rows_through_equal_closes_and_restore(self):
        rows = ("2024-01-10,Sweep,-20,A\n2024-01-10,Sweep,-20,B\n"
                "2024-01-15,Return,20,C\n2024-01-16,Reserve,-20,D")
        self.upload(rows)
        for n in range(1, 5):
            self.post("bank/decide", id=n, kind="record_transfer", account="Savings")
        jan = dict(account="Checking", ended_on="2024-01-31", opening="100")
        self.post("reconcile/finish", **jan, closing="60", entries=[1, 2, 3, 4])
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", decision_id=2)
        self.post("reconcile/finish", **jan, closing="80", entries=[1], note="Keep row two pending")
        self.post("reconcile/finish", account="Checking", ended_on="2024-02-29",
                  opening="80", closing="100", entries=[3], note="Review later")

        def read():
            original = self.get("reconcile")["retired"][-1]
            self.assertEqual((original["id"], original["closing"]), (1, 6000))
            return [line["follow_up"] for line in original["lines"]]

        same = dict(id=2, ended_on="2024-01-31")
        later = dict(id=3, ended_on="2024-02-29")
        expected = [dict(state="cleared", next=same, current=same),
                    dict(state="pending", next=None, current=None),
                    dict(state="cleared", next=later, current=later),
                    dict(state="outstanding", next=None, current=None)]
        self.assertEqual(read(), expected)
        self.post("bank/undo", 400, decision_id=3)
        self.post("reconcile/reopen", account="Checking", id=3)
        expected[2] = dict(state="outstanding", next=later, current=None)
        self.assertEqual(read(), expected)
        self.post("reconcile/finish", account="Checking", ended_on="2024-03-31",
                  opening="80", closing="100", entries=[3], note="Still reviewing")
        current = dict(id=4, ended_on="2024-03-31")
        expected[2] = dict(state="cleared", next=later, current=current)
        restored = self.server.db_path.with_name("recleared.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(restored)) as backup:
            before = list(db.iterdump())
            db.backup(backup)
        self.server.db_path = restored
        openbooks.initialize(restored)
        self.assertEqual(read(), expected)
        self.assertEqual(self.get("reconcile")["retired"][0]["lines"][0]["follow_up"],
                         dict(state="cleared", next=current, current=current))
        with closing(sqlite3.connect(restored)) as db:
            self.assertCountEqual(list(db.iterdump()), before)
        self.assertEqual(self.upload(rows)["added"], 0)
        self.assertEqual(read(), expected)
        self.post("bank/undo", 400, decision_id=3)

    def test_reopened_card_uses_its_own_rows_and_leaves_uncertain_links_unverified(self):
        chart = "code,name,type,parent,active\ncard1,Studio card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        close = dict(ended_on="2024-03-31", opening="0", closing="-20")
        for n, account in enumerate(["Checking", "card1"], 1):
            self.upload("2024-02-29,Materials,-20,A", account)
            self.post("bank/decide", id=n, kind="create", category="Other", payee="Shop")
            self.post("reconcile/finish", account=account, entries=[n], **close)
        self.post("reconcile/reopen", account="card1", id=2)

        def row():
            return self.get("reconcile?account=card1")["retired"][0]["lines"][0]

        self.assertEqual(row()["follow_up"], dict(state="outstanding", next=None, current=None))
        self.post("reconcile/finish", account="card1", entries=[2], **close)
        self.assertEqual(row()["follow_up"]["current"]["id"], 3)
        self.assertEqual(row()["cents"], -2000)
        self.assertEqual(self.get("reconcile")["retired"], [])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            original = json.loads(db.execute("SELECT snapshot FROM retired_statements").fetchone()[0])
            for change in [dict(source_key="id:B"), dict(id=1), dict(cents=2000), dict(posted_on="2024-03-01")]:
                bad = dict(original, lines=[dict(original["lines"][0], **change)])
                db.execute("UPDATE retired_statements SET snapshot=?", (json.dumps(bad),))
                db.commit()
                self.assertEqual(row()["follow_up"], dict(state="unverified", next=None, current=None))
            db.execute("UPDATE retired_statements SET snapshot=?", (json.dumps(original),))
            db.commit()
        self.post("reconcile/reopen", account="card1", id=3)
        self.post("reconcile/finish", account="card1", entries=[2], **close)
        with closing(sqlite3.connect(self.server.db_path)) as db:
            duplicate = json.loads(db.execute("SELECT snapshot FROM retired_statements WHERE id=3").fetchone()[0])
            duplicate["lines"] *= 2
            db.execute("UPDATE retired_statements SET snapshot=? WHERE id=3", (json.dumps(duplicate),))
            db.commit()
        reports = self.get("reconcile?account=card1")["retired"]
        self.assertEqual([line["follow_up"]["state"] for r in reports for line in r["lines"]],
                         ["unverified"] * 3)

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

    def test_automatic_income_description_is_opt_in_and_follows_the_original_decision(self):
        def rows():
            return {r["imported_id"]: r for r in self.get("bank")["lines"]}

        self.rule()
        self.upload("2024-01-01,First interest,8,old")
        self.rule(id=1, revision=1, copy_description=True, memo="Rule note")
        batch = "date,description,amount,id,bank_text\n2024-01-02,Studio interest,14,new,Raw deposit"
        self.post("bank/import", account="Checking", csv=batch)
        before = rows()
        self.assertEqual(before["old"]["income_description"], "")
        new = before["new"]
        self.assertIn("Rule note", new["automatic"])
        self.assertEqual((new["memo"], new["bank_text"], new["income_description"]),
                         ("Studio interest", "Raw deposit", "Studio interest"))
        openbooks.initialize(self.server.db_path)
        saved, = self.get("rules")["ordered"]
        self.assertTrue(saved["copy_description"])
        self.rule(id=1, revision=2, copy_description=False)
        self.post("bank/import", account="Checking", csv=batch)
        self.assertEqual(rows(), before)
        self.upload("2024-01-03,Later interest,7,later")
        self.assertEqual(rows()["later"]["income_description"], "")
        self.post("bank/undo", decision_id=new["decision_id"])
        self.post("bank/decide", id=new["id"], kind="income", account="Interest", description="Reviewed")
        corrected = rows()["new"]
        self.assertEqual(corrected["income_description"], "Reviewed")
        self.assertFalse(corrected["automatic"])
        books = self.get("books?start=2024-01-01&end=2024-01-31")
        self.assertEqual(books["financials"]["income"], 2900)
        self.assertEqual([r["income_description"] for r in books["entries"] if r["income_description"]],
                         ["Reviewed", "Reviewed"])

    def test_deposit_memo_is_independent_of_rule_input_and_income_line_after_restore(self):
        self.rule(copy_description=True)
        self.upload("2024-01-01,Studio interest,9,legacy")
        batch = ("date,description,amount,id,bank_text,deposit_memo\n"
                 "2024-01-02,Studio interest,12,auto,Narrative 2,\n"
                 "2024-01-03,Studio rental,17,manual,Narrative 3,Separate note")
        self.post("bank/import", account="Checking", csv=batch)
        rows = {r["imported_id"]: r for r in self.get("bank")["lines"]}
        self.assertTrue(rows["auto"]["automatic"])
        self.assertIsNone(rows["legacy"]["deposit_memo"])
        self.assertEqual(rows["auto"]["deposit_memo"], "")
        self.assertEqual(rows["manual"]["deposit_memo"], "Separate note")
        self.post("bank/decide", id=rows["manual"]["id"], kind="income", account="Interest",
                  description="Backdrop")
        path = "books?start=2024-01-01&end=2024-01-31"
        saved = self.get(path)
        self.assertEqual(saved["financials"]["income"], 3800)
        self.assertEqual(len(saved["entries"]), 6)
        for key, expected in (("legacy", ("Studio interest", "Studio interest", None, "Studio interest")),
                              ("auto", ("", "Studio interest", "Narrative 2", "Studio interest")),
                              ("manual", ("Separate note", "Studio rental", "Narrative 3", "Backdrop"))):
            source = "Bank " + str(rows[key]["id"])
            self.assertEqual([(r["memo"], r["bank_description"], r["bank_text"], r["income_description"])
                              for r in saved["entries"] if r["source"] == source], [expected, expected])
        target = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(target)) as copy:
            db.backup(copy)
        self.server.db_path = target
        openbooks.initialize(target)
        self.assertEqual(self.post("bank/import", account="Checking", csv=batch)["skipped"], 2)
        self.assertEqual(self.get(path)["entries"], saved["entries"])
        self.post("bank/undo", decision_id=rows["auto"]["decision_id"])
        self.post("bank/decide", id=rows["auto"]["id"], kind="income", account="Interest", description="Revised")
        entries = self.get(path)["entries"]
        related = [r for r in entries if r["source"] == "Bank " + str(rows["auto"]["id"])]
        self.assertEqual(len(related), 6)
        self.assertTrue(all(r["memo"] == "" for r in related))
        self.assertEqual([r["income_description"] for r in related if r["income_description"]], ["Revised"] * 2)

    def test_deposit_memo_needs_stable_credit_and_conflicts_roll_back(self):
        header = "date,description,amount,id,deposit_memo\n"
        original = "2024-01-05,Rental,8,a,"
        self.post("bank/import", account="Checking", csv=header + original)
        for bad in ("2024-01-04,Rental,-7,b,Note", "2024-01-04,Rental,7,b," + "x" * 2001,
                    "2024-01-04,Rental,7,b,Note\n" + original + "Changed"):
            self.post("bank/import", 400, account="Checking", csv=header + bad)
        self.post("bank/import", 400, account="Checking",
                  csv="date,description,amount,deposit_memo\n2024-01-04,Rental,7,")
        self.upload("2024-01-05,Rental,8,a", status=400)
        line, = self.get("bank")["lines"]
        self.assertEqual((line["imported_id"], line["deposit_memo"]), ("a", ""))

    def test_feed_keeps_deposit_memo_out_of_other_postings_and_rule_inputs(self):
        self.rule(copy_description=True)
        path = self.server.db_path
        file = path.with_suffix(".json")
        data = ("date,description,amount,id,deposit_memo\n"
                "2024-01-04,Contribution,11,in,Interest\n2024-01-04,Draw,-6,out,")
        file.write_text(json.dumps(dict(start="2024-01-04", end="2024-01-04", csv=data)))
        feed.poll(path, "Checking", file)
        lines = self.get("bank")["lines"]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertFalse(line["kind"])
            self.post("bank/decide", id=line["id"], kind="owner", account="Owner equity")
        feed.poll(path, "Checking", file)
        entries = self.get("books?start=2024-01-01&end=2024-01-31")["entries"]
        self.assertCountEqual([r["memo"] for r in entries], ["Contribution", "Draw"] * 2)

    def test_copy_uses_full_bank_description_even_on_raw_text_match_and_respects_holds(self):
        self.rule(copy_description=True, field="bank_text")
        self.rule(name="Overlap", priority=20, pattern="Review")
        self.post("bank/import", account="Checking",
                  csv="date,description,amount,id,bank_text\n2024-01-01,Monthly credit,12,x,Interest 1\n"
                      "2024-01-02,,13,y,Interest 2\n2024-01-03,Review me,14,z,Interest 3")
        rows = {r["imported_id"]: r for r in self.get("bank")["lines"]}
        self.assertEqual(rows["x"]["income_description"], "Monthly credit")
        self.assertIn("without a description", rows["y"]["hold"])
        self.assertIn("overlapping", rows["z"]["hold"])
        self.assertTrue(all(not rows[k]["kind"] for k in ("y", "z")))
        self.post("bank/decide", id=rows["z"]["id"], kind="income", account="Interest",
                  description="Manual detail", bank_rule=dict(id=1, revision=1))
        manual = next(r for r in self.get("bank")["lines"] if r["imported_id"] == "z")
        self.assertEqual(manual["income_description"], "Manual detail")
        self.assertTrue(manual["confirmed_rule"])

    def test_only_automatic_income_rules_may_copy_a_description(self):
        for flag in (None, 1, 0, "yes"):
            self.rule(400, copy_description=flag)
        self.rule(400, copy_description=True, auto=False)
        self.rule(400, copy_description=True, kind="owner", destination="Owner equity")
        self.rule(400, copy_description=True, kind="transfer", destination="Savings")
        self.assertFalse(self.get("rules")["ordered"])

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

    def add_cards(self):
        csv = ("code,name,type,parent,active\ncard1,Studio card,card,,yes\ncard2,Travel card,card,,yes\n"
               "old,Closed card,card,,no\nprior,Old bank,bank,,no")
        self.post("books/chart", csv=csv, token=self.post("books/preview", csv=csv)["token"])

    def test_clearing_status_survives_finish_reopen_restore_and_reimport(self):
        self.add_cards()
        credits = "2024-06-01,June credit,32,a\n2024-06-02,Second credit,47,b"
        self.upload(credits, "card1")
        self.upload("2024-06-03,Bank debit,-15,c")
        for i in (1, 2, 3):
            self.post("bank/decide", id=i, kind="record_repayment", account="card1" if i == 3 else "Checking")
        path = "reconcile?account=card1"
        books = "books?start=2024-06-01&end=2024-06-30"
        entries = self.get(books)["entries"]
        self.post("reconcile/finish", account="card1", entries=[1], opening="-100", closing="-68", ended_on="2024-06-01")
        first, second, third = self.get(path)["lines"]
        self.assertEqual([r["clearing"] for r in (first, second, third)], ["Reconciled", "Unknown", "Uncleared"])
        self.assertNotIn("clearing_token", first)
        change = dict(account="card1", id=2, clearing="Cleared", token=second["clearing_token"])
        for bad in (dict(id=1), dict(id=True), dict(id="2"), dict(id=3), dict(account="Checking"),
                    dict(token=None), dict(clearing="Reconciled"), dict(clearing=[]), dict(statement_id=1)):
            self.post("reconcile/mark", 400, **dict(change, **bad))
        result = self.post("reconcile/mark", **change)
        self.post("reconcile/mark", 400, **change)
        current = self.get(path)["lines"][1]
        self.assertEqual((result["clearing"], result["clearing_token"]), ("Cleared", current["clearing_token"]))
        self.assertIsNone(current["statement_id"])
        self.assertEqual({v["id"]: v["clearing"] for v in self.get("bank")["lines"]},
                         {1: "Reconciled", 2: "Cleared", 3: "Unknown"})
        self.assertEqual(self.get(books)["entries"], entries)
        self.post("reconcile/finish", account="card1", entries=[2], opening="-68", closing="-21", ended_on="2024-06-02")
        self.post("reconcile/mark", 400, **dict(change, token=current["clearing_token"], clearing="Unknown"))
        self.post("bank/undo", 400, decision_id=2)
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.upload(credits, "card1")["skipped"], 2)
        self.assertEqual(self.get(path)["lines"][1]["clearing"], "Reconciled")
        self.post("reconcile/reopen", account="card1", id=2)
        view = self.get(path)
        self.assertEqual([r["clearing"] for r in view["lines"]], ["Reconciled", "Cleared", "Uncleared"])
        self.assertEqual(view["history"][0]["entries"], 1)
        self.assertEqual(view["retired"][0]["lines"][0]["id"], 2)
        self.post("reconcile/mark", **dict(change, token=view["lines"][1]["clearing_token"], clearing="Unknown"))
        self.assertEqual(self.get(path)["lines"][1]["clearing"], "Unknown")
        self.assertEqual(self.get(books)["entries"], entries)
        self.assertEqual([r["action"] for r in self.get("activity?entity=clearing_marks")["events"]], ["update", "insert"])

    def test_clearing_status_does_not_follow_a_paired_transfer_lock(self):
        self.upload("2024-02-04,Sweep,-20,out")
        self.upload("2024-02-04,Deposit,20,in", "Savings")
        self.post("bank/decide", id=1, kind="transfer", target=2)
        self.post("reconcile/finish", account="Checking", opening="0", closing="-20", entries=[1], ended_on="2024-02-29")
        path = "reconcile?account=Savings"
        row, = self.get(path)["lines"]
        self.assertEqual(row["clearing"], "Unknown")
        self.post("reconcile/mark", account="Savings", id=2, clearing="Cleared", token=row["clearing_token"])
        rows = {r["id"]: r for r in self.get("bank")["lines"]}
        self.assertEqual([rows[i]["locked"] for i in (1, 2)], [1, 1])
        self.assertEqual([rows[i]["clearing"] for i in (1, 2)], ["Reconciled", "Cleared"])
        self.post("bank/undo", 400, decision_id=1)
        self.post("reconcile/reopen", id=1, account="Checking")
        self.assertEqual(self.get("reconcile")["lines"][0]["clearing"], "Unknown")
        self.assertEqual(self.get(path)["lines"][0]["clearing"], "Cleared")

    def test_clearing_status_follows_each_manual_repayment_side_without_inventing_matches(self):
        self.add_cards()
        self.upload("2024-01-02,First,-10,a")
        self.upload("2024-01-03,Second,20,b", "card1")
        for n, account in [(1, "card1"), (2, "Checking")]:
            self.post("bank/decide", id=n, kind="record_repayment", account=account)
            before, = [r for r in self.get("reconcile?account=" + account)["lines"] if r.get("repayment_id")]
            self.assertEqual(before["clearing"], "Uncleared")
            self.post("reconcile/mark", account=account, id=before["id"], token=before["clearing_token"], clearing="Cleared")
        self.upload("2024-01-02,First credit,10,c", "card1")
        self.upload("2024-01-03,Second debit,-20,d")
        for n in (1, 2):
            self.post("bank/decide", id=n + 2, kind="match_transfer", target=n)
        self.assertEqual({r["id"]: r["clearing"] for r in self.get("bank")["lines"]},
                         {1: "Unknown", 2: "Unknown", 3: "Cleared", 4: "Cleared"})
        self.post("reconcile/finish", account="card1", opening="-10", closing="0", ended_on="2024-01-02",
                  entries=[], repayment_ids=[1])
        rows = {r["id"]: r for r in self.get("bank")["lines"]}
        self.assertEqual((rows[1]["clearing"], rows[3]["clearing"]), ("Unknown", "Reconciled"))
        self.post("reconcile/reopen", id=1, account="card1")
        self.post("bank/undo", decision_id=3)
        entry = self.get("reconcile?account=card1")["lines"][0]
        self.assertEqual((entry["bank_id"], entry["clearing"]), (None, "Cleared"))
        self.post("bank/undo", decision_id=1)
        self.assertFalse(any(r.get("repayment_id") for r in self.get("reconcile?account=card1")["lines"]))

    def test_equity_line_survives_restore_and_correction_without_relabeling_the_original(self):
        self.add_cards()
        csv = "date,description,amount,id,bank_text\n2024-06-05,Studio reversal,26,studio-26,Original bank text"
        self.post("bank/import", account="card1", csv=csv)
        credit = dict(id=1, kind="record_card_credit", account="Owner equity")
        first = 'Owner supplies return\nRef "A", 26'
        self.post("bank/decide", **credit, description=first)
        report = "books?start=2024-06-01&end=2024-06-30"
        books = self.get(report)
        row, = self.get("bank")["lines"]
        self.assertEqual((row["memo"], row["bank_text"], row["imported_id"], row["equity_description"]),
                         ("Studio reversal", "Original bank text", "studio-26", first))
        self.assertEqual([(r["account"], r["equity_description"]) for r in books["entries"]],
                         [("card1", ""), ("Owner equity", first)])
        self.assertTrue(all(r["bank_description"] == row["memo"] and r["bank_text"] == row["bank_text"]
                            and not r["income_description"] for r in books["entries"]))
        self.post("reconcile/finish", account="card1", entries=[1], opening="0", closing="26", ended_on="2024-06-05")
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.post("bank/import", account="card1", csv=csv)["skipped"], 1)
        self.post("bank/undo", 400, decision_id=1)
        self.assertEqual(self.get(report)["entries"], books["entries"])
        self.assertEqual(self.get("bank")["lines"][0]["equity_description"], first)
        self.post("reconcile/reopen", account="card1", id=1)
        self.post("bank/undo", decision_id=1)
        self.assertFalse(self.get("bank")["lines"][0]["equity_description"])
        self.post("bank/decide", **credit, description="Corrected")
        openbooks.initialize(copy)
        self.assertEqual(self.post("bank/import", account="card1", csv=csv)["skipped"], 1)
        current = self.get(report)
        self.assertEqual(current["financials"]["income"], 0)
        self.assertEqual(current["financials"]["expense"], 0)
        entries = current["entries"]
        self.assertEqual(len(entries), 6)
        self.assertEqual([(r["cents"], r["equity_description"]) for r in entries if r["account"] == "Owner equity"],
                         [(-2600, "Corrected"), (2600, first), (-2600, first)])
        self.assertTrue(all(not r["equity_description"] for r in entries if r["account"] == "card1"))
        self.assertEqual(self.get("bank")["lines"][0]["equity_description"], "Corrected")

    def test_equity_description_is_optional_and_only_valid_for_an_equity_credit(self):
        self.add_cards()
        for ref in ("blank", "long", "other"):
            self.upload(f"2024-06-05,Studio reversal,26,{ref}", "card1")
        credit = dict(kind="record_card_credit", account="Owner equity")
        for bad in (None, False, [], "a\x00b", "x" * 2001):
            self.post("bank/decide", 400, id=1, **credit, description=bad)
        self.post("bank/decide", 400, id=1, kind="record_card_credit", account="Checking", description="Stale")
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))
        self.post("bank/decide", id=1, **credit)
        self.post("bank/decide", id=2, **credit, description="é" * 2000)
        self.post("bank/decide", id=3, kind="record_card_credit", account="Checking")
        rows = {r["imported_id"]: r["equity_description"] for r in self.get("bank")["lines"]}
        self.assertEqual(rows, {"blank": "", "long": "é" * 2000, "other": ""})
        entries = self.get("books?start=2024-06-01&end=2024-06-30")["entries"]
        self.assertEqual([(r["account"], r["equity_description"]) for r in entries if r["equity_description"]],
                         [("Owner equity", "é" * 2000)])

    def test_equity_card_credit_keeps_both_postings_and_only_the_card_register(self):
        self.add_cards()
        csv = "2024-06-05,Studio reversal,26,studio-26"
        self.upload(csv, "card1")
        options = self.get("bank?id=1")
        self.assertEqual(options["card_credit_equity"], ["Owner equity"])
        self.assertNotIn("Owner equity", options["repayment_accounts"])
        self.post("bank/decide", id=1, kind="record_card_credit", account="Owner equity")
        row, = self.get("bank")["lines"]
        self.assertTrue(row["equity_credit"])
        self.assertEqual((row["card_credit_id"], row["target"], row["repayment_id"]), (1, "Owner equity", None))
        report = "books?start=2024-06-01&end=2024-06-30"
        books = self.get(report)
        self.assertCountEqual([(r["day"], r["account"], r["cents"]) for r in books["entries"]],
                              [("2024-06-05", "card1", 2600), ("2024-06-05", "Owner equity", -2600)])
        self.assertTrue(all("Credit Card Credit #1" in r["memo"] for r in books["entries"]))
        self.assertEqual((books["financials"]["income"], books["financials"]["expense"]), (0, 0))
        for code in ("Checking", "Savings", "card2"):
            self.assertFalse(self.get("reconcile?account=" + code)["lines"])
        card, = self.get("reconcile?account=card1")["lines"]
        self.assertEqual((card["credit_reference"], card["other_account"]), ("studio-26", "Owner equity"))
        self.post("reconcile/mark", account="card1", id=1, token=card["clearing_token"], clearing="Cleared")
        self.post("reconcile/finish", 400, account="Checking", entries=[], card_credit_ids=[1],
                  opening="0", closing="-26", ended_on="2024-06-05")
        self.post("reconcile/finish", account="card1", entries=[1], opening="0", closing="26", ended_on="2024-06-05")
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.upload(csv, "card1")["skipped"], 1)
        self.assertEqual(self.get(report)["entries"], books["entries"])
        locked, = self.get("bank")["lines"]
        self.assertEqual((locked["card_credit_id"], locked["locked"], locked["clearing"]), (1, 1, "Reconciled"))
        self.post("bank/undo", 400, decision_id=1)
        self.post("reconcile/reopen", account="card1", id=1)
        register = self.get("reconcile?account=card1")
        self.assertEqual(register["lines"][0]["clearing"], "Cleared")
        self.assertEqual(register["retired"][0]["lines"][0]["credit_reference"], "studio-26")
        self.post("bank/undo", decision_id=1)
        self.assertFalse(self.get("reconcile?account=card1")["lines"])
        self.assertFalse(self.get("bank")["lines"][0]["kind"])
        entries = self.get(report)["entries"]
        self.assertEqual(len(entries), 4)
        for account in ("card1", "Owner equity"):
            self.assertEqual(sum(r["cents"] for r in entries if r["account"] == account), 0)

    def test_equity_card_credit_has_no_bank_match_even_beside_other_credits(self):
        self.add_cards()
        for name in ("Contribution", "Reversal", "Refund", "Bank offset"):
            self.upload(f"2024-06-05,{name},26,{name}", "card1")
        targets = {"Contribution": ("owner", "Owner equity"), "Reversal": ("record_card_credit", "Owner equity"),
                   "Refund": ("refund", "Software"), "Bank offset": ("record_card_credit", "Checking")}
        for line in self.get("bank")["lines"]:
            kind, code = targets[line["imported_id"]]
            self.assertEqual(line["cents"], 2600)
            self.post("bank/decide", id=line["id"], kind=kind, account=code)
        rows = {r["imported_id"]: r for r in self.get("bank")["lines"]}
        self.assertEqual(rows["Contribution"]["kind"], "owner")
        self.assertEqual(rows["Refund"]["kind"], "refund")
        self.assertFalse(rows["Contribution"]["card_credit_id"])
        self.assertTrue(rows["Reversal"]["equity_credit"])
        self.assertFalse(rows["Bank offset"]["equity_credit"])
        self.upload("2024-06-05,Debit,-26,out")
        debit, = [r for r in self.get("bank")["lines"] if r["imported_id"] == "out"]
        self.assertEqual(debit["transfers"], 1)
        bank_credit = rows["Bank offset"]["card_credit_id"]
        option, = self.get("bank?id=" + str(debit["id"]))["match_transfer"]
        self.assertEqual(option["card_credit_id"], bank_credit)
        self.post("bank/decide", 400, id=debit["id"], kind="match_transfer", target=rows["Reversal"]["card_credit_id"])
        self.post("bank/decide", id=debit["id"], kind="match_transfer", target=bank_credit)
        entry, = self.get("reconcile?account=Checking")["lines"]
        self.assertEqual((entry["card_credit_id"], entry["bank_id"]), (bank_credit, debit["id"]))

    def test_equity_card_credit_requires_an_active_nonreserved_account_and_positive_card(self):
        self.add_cards()
        csv = ("code,name,type,parent,active\nmember,Member equity,equity,,yes\noldowner,Closed,equity,,no")
        self.post("books/chart", csv=csv, token=self.post("books/preview", csv=csv)["token"])
        self.upload("2024-06-05,Studio credit,26,c", "card1")
        self.upload("2024-06-05,Studio debit,-26,d", "card1")
        self.upload("2024-06-05,Deposit,26,b")
        self.upload("2024-06-05,Payment,-26,p")
        options = self.get("bank?id=1")
        self.assertCountEqual(options["card_credit_equity"], ["Owner equity", "member"])
        self.assertNotIn("Checking", options["card_credit_accounts"])
        for key in (2, 3, 4):
            self.assertFalse(self.get("bank?id=" + str(key)).get("card_credit_equity"))
            self.post("bank/decide", 400, id=key, kind="record_card_credit", account="member")
        for code in ("oldowner", "Retained earnings", "Checking", "Software", "Services", "card2"):
            self.post("bank/decide", 400, id=1, kind="record_card_credit", account=code)
        self.post("bank/decide", 400, id=1, kind="record_card_credit", account="member", target=4)
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))
        self.post("bank/decide", id=1, kind="record_card_credit", account="member")
        entry, = self.get("reconcile?account=card1")["lines"]
        self.assertEqual((entry["other_account"], entry["credit_reference"]), ("member", "c"))

    def test_card_credit_preserves_type_reference_postings_and_independent_statements(self):
        self.add_cards()
        credit = "2024-01-31,Studio credit,36,june-six"
        debit = "2024-02-01,Withdrawal,-36,b-36"
        self.upload(credit, "card1")
        self.assertEqual(self.get("bank?id=1")["card_credit_accounts"], ["Checking", "Savings"])
        self.post("bank/decide", id=1, kind="record_card_credit", account="Checking")
        report = "books?start=2024-01-01&end=2024-02-29"
        entries = self.get(report)["entries"]
        self.assertCountEqual([(p["day"], p["account"], p["cents"]) for p in entries],
                              [("2024-01-31", "Checking", -3600), ("2024-01-31", "card1", 3600)])
        card, = self.get("reconcile?account=card1")["lines"]
        bank, = self.get("reconcile")["lines"]
        for row in (card, bank):
            self.assertEqual((row["card_credit_id"], row["credit_reference"]), (1, "june-six"))
        self.assertEqual((card["clearing"], bank["clearing"], bank["bank_id"]), ("Unknown", "Uncleared", None))
        mark = dict(account="Checking", id=bank["id"], token=bank["clearing_token"], clearing="Cleared")
        self.post("reconcile/mark", **mark)
        self.post("reconcile/mark", 400, **dict(mark, clearing="Unknown"))
        self.post("reconcile/finish", account="card1", entries=[1], opening="0", closing="36", ended_on="2024-01-31")
        self.upload(debit)
        choice, = self.get("bank?id=2&near=1")["match_transfer"]
        self.assertEqual((choice["card_credit_id"], choice["repayment_id"], choice["imported_id"]), (1, None, "june-six"))
        match = dict(id=2, kind="match_transfer", target=1)
        self.post("bank/decide", 400, **match)
        self.post("bank/decide", near=True, **match)
        rows = self.get("bank")["lines"]
        self.assertEqual([(r["card_credit_id"], r["repayment_id"], r["clearing"]) for r in rows],
                         [(1, None, "Cleared"), (1, None, "Reconciled")])
        close = dict(account="Checking", entries=[], card_credit_ids=[1], opening="0", closing="-36",
                     ended_on="2024-02-01", count=1, start="2024-01-01", inflow="0", outflow="36")
        for wrong in (dict(entries=[2]), dict(ended_on="2024-01-31"), dict(card_credit_ids=[1, 1]),
                      dict(card_credit_ids=[True]), dict(account="Savings"), dict(card_credit_ids=[], repayment_ids=[1])):
            self.post("reconcile/finish", 400, **dict(close, **wrong))
        self.post("reconcile/finish", **close)
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.upload(credit, "card1")["skipped"], 1)
        self.assertEqual(self.upload(debit)["skipped"], 1)
        self.assertEqual(self.get(report)["entries"], entries)
        self.assertEqual(self.get("reconcile")["history"][0]["entries"], 1)
        for key in (1, 2):
            self.post("bank/undo", 400, decision_id=key)
        self.post("reconcile/reopen", account="Checking", id=2)
        self.post("bank/undo", decision_id=2)
        restored, = self.get("reconcile")["lines"]
        self.assertEqual((restored["id"], restored["bank_id"], restored["clearing"]), (bank["id"], None, "Cleared"))
        self.assertEqual(self.get(report)["entries"], entries)
        self.post("bank/undo", 400, decision_id=1)
        self.post("reconcile/reopen", account="card1", id=1)
        for account in ("card1", "Checking"):
            old, = self.get("reconcile?account=" + account)["retired"][0]["lines"]
            self.assertEqual((old["credit_reference"], old["follow_up"]["state"]), ("june-six", "outstanding"))
        self.post("bank/undo", decision_id=1)
        self.assertFalse(self.get("reconcile")["lines"])
        self.assertTrue(all(not row["kind"] for row in self.get("bank")["lines"]))
        self.assertEqual(self.get("reconcile")["retired"][0]["lines"][0]["follow_up"]["state"], "unverified")

    def test_card_credit_keeps_equal_repayment_and_refund_separate(self):
        self.add_cards()
        self.upload("2024-06-06,Credit,36,c\n2024-06-06,Payment,36,p\n2024-06-06,Return,36,r", "card1")
        for key, action, code in ((1, "record_card_credit", "Checking"), (2, "record_repayment", "Checking"),
                                  (3, "refund", "Software")):
            self.post("bank/decide", id=key, kind=action, account=code)
        self.upload("2024-06-06,Debit,-36,bank")
        options = self.get("bank?id=4")["match_transfer"]
        self.assertEqual([(r["card_credit_id"], r["repayment_id"]) for r in options], [(1, None), (None, 2)])
        self.post("bank/decide", id=4, kind="match_transfer", target=1)
        rows = self.get("reconcile")["lines"]
        self.assertEqual([(r["id"], r["bank_id"]) for r in rows], [("Repayment #2", None), ("Card credit #1", 4)])
        self.post("bank/undo", 400, decision_id=1)
        self.post("bank/undo", decision_id=4)
        self.post("reconcile/finish", account="Checking", entries=[], card_credit_ids=[1], opening="0", closing="-36",
                  ended_on="2024-06-06", note="One pending row")
        self.post("bank/decide", 400, id=4, kind="match_transfer", target=1)
        self.post("bank/undo", 400, decision_id=1)
        self.post("bank/decide", id=4, kind="match_transfer", target=2)
        self.assertEqual(self.get("reconcile")["lines"][0]["bank_id"], 4)

    def test_card_credit_requires_active_accounts_direction_and_an_explicit_match(self):
        self.add_cards()
        self.upload("2024-06-06,Credit,36,c", "card1")
        self.upload("2024-06-06,Charge,-20,x", "card1")
        self.upload("2024-06-06,Deposit,10,in")
        for n, code in ((1, "card1"), (1, "card2"), (1, "prior"), (1, "Software"), (2, "Checking"), (3, "Savings")):
            self.post("bank/decide", 400, id=n, kind="record_card_credit", account=code)
        self.upload("2024-06-07,Debit,-36,out")
        self.assertNotIn("Checking", self.get("bank?id=1")["card_credit_accounts"])
        self.post("bank/decide", 400, id=1, kind="record_card_credit", account="Checking")
        for n, target, near in ((1, 4, False), (1, 2, True), (1, 3, True), (2, 3, True)):
            self.post("bank/decide", 400, id=n, kind="link_card_credit", target=target, near=near)
        self.post("bank/decide", id=4, kind="link_card_credit", target=1, near=True)
        row, = self.get("reconcile")["lines"]
        self.assertEqual((row["posted_on"], row["matched_on"], row["cents"]), ("2024-06-06", "2024-06-07", -3600))
        self.assertEqual(row["credit_reference"], "c")
        self.post("bank/undo", decision_id=2)
        self.post("bank/decide", 400, id=4, kind="link_card_credit", target=1, near=True)
        self.post("bank/undo", decision_id=1)
        self.post("bank/decide", id=1, kind="link_card_credit", target=4, near=True)
        self.assertEqual(self.get("reconcile")["lines"][0]["card_credit_id"], 3)

    def test_record_repayment_card_first_keeps_both_postings_and_separate_locks(self):
        self.add_cards()
        receipt = "2024-01-31,Received,32,c"
        debit = "2024-02-01,Payment,-32,b"
        self.upload(receipt, "card1")
        self.assertEqual(self.get("bank?id=1")["repayment_accounts"], ["Checking", "Savings"])
        self.post("bank/decide", id=1, kind="record_repayment", account="Checking", payee="Willow")
        source, = self.get("bank")["lines"]
        self.assertEqual((source["repayment_id"], source["paired_id"], source["payee"]), (1, None, "Willow"))
        report = "books?start=2024-01-01&end=2024-02-29"
        entries = self.get(report)["entries"]
        self.assertCountEqual([(v["day"], v["account"], v["cents"]) for v in entries],
                              [("2024-01-31", "Checking", -3200), ("2024-01-31", "card1", 3200)])
        original, = self.get("reconcile")["lines"]
        self.assertEqual((original["repayment_id"], original["bank_id"], original["statement_id"]), (1, None, None))
        self.post("reconcile/finish", account="card1", opening="0", closing="32", entries=[1], ended_on="2024-01-31")
        self.upload(debit)
        self.assertFalse(self.get("bank?id=2").get("match_transfer"))
        match = dict(id=2, kind="match_transfer", target=1, near=True)
        self.post("bank/decide", 400, **dict(match, near=False))
        self.post("bank/decide", 400, **dict(match, payee="Changed"))
        self.post("bank/decide", **match)
        self.assertEqual(self.get(report)["entries"], entries)
        second, first = self.get("bank")["lines"]
        self.assertEqual((second["payee"], second["repayment_id"], second["locked"], first["locked"]), ("Willow", 1, None, 1))
        paired, = self.get("reconcile")["lines"]
        self.assertEqual((paired["id"], paired["bank_id"], paired["matched_on"]), (original["id"], 2, "2024-02-01"))
        close = dict(account="Checking", entries=[], repayment_ids=[1], opening="0", closing="-32",
                     ended_on="2024-02-01", count=1, start="2024-01-01", inflow="0", outflow="32")
        for wrong in (dict(entries=[2]), dict(ended_on="2024-01-31"), dict(repayment_ids=[1, 1]),
                      dict(repayment_ids=[True]), dict(account="Savings")):
            self.post("reconcile/finish", 400, **dict(close, **wrong))
        self.post("reconcile/finish", **close)
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.upload(receipt, "card1")["skipped"], 1)
        self.assertEqual(self.upload(debit)["skipped"], 1)
        self.assertEqual(self.get(report)["entries"], entries)
        self.assertEqual(self.get("reconcile")["history"][0]["entries"], 1)
        self.assertEqual([r["locked"] for r in self.get("bank")["lines"]], [2, 1])
        for key in (1, 2):
            self.post("bank/undo", 400, decision_id=key)
        self.post("reconcile/reopen", account="Checking", id=2)
        self.post("bank/undo", decision_id=2)
        self.assertEqual(self.get(report)["entries"], entries)
        self.assertEqual(self.get("reconcile")["lines"], [original])
        self.assertEqual(self.get("reconcile")["retired"][0]["lines"][0]["follow_up"]["state"], "outstanding")
        self.post("bank/undo", 400, decision_id=1)
        self.post("reconcile/reopen", account="card1", id=1)
        self.post("bank/decide", **match)
        self.post("bank/undo", 400, decision_id=2)
        self.post("bank/undo", 400, decision_id=1)
        self.post("bank/undo", decision_id=3)
        self.post("bank/undo", decision_id=1)
        self.assertFalse(self.get("reconcile")["lines"])
        self.assertEqual(self.get("reconcile")["retired"][0]["lines"][0]["follow_up"]["state"], "unverified")
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))

    def test_record_repayment_bank_first_protects_unmatched_card_and_disambiguates_equal_amounts(self):
        self.add_cards()
        self.upload("2024-01-31,Bank A,-47,a")
        self.upload("2024-01-31,Bank B,-47,b", "Savings")
        for i in (1, 2):
            self.post("bank/decide", id=i, kind="record_repayment", account="card1")
        close = dict(account="card1", opening="0", closing="47", entries=[], repayment_ids=[2], ended_on="2024-01-31")
        self.post("reconcile/finish", **close)
        self.post("bank/undo", 400, decision_id=2)
        self.upload("2024-02-07,Received,47,r", "card1")
        self.upload("2024-02-07,Other,47,w", "card2")
        self.upload("2024-02-08,Late,47,l\n2024-02-07,Wrong sign,-47,s\n2024-02-07,Wrong total,46,t", "card1")
        self.post("bank/decide", 400, id=3, kind="match_transfer", target=2, near=True)
        self.assertFalse(self.get("bank?id=3&near=1").get("repayment_accounts"))
        self.post("reconcile/reopen", account="card1", id=1)
        for n in (4, 5, 6, 7):
            self.post("bank/decide", 400, id=n, kind="match_transfer", target=2, near=True)
        choices = self.get("bank?id=3&near=1")["match_transfer"]
        self.assertEqual([(v["decision_id"], v["account"]) for v in choices], [(1, "Checking"), (2, "Savings")])
        self.post("bank/decide", id=3, kind="match_transfer", target=2, near=True)
        paid, other = sorted(self.get("reconcile?account=card1")["lines"], key=lambda r: -r["repayment_id"])
        self.assertEqual((paid["bank_id"], other["bank_id"]), (3, None))
        self.post("bank/undo", 400, decision_id=2)
        self.post("bank/undo", decision_id=1)
        self.assertEqual(self.get("reconcile?account=card1")["lines"], [paid])

    def test_record_repayment_rechecks_account_direction_name_and_paired_rows(self):
        self.add_cards()
        self.upload("2024-02-01,Card payment,-22,b\n2024-02-01,Deposit,22,d")
        self.upload("2024-02-01,Charge,-10,t\n2024-02-01,Receipt,32,c", "card1")
        keys = {r["imported_id"]: r["id"] for r in self.get("bank")["lines"]}
        self.assertEqual(keys, {"b": 1, "d": 2, "t": 3, "c": 4})
        bad = [(1, "Savings"), (1, "old"), (1, "Interest"), (2, "card1"), (3, "Checking"), (4, "card2"), (4, "prior")]
        for key, code in bad:
            self.post("bank/decide", 400, id=key, kind="record_repayment", account=code)
        payment = dict(id=1, kind="record_repayment", account="card1")
        for change in (dict(target=3), dict(payee=None), dict(payee=" "), dict(payee="a" * 101),
                       dict(bank_rule=dict(id=1, revision=1))):
            self.post("bank/decide", 400, **payment, **change)
        self.assertIn("card1", self.get("bank?id=1")["repayment_accounts"])
        self.upload("2024-02-02,Paired,22,p", "card1")
        self.assertNotIn("card1", self.get("bank?id=1")["repayment_accounts"])
        self.post("bank/decide", 400, **payment)
        self.post("bank/decide", 400, id=5, kind="record_repayment", account="Checking")
        self.post("bank/decide", id=5, kind="transfer", target=1, near=True, payee="Travel")
        self.assertFalse(self.get("bank")["lines"][0].get("repayment_id"))

    def test_record_transfer_then_match_after_restore_without_posting_again(self):
        self.rule(name="Reserve", direction="out", pattern="Sweep", kind="transfer", destination="Savings")
        self.upload("2024-01-31,Sweep,-20,out")
        self.assertEqual(self.get("bank?id=1")["transfer_accounts"], ["Savings"])
        self.post("bank/decide", id=1, kind="record_transfer", account="Savings", bank_rule=dict(id=1, revision=1))
        origin, = self.get("bank")["lines"]
        self.assertEqual((origin["target"], origin["paired_id"]), ("Savings", None))
        self.assertIn("Reserve", origin["confirmed_rule"])
        self.assertIsNone(origin["automatic"])
        report = "books?start=2024-01-01&end=2024-02-29"
        entries = self.get(report)["entries"]
        self.assertEqual([(r["account"], r["cents"]) for r in entries], [("Savings", 2000), ("Checking", -2000)])
        self.rule(name="Deposit", priority=20, account="Savings", pattern="Deposit")
        self.upload("2024-02-01,Deposit,20,in", "Savings")
        self.assertFalse(self.get("bank")["lines"][0]["kind"])
        self.assertFalse(self.get("bank?id=2").get("match_transfer"))
        choice, = self.get("bank?id=2&near=1")["match_transfer"]
        self.assertEqual((choice["decision_id"], choice["imported_id"]), (1, "out"))
        self.assertNotIn("source_key", choice)
        match = dict(id=2, kind="match_transfer", target=1)
        self.post("bank/decide", 400, **match)
        self.post("bank/decide", **match, near=True)
        self.post("bank/undo", 400, decision_id=1)
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        second, first = self.get("bank")["lines"]
        self.assertEqual((first["paired_imported_id"], second["paired_imported_id"]), ("in", "out"))
        self.assertEqual(second["matched_transfer"], first["decision_id"])
        self.assertFalse(second["confirmed_rule"])
        self.post("bank/undo", decision_id=second["decision_id"])
        second, first = self.get("bank")["lines"]
        self.assertEqual(first, origin)
        self.assertFalse(second["kind"])
        self.assertEqual(self.get(report)["entries"], entries)
        self.post("bank/decide", **match, near=True)
        self.post("bank/undo", 400, decision_id=2)
        self.assertEqual(self.upload("2024-02-01,Deposit,20,in", "Savings")["added"], 0)
        self.assertEqual(self.upload("2024-01-31,Sweep,-20,out")["added"], 0)
        self.assertEqual(self.get(report)["entries"], entries)
        events = self.get("activity?entity=bank_decisions")["events"]
        self.assertEqual([e["action"] for e in events], ["insert", "delete", "insert", "insert"])
        self.assertEqual(events[1]["before_data"]["matched_transfer"], 1)

    def test_deposit_first_and_separate_statement_locks(self):
        self.upload("2024-02-04,Deposit,20,in", "Savings")
        self.post("bank/decide", id=1, kind="record_transfer", account="Checking")
        self.post("reconcile/finish", account="Savings", opening="0", closing="20", ended_on="2024-02-29", entries=[1])
        self.upload("2024-02-04,Sweep,-20,out")
        self.assertEqual(self.get("bank?id=2")["match_transfer"][0]["account"], "Savings")
        self.post("bank/decide", id=2, kind="match_transfer", target=1)
        self.post("bank/undo", decision_id=2)
        self.post("bank/undo", 400, decision_id=1)
        self.post("bank/decide", id=2, kind="match_transfer", target=1)
        self.post("reconcile/finish", account="Checking", opening="0", closing="-20", ended_on="2024-02-29",
                  entries=[2])
        self.post("bank/undo", 400, decision_id=3)
        self.post("reconcile/reopen", account="Checking", id=2)
        self.post("bank/undo", decision_id=3)
        self.assertTrue(next(r for r in self.get("bank")["lines"] if r["id"] == 1)["locked"])
        self.post("reconcile/reopen", account="Savings", id=1)
        self.post("bank/undo", decision_id=1)
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))

    def test_transfer_requires_an_available_opposite_account_and_current_decision(self):
        self.upload("2024-02-01,Sweep,-20,out")
        for code in ("Checking", "Interest", "Missing", "Owner equity", "Transfers in transit"):
            self.post("bank/decide", 400, id=1, kind="record_transfer", account=code)
        start = dict(id=1, kind="record_transfer", account="Savings")
        self.post("bank/decide", **start)
        self.post("bank/undo", decision_id=1)
        self.post("bank/decide", **start)
        self.upload("2024-02-01,Other,20,other")
        self.upload("2024-02-01,A,-20,sign\n2024-02-01,B,21,size\n2024-02-09,C,20,late", "Savings")
        for key in (2, 3, 4, 5):
            self.post("bank/decide", 400, id=key, kind="match_transfer", target=2, near=True)
        self.upload("2024-02-02,Deposit,20,in1\n2024-02-02,Deposit,20,in2", "Savings")
        self.post("bank/decide", 400, id=6, kind="record_transfer", account="Checking")
        self.post("bank/decide", 400, id=6, kind="match_transfer", target=1, near=True)
        self.post("bank/decide", id=7, kind="match_transfer", target=2, near=True)
        self.post("bank/decide", 400, id=6, kind="match_transfer", target=2, near=True)
        self.assertEqual(next(r for r in self.get("bank")["lines"] if r["id"] == 1)["paired_id"], 7)

    def test_choose_between_equal_recorded_transfers_and_recheck_the_rule_destination(self):
        chart = "code,name,type,parent,active\nreserve2,Other bank,bank,,yes\ncard,Card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.rule(name="Sweep", direction="out", pattern="Sweep", kind="transfer", destination="Savings", auto=False)
        self.upload("2024-02-01,Sweep,-20,out1\n2024-02-01,Sweep,-20,out2")
        start = dict(id=1, kind="record_transfer", bank_rule=dict(id=1, revision=1))
        for account in ("reserve2", "card"):
            self.post("bank/decide", 400, **start, account=account)
        self.post("bank/decide", **start, account="Savings")
        self.post("bank/decide", id=2, kind="record_transfer", account="Savings")
        self.upload("2024-02-01,Deposit,20,in", "Savings")
        choices = self.get("bank?id=3")["match_transfer"]
        self.assertEqual([(r["decision_id"], r["imported_id"]) for r in choices], [(1, "out1"), (2, "out2")])
        self.post("bank/decide", id=3, kind="match_transfer", target=2)
        rows = {r["id"]: r for r in self.get("bank")["lines"]}
        self.assertIsNone(rows[1]["paired_id"])
        self.assertTrue(rows[1]["confirmed_rule"])
        self.assertFalse(rows[2]["confirmed_rule"])
        self.assertEqual(rows[3]["paired_imported_id"], "out2")

    def test_an_arriving_counterpart_invalidates_an_earlier_record_transfer_choice(self):
        self.upload("2024-02-01,Sweep,-20,out")
        self.upload("2024-02-08,Incoming,20,in", "Savings")
        self.post("bank/decide", 400, id=1, kind="record_transfer", account="Savings")
        self.post("bank/decide", id=1, kind="transfer", target=2, near=True)
        self.assertEqual({line["decision_id"] for line in self.get("bank")["lines"]}, {1})
        self.post("bank/undo", decision_id=1)
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))

    def test_existing_transfer_waiting_for_its_pair_keeps_its_original_eligibility(self):
        self.rule(name="Move", pattern="Move", direction="out", kind="transfer", destination="Savings")
        self.upload("2024-01-18,Move,-20,out")
        with closing(sqlite3.connect(self.server.db_path)) as db:
            frozen = json.loads(db.execute("SELECT rule FROM arrivals WHERE line=1").fetchone()[0])
            # Rules frozen by earlier releases lack these local options.
            frozen.pop("post_first", None)
            frozen.pop("copy_description", None)
            db.execute("UPDATE arrivals SET rule=? WHERE line=1", (json.dumps(frozen, sort_keys=True),))
            db.commit()
        openbooks.initialize(self.server.db_path)
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.upload("2024-01-19,Deposit,20,in", "Savings")
        rows = self.get("bank")["lines"]
        self.assertTrue(all(r["automatic"] for r in rows))
        self.assertEqual({r["decision_id"] for r in rows}, {1})

    def test_automatic_first_transfer_survives_rule_change_restore_and_unmatch(self):
        rule = dict(name="Reserve", pattern="Sweep", direction="out", kind="transfer",
                    destination="Savings", post_first=True)
        self.rule(**rule)
        self.upload("2024-01-31,Sweep,-20,out")
        first, = self.get("bank")["lines"]
        self.assertEqual((first["kind"], first["target"], first["paired_id"]), ("transfer", "Savings", None))
        self.assertIn("Rule #1 v1", first["automatic"])
        self.assertIsNone(first["confirmed_rule"])
        period = "books?start=2024-01-01&end=2024-02-29"
        entries = self.get(period)["entries"]
        self.assertEqual([(p["account"], p["cents"]) for p in entries], [("Savings", 2000), ("Checking", -2000)])
        self.rule(**dict(rule, id=1, revision=1, name="Renamed", post_first=False))
        self.rule(name="Credit", priority=20, account="Savings", pattern="Deposit")
        self.upload("2024-02-01,Deposit,20,in", "Savings")
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.post("bank/decide", id=2, kind="match_transfer", target=1, near=True)
        restored = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(restored)) as target:
            db.backup(target)
        self.server.db_path = restored
        openbooks.initialize(restored)
        later, origin = self.get("bank")["lines"]
        self.assertEqual(origin["automatic"], first["automatic"])
        self.assertIsNone(later["automatic"])
        self.post("bank/undo", decision_id=later["decision_id"])
        self.assertEqual(self.get("bank")["lines"][1], first)
        self.assertEqual(self.upload("2024-01-31,Sweep,-20,out")["added"], 0)
        self.assertEqual(self.upload("2024-02-01,Deposit,20,in", "Savings")["added"], 0)
        self.assertEqual(self.get(period)["entries"], entries)
        event, = self.get("activity?entity=rule_decisions")["events"]
        self.assertEqual(event["actor"], "Rule · Reserve")
        self.assertEqual(json.loads(event["after_data"]["rule"])["revision"], 1)
        self.assertTrue(json.loads(event["after_data"]["rule"])["post_first"])

    def test_incoming_first_transfer_and_opposite_rule_do_not_post_twice(self):
        self.rule(name="Deposit", account="Savings", pattern="Deposit", kind="transfer",
                  destination="Checking", post_first=True)
        self.rule(name="Sweep", direction="out", priority=20, pattern="Sweep", kind="transfer",
                  destination="Savings", post_first=True)
        self.upload("2024-03-11,Deposit,20,in", "Savings")
        first, = self.get("bank")["lines"]
        self.assertIn("Deposit", first["automatic"])
        self.upload("2024-03-11,Sweep,-20,out")
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.post("bank/decide", id=2, kind="match_transfer", target=1)
        self.assertEqual(len(self.get("activity?entity=rule_decisions")["events"]), 1)
        self.assertEqual(len(self.get("books?start=2024-03-01&end=2024-03-31")["entries"]), 2)
        self.post("bank/undo", decision_id=2)
        self.post("bank/undo", decision_id=1)
        self.upload("2024-03-11,Deposit,20,in", "Savings")
        self.assertFalse(any(r["kind"] for r in self.get("bank")["lines"]))

    def test_first_transfer_is_explicit_and_does_not_revisit_pending_rows(self):
        rule = dict(name="Move", direction="out", pattern="Sweep", kind="transfer", destination="Savings")
        self.rule(400, post_first=True)
        for flag in (1, "yes", None):
            self.rule(400, **rule, post_first=flag)
        self.rule(400, **rule, post_first=True, auto=False)
        chart = "code,name,type,parent,active\ncard1,Studio card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.rule(400, **dict(rule, post_first=True, destination="card1"))
        self.rule(400, **dict(rule, post_first=True, account="card1"))
        self.rule(**rule)
        self.upload("2024-03-01,Sweep,-15,old")
        self.rule(**rule, id=1, revision=1, post_first=True)
        self.upload("2024-03-02,Sweep,-20,new")
        new, old = self.get("bank")["lines"]
        self.assertIn("Rule #1 v2", new["automatic"])
        self.assertIsNone(old["kind"])
        self.upload("2024-03-04,Deposit,15,late", "Savings")
        self.assertEqual(sum(bool(r["kind"]) for r in self.get("bank")["lines"]), 1)

    def test_first_transfer_holds_conflicts_duplicates_and_both_closed_accounts(self):
        self.rule(name="Sweep", direction="out", pattern="Sweep", kind="transfer",
                  destination="Savings", post_first=True)
        self.rule(name="Overlap", direction="out", pattern="Check", kind="owner",
                  destination="Owner equity", priority=20, auto=False)
        self.post("reconcile/finish", account="Checking", opening="0", closing="0", ended_on="2024-01-15", entries=[])
        self.post("reconcile/finish", account="Savings", opening="0", closing="0", ended_on="2024-01-31", entries=[])
        self.upload("2024-01-14,Sweep,-10,closed\n2024-01-28,Sweep,-11,other-closed\n"
                    "2024-02-01,Sweep,-12,a\n2024-02-01,Sweep,-12,b\n2024-02-02,Check Sweep,-13,c")
        self.post("bank/import", account="Checking", csv="date,description,amount\n2024-02-03,Sweep,-14")
        self.upload("2024-02-04,Other,20,one\n2024-02-04,Other,20,two", "Savings")
        self.upload("2024-02-04,Sweep,-20,ambiguous")
        self.assertFalse(any(r["kind"] for r in self.get("bank")["lines"]))
        self.upload("2024-02-05,Deposit,21,unique", "Savings")
        self.upload("2024-02-05,Sweep,-21,paired")
        posted = [r for r in self.get("bank")["lines"] if r["kind"]]
        self.assertEqual(len(posted), 2)
        self.assertEqual({r["decision_id"] for r in posted}, {1})
        self.assertTrue(all(r["automatic"] and not r["target"] for r in posted))

    def test_confirmed_bank_rule_keeps_manual_transfer_and_original_side_after_restore(self):
        rule = dict(name="Weekend fund", kind="transfer", direction="out", destination="Savings",
                    operator="exact", pattern="Sweep", memo="Reserve", auto=False)
        self.rule(**rule)
        self.upload("2024-01-20,Sweep,-20,out")
        self.upload("2024-01-20,Deposit,20,in1\n2024-01-20,Deposit,20,in2", "Savings")
        line = next(r for r in self.get("bank")["lines"] if r["id"] == 1)
        self.assertEqual(line["proposal_rule"], dict(id=1, revision=1, kind="transfer", destination="Savings"))
        self.post("bank/decide", id=1, kind="transfer", target=3, bank_rule=dict(id=1, revision=1))
        self.rule(id=1, revision=1, **{**rule, "name": "Changed", "auto": True})
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        rows = {r["id"]: r for r in self.get("bank")["lines"]}
        self.assertIsNone(rows[2]["kind"])
        for left, right in ((1, 3), (3, 1)):
            self.assertEqual(rows[left]["paired_id"], right)
            self.assertIsNone(rows[left]["automatic"])
            self.assertIn("Weekend fund", rows[left]["confirmed_rule"])
            self.assertIn("Checking · Bank #1", rows[left]["confirmed_rule"])
        self.post("bank/undo", decision_id=rows[3]["decision_id"])
        self.upload("2024-01-20,Deposit,20,in2", "Savings")
        self.assertTrue(all(not r["kind"] for r in self.get("bank")["lines"]))
        deleted, saved = self.get("activity?entity=rule_decisions")["events"]
        self.assertEqual((deleted["action"], saved["action"]), ("delete", "insert"))
        self.assertEqual(saved["actor"], "Manual")
        self.assertEqual(deleted["before_data"], saved["after_data"])
        self.assertEqual(saved["after_data"]["confirmed_line"], 1)
        original = json.loads(saved["after_data"]["rule"])
        self.assertEqual((original["name"], original["revision"], original["memo"]), ("Weekend fund", 1, "Reserve"))

    def test_confirmed_bank_rule_checks_real_transfer_accounts_and_enabled_state(self):
        chart = "code,name,type,parent,active\ncard1,Studio card,card,,yes"
        preview = self.post("books/preview", csv=chart)
        self.post("books/chart", csv=chart, token=preview["token"])
        rule = dict(name="Sweep", kind="transfer", direction="out", destination="Savings",
                    pattern="sweep", auto=False)
        self.rule(**rule)
        self.upload("2024-01-05,Sweep,-20,out")
        self.upload("2024-01-05,Return,20,in", "Savings")
        self.upload("2024-01-05,Repay,20,card", "card1")
        confirm = dict(id=1, revision=1)
        for source, partner in [(1, 3), (2, 1)]:
            self.post("bank/decide", 400, id=source, kind="transfer", account="Savings",
                      target=partner, bank_rule=confirm)
        self.rule(**rule, id=1, revision=1, enabled=False)
        self.post("bank/decide", 400, id=1, kind="transfer", target=2, bank_rule=dict(id=1, revision=2))
        self.assertFalse(any(r["kind"] for r in self.get("bank")["lines"]))
        self.assertFalse(self.get("activity?entity=rule_decisions")["events"])

    def test_confirmed_bank_rule_rechecks_priority_revision_and_chosen_destination(self):
        self.rule(auto=False)
        self.upload("2024-01-04,Interest,25,x")
        confirm = dict(id=1, revision=1)
        for args in [dict(kind="owner", account="Owner equity"), dict(kind="income", account="Services")]:
            self.post("bank/decide", 400, id=1, bank_rule=confirm, **args)
        income = dict(id=1, kind="income", account="Interest")
        self.rule(id=1, revision=1, auto=False, memo="Updated")
        self.post("bank/decide", 400, bank_rule=confirm, **income)
        self.rule(name="Earlier", priority=1, auto=False)
        self.post("bank/decide", 400, bank_rule=dict(id=1, revision=2), **income)
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.post("bank/decide", bank_rule=dict(id=2, revision=1), **income)
        self.assertIn("Earlier", self.get("bank")["lines"][0]["confirmed_rule"])

    def test_confirmed_bank_rule_requires_explicit_consent_even_at_same_destination(self):
        self.rule(name="Owner", pattern="draw", kind="owner", destination="Owner equity",
                  auto=False, direction="out")
        self.upload("2024-01-01,Draw,-20,x\n2024-01-02,Draw,-20,y")
        self.post("bank/decide", id=1, kind="owner", account="Owner equity")
        self.post("bank/decide", id=2, kind="owner", account="Owner equity", bank_rule=dict(id=1, revision=1))
        confirmed, ordinary = self.get("bank")["lines"]
        self.assertIn("Owner", confirmed["confirmed_rule"])
        self.assertIsNone(ordinary.get("confirmed_rule"))
        self.assertIsNone(confirmed["automatic"])
        self.assertEqual(len(self.get("activity?entity=rule_decisions")["events"]), 1)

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
