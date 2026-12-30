import base64
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from http.client import HTTPConnection

import openbooks
from test_openbooks import LocalServer, expense


DAY = "2024-02-29"


class WorkflowTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def post(self, path, status=200, **fields):
        return self.api("POST", fields, status=status, path="/api/" + path)

    def upload(self, rows, account="Checking"):
        return self.post("bank/import", account=account, csv="date,description,amount\n" + rows)

    def invoice(self):
        self.post("invoices/time", customer="Studio", worked_on=DAY, minutes=120, rate="60", description="Design")
        self.post("invoices/issue", customer="Studio", issued_on=DAY, entries=[1], expected_cents=12000)

    def test_time_descriptions_survive_edit_invoice_void_and_restore(self):
        base = dict(customer="Studio", worked_on=DAY, minutes=60, rate="40")
        prefix = "  First line\n" + "x" * 800
        for ending in ("A", "B"):
            self.post("invoices/time", **base, description=prefix + ending)
        for _ in range(2):
            self.post("invoices/time", **base, description="", blank_description=True)
        self.post("invoices/time", **base, id=1, revision=1, description=prefix + "C  ")
        self.post("invoices/time", **base, id=3, revision=1, description="Revised")
        self.post("invoices/time", **base, id=3, revision=2, description="", blank_description=True)
        expected = {1: prefix + "C  ", 2: prefix + "B", 3: "", 4: ""}
        issue = dict(customer="Studio", issued_on=DAY, entries=list(expected), expected_cents=16000)
        self.post("invoices/issue", 400, **issue)
        self.post("invoices/issue", **issue, revisions={"1": 2, "3": 3})
        self.post("invoices/issue", 400, **issue, revisions={"1": 2, "3": 3})
        copy = self.server.db_path.with_name("time-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        self.server.db_path = copy
        openbooks.initialize(copy)
        view = self.get("invoices")
        self.assertFalse(view["unbilled"])
        invoice, = view["invoices"]
        self.assertEqual(invoice["balance"], 16000)
        self.assertEqual({t["id"]: t["description"] for t in invoice["entries"]}, expected)
        self.post("invoices/void", id=invoice["id"])
        openbooks.initialize(copy)
        view = self.get("invoices")
        self.assertEqual({t["id"]: t["description"] for t in view["unbilled"]}, expected)
        self.assertEqual({t["id"]: t["description"] for t in view["invoices"][0]["entries"]}, expected)

    def test_description_requires_an_explicit_blank_and_rejects_overflow_without_writing(self):
        base = dict(customer="Studio", worked_on=DAY, minutes=60, rate="40")
        blank = dict(base, description="", blank_description=True)
        for change in (dict(description=""), dict(description=" "), dict(description=None),
                       dict(description="text", blank_description=True), dict(description="x\x00y"),
                       dict(description="x" * 2001), dict(description="", blank_description=1),
                       dict(description="", blank_description="true"), dict(blank_description=True)):
            self.post("invoices/time", 400, **dict(base, **change))
        for change in (dict(customer=""), dict(worked_on="2024-02-31"), dict(minutes=0), dict(rate="0")):
            self.post("invoices/time", 400, **dict(blank, **change))
        self.post("invoices/time", **blank)
        self.post("invoices/time", **base, id=1, revision=1, description="🌲" * 2000)
        self.post("invoices/time", 400, **base, id=1, revision=2, description="🌲" * 2001)
        row, = self.get("invoices")["unbilled"]
        self.assertEqual((row["description"], row["revision"]), ("🌲" * 2000, 2))

    def test_references_and_terms_survive_split_payment_deposit_and_restore(self):
        for n, (ref, terms) in enumerate([("FS-804", "Net 15"), ("FS,901", "First milestone")], 1):
            self.post("invoices/time", customer="Studio", worked_on="2024-02-01", description="Design",
                      minutes=60, rate="40")
            self.post("invoices/issue", customer="Studio", issued_on="2024-02-01", entries=[n],
                      reference=ref, terms=terms, due="2024-02-16", expected_cents=4000)
        aging = self.get("books?start=2024-02-01&end=2024-02-17")["aging"]
        self.assertEqual({(r["reference"], r["group"]) for r in aging}, {("FS-804", "1–30"), ("FS,901", "1–30")})
        self.post("invoices/pay", amount="65", paid_on=DAY, allocations=[
            dict(invoice_id=2, amount="25", expected_balance=4000),
            dict(invoice_id=1, amount="40", expected_balance=4000)])
        self.upload(DAY + ",Studio,65")
        candidate, = self.get("bank?id=1")["payment"]
        self.assertEqual(candidate["invoice_numbers"], "1, 2")
        self.assertEqual(candidate["invoice_labels"], "FS-804 (#1), FS,901 (#2)")
        self.post("bank/decide", id=1, kind="payment", target=candidate["id"])
        copy = self.server.db_path.with_name("references.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        self.server.db_path = copy
        openbooks.initialize(copy)
        line, = self.get("bank")["lines"]
        self.assertEqual(line["invoice_labels"], candidate["invoice_labels"])
        two, one = self.get("invoices")["invoices"]
        self.assertEqual((one["reference"], one["terms"], one["balance"]), ("FS-804", "Net 15", 0))
        self.assertEqual((two["reference"], two["terms"], two["balance"]), ("FS,901", "First milestone", 1500))
        for invoice in (one, two):
            payment, = invoice["payments"]
            self.assertEqual(payment["invoice_labels"], candidate["invoice_labels"])
            self.assertEqual(payment["id"], line["payment_id"])
            self.assertEqual(payment["account"], "Checking")

    def test_invoice_labels_are_optional_and_void_preserves_the_reference(self):
        self.post("invoices/time", customer="Studio", worked_on=DAY, description="One", minutes=60, rate="40")
        issue = dict(customer="Studio", issued_on=DAY, entries=[1], expected_cents=4000)
        for bad in (None, 7, False, [], " ", "a\nb", "\x00"):
            for key in ("reference", "terms"):
                self.post("invoices/issue", 400, **issue, **{key: bad})
        self.post("invoices/issue", 400, **issue, reference="x" * 161)
        self.post("invoices/issue", 400, **issue, terms="x" * 501)
        self.post("invoices/issue", **issue, terms="By agreement", reference="0005")
        row, = self.get("books?start=2024-02-01&end=" + DAY)["aging"]
        self.assertEqual((row["reference"], row["group"]), ("0005", "Missing due date"))
        self.post("invoices/void", id=1)
        self.post("invoices/issue", 400, **issue, reference=" 0005 ")
        self.post("invoices/issue", **issue, due=DAY, reference="", terms="")
        latest, original = self.get("invoices")["invoices"]
        self.assertEqual((original["reference"], original["terms"], original["voided"]), ("0005", "By agreement", 1))
        self.assertIsNone(latest["reference"])
        self.assertIsNone(latest["terms"])
        self.assertEqual(latest["due"], DAY)

    def test_current_overdue_flag_changes_with_payments_without_rewriting_aging(self):
        today = date.today()
        issued = (today - timedelta(days=3)).isoformat()
        yesterday = (today - timedelta(days=1)).isoformat()
        for n, days in enumerate((-1, 0, 1, None), 1):
            self.post("invoices/time", customer="Studio", worked_on=issued, minutes=60, rate="40", description="Design")
            due = (today + timedelta(days=days)).isoformat() if days is not None else ""
            self.post("invoices/issue", customer="Studio", issued_on=issued, entries=[n],
                      expected_cents=4000, terms="Due on receipt", due=due)

        def check(balance, overdue):
            invoices = {i["id"]: i for i in self.get("invoices")["invoices"]}
            self.assertEqual(invoices[1]["balance"], balance)
            self.assertEqual({k for k, v in invoices.items() if v["overdue"]}, {1} if overdue else set())

        check(4000, True)
        report = "books?start=" + issued + "&end=" + yesterday
        original = self.get(report)["aging"]
        self.assertEqual(next(i["group"] for i in original if i["reference"] == "#1"), "Current")
        for amount, before, after in [("25", 4000, 1500), ("15", 1500, 0)]:
            self.post("invoices/pay", invoice_id=1, paid_on=today.isoformat(), amount=amount, expected_balance=before)
            check(after, bool(after))
            self.assertEqual(self.get(report)["aging"], original)
        self.post("invoices/remove-payment", id=2)
        check(1500, True)
        self.post("invoices/remove-payment", id=1)
        check(4000, True)
        self.post("invoices/void", id=1)
        check(0, False)

    def test_opening_terms_do_not_supply_a_due_date_or_allow_invalid_text(self):
        opening = dict(day="2024-01-31", csv="account,balance,statement\nChecking,100,100\nOwner equity,-100,")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        fields = dict(customer="Studio", amount="40", issued_on="2024-01-01")
        for value in (None, 30, "  ", "a\nb", "bad\x00text", "a" * 501):
            self.post("books/invoice", 400, **fields, reference="A", terms=value)
        self.assertEqual(self.get("invoices")["invoices"], [])
        label = "Net 30 · " + "x" * 491
        self.post("books/invoice", **fields, reference="A", terms=label)
        self.post("books/invoice", **fields, reference="B", due="2024-01-31")
        b, a = self.get("invoices")["invoices"]
        self.assertEqual((a["terms"], a["due"], a["overdue"]), (label, None, False))
        self.assertEqual((b["terms"], b["due"]), (None, "2024-01-31"))
        rows = self.get("books?start=2024-01-01&end=2024-02-01")["aging"]
        self.assertEqual({v["reference"]: v["group"] for v in rows}, {"A": "Missing due date", "B": "1–30"})

    def test_opening_terms_and_disputed_partial_payment_survive_restore(self):
        opening = dict(day="2024-01-31", csv="account,balance,statement\nChecking,100,100\nOwner equity,-100,")
        self.post("books/open", token=self.post("books/start", **opening)["token"], **opening)
        self.post("books/invoice", customer="Studio", reference="W-12", issued_on="2024-01-01",
                  amount="80", disputed=True, terms="Net 30", due="2024-01-31", history="date,amount\n2024-01-22,30")
        copy = self.server.db_path.with_name("disputed.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        self.server.db_path = copy
        openbooks.initialize(copy)
        invoice, = self.get("invoices")["invoices"]
        self.assertTrue(invoice["disputed"])
        self.assertTrue(invoice["overdue"])
        self.assertEqual(invoice["terms"], "Net 30")
        self.assertEqual((invoice["total"], invoice["balance"]), (8000, 5000))
        self.post("invoices/pay", invoice_id=1, amount="50", expected_balance=5000, paid_on="2024-02-01")
        paid, = self.get("invoices")["invoices"]
        self.assertFalse(paid["overdue"])
        self.assertEqual((paid["terms"], paid["balance"]), ("Net 30", 0))

    def test_invoice_due_date_and_aging(self):
        for day, minutes in enumerate((30, 90, 60), 1):
            self.post("invoices/time", customer="Studio", worked_on=f"2024-02-0{day}",
                      minutes=minutes, rate="60", description=f"Task {day}")
        fields = dict(customer="Studio", issued_on="2024-02-04", entries=[1, 2], expected_cents=12000)
        self.post("invoices/issue", 400, due="2024-02-03", **fields)
        self.assertEqual(self.get("invoices")["invoices"], [])
        self.assertEqual(len(self.get("invoices")["unbilled"]), 3)
        self.post("invoices/issue", due="2024-02-08", **fields)
        data = self.get("invoices")
        invoice, = data["invoices"]
        self.assertEqual((invoice["total"], invoice["due"]), (12000, "2024-02-08"))
        self.assertEqual({e["id"] for e in invoice["entries"]}, {1, 2})
        self.assertEqual([e["cents"] for e in data["unbilled"]], [6000])
        for day, group in ((7, "Current"), (8, "Current"), (9, "1–30")):
            row, = self.get(f"books?start=2024-02-01&end=2024-02-0{day}")["aging"]
            self.assertEqual((row["group"], row["cents"]), (group, 12000))
        self.post("invoices/issue", customer="Studio", issued_on=DAY, entries=[3], expected_cents=6000)
        self.assertIn("Missing due date", [r["group"] for r in
                      self.get("books?start=2024-02-01&end=" + DAY)["aging"]])

    def test_receipt_bank_and_manual_expense_count_once(self):
        self.api("POST", expense(amount="25"), status=201)
        self.upload(f"{DAY},Card purchase,-25")
        self.post("bank/decide", id=1, kind="match", target=1)
        self.post("receipts/add", vendor="Store", paid_on=DAY, amount="25")
        self.assertEqual(self.get("receipts")["receipts"][0]["choices"][0]["id"], 1)
        self.post("receipts/link", id=1, kind="match", expense_id=1)
        self.post("receipts/link", id=1, kind="create", category="Meals", status=400)
        self.post("receipts/unlink", id=1, expense_id=1)
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 2500})
        self.assertEqual(self.get("bank")["lines"][0]["kind"], "match")

    def test_multiple_possible_receipt_matches_need_an_explicit_choice(self):
        for name in ["Bistro", "Workshop"]:
            self.api("POST", expense(payee=name), status=201)
        self.post("receipts/add", vendor="Bistro", paid_on=DAY, amount="12.50")
        possible = self.get("receipts")["receipts"][0]
        self.assertEqual(len(possible["choices"]), 2)
        self.assertIsNone(possible["expense_id"])
        self.post("receipts/link", id=1, kind="match", status=400)
        self.post("receipts/link", id=1, kind="match", expense_id=2)
        self.post("receipts/add", vendor="Workshop", paid_on=DAY, amount="12.50")
        self.post("receipts/link", id=2, kind="match", expense_id=2, status=400)
        self.post("receipts/link", id=2, kind="create", category="Other", reviewed_matches=[1], status=400)
        self.post("receipts/link", id=2, kind="create", category="Other", reviewed_matches=[1], reviewed_linked=[2])
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 3750})

    def test_receipt_created_while_bank_review_is_open(self):
        self.upload(f"{DAY},Lunch,-18.75")
        self.post("receipts/add", vendor="Lunch", paid_on=DAY, amount="18.75")
        self.assertEqual(self.get("bank?id=1")["match"], [])
        self.post("receipts/link", id=1, kind="create", category="Meals")
        self.post("bank/decide", id=1, kind="create", payee="Lunch", category="Meals",
                  reviewed_matches=[], status=400)
        self.assertEqual(self.get("bank?id=1")["match"][0]["id"], 1)
        self.post("bank/decide", id=1, kind="match", target=1)
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1875})

    def test_bank_expense_created_while_receipt_review_is_open(self):
        self.upload(f"{DAY},Lunch,-18.75")
        self.post("receipts/add", vendor="Lunch", paid_on=DAY, amount="18.75")
        self.assertEqual(self.get("receipts")["receipts"][0]["choices"], [])
        self.post("bank/decide", id=1, kind="create", payee="Lunch", category="Meals")
        self.post("receipts/link", id=1, kind="create", category="Meals", reviewed_matches=[], status=400)
        self.assertEqual(self.get("receipts")["receipts"][0]["choices"][0]["id"], 1)
        self.post("receipts/link", id=1, kind="match", expense_id=1)
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1875})

    def test_bank_review_distinguishes_replaced_match_from_same_amount_purchase(self):
        self.api("POST", expense(amount="25"), status=201)
        self.upload(f"{DAY},A,-25\n{DAY},B,-25")
        self.assertEqual([e["id"] for e in self.get("bank?id=2")["match"]], [1])
        self.post("bank/decide", id=1, kind="match", target=1)
        self.api("POST", expense(amount="25"), status=201)
        fields = dict(id=2, kind="create", payee="B", category="Other")
        self.post("bank/decide", **fields, reviewed_matches=[1], status=400)
        self.post("bank/decide", **fields, reviewed_matches=[2])
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 7500})

    def test_bank_undo_requires_unlinking_receipt_first(self):
        self.upload(f"{DAY},Office,-2.50")
        self.post("bank/decide", kind="create", id=1, payee="Office", category="Other")
        self.post("receipts/add", vendor="Office", paid_on=DAY, amount="2.50")
        self.post("receipts/link", kind="match", id=1, expense_id=1)
        self.post("bank/undo", decision_id=1, status=400)
        self.post("receipts/unlink", id=1, expense_id=1)
        self.post("bank/undo", decision_id=1)
        self.assertEqual(self.get("receipts")["receipts"][0]["choices"], [])

    def test_file_roundtrip_and_invalid_receipt_rejection(self):
        fields = {"vendor": "Vendor", "paid_on": DAY, "amount": "22.05"}
        for bad in ["broken", base64.b64encode(b"<html>").decode(), 123]:
            self.post("receipts/add", **fields, file=bad, status=400)
        content = b"%PDF-1.4\n%example\n%%EOF"
        encoded = base64.b64encode(content).decode()
        self.post("receipts/add", **fields, file=encoded)
        self.post("receipts/add", **fields, file=encoded, status=400)
        self.assertNotIn("attachment", self.get("receipts")["receipts"][0])
        with closing(HTTPConnection("127.0.0.1", self.port)) as client:
            client.request("GET", "/api/receipts/file?id=1")
            response = client.getresponse()
            self.assertIn("attachment", response.getheader("Content-Disposition"))
            self.assertEqual(response.read(), content)
        self.api("GET", headers={"Origin": "https://example.org"}, path="/api/receipts/file?id=1", status=403)

    def test_rules_are_exact_debit_only_account_specific_and_optional(self):
        self.upload(f"{DAY},Store,-8\n{DAY},Store,8\n{DAY},Store annex,-9")
        self.upload(f"{DAY},Store,-8", "Savings")
        rule = {"account": "Checking", "memo": "  STORE ", "category": "Software"}
        self.post("rules/save", **rule)
        self.post("rules/save", **rule, status=400)
        lines = self.get("bank")["lines"]
        self.assertEqual([r.get("suggested") for r in lines], ["Software", None, None, None])
        self.assertEqual(self.api("GET")["totals"], {})
        self.post("bank/decide", kind="create", id=1, payee="Store", category="Other")
        self.post("rules/save", id=1, **{**rule, "category": "Meals"})
        self.post("rules/remove", id=2)
        self.assertEqual(self.api("GET")["expenses"][0]["category"], "Other")
        self.assertEqual(self.get("rules")["rules"], [])

    def test_confirmed_category_rule_survives_edits_removal_restore_and_undo(self):
        self.post("rules/save", account="Checking", memo="Cafe", category="Meals")
        self.upload(f"{DAY},CAFE,-18")
        line, = self.get("bank")["lines"]
        self.assertEqual((line["suggested_rule_id"], line["suggested"]), (1, "Meals"))
        self.post("bank/decide", id=1, kind="create", payee="Cafe", category="Meals",
                  category_rule_id=line["suggested_rule_id"])
        self.api("PATCH", {"id": 1, "category": "Other"})
        self.post("rules/save", id=1, account="Checking", memo="Cafe", category="Travel")
        self.post("rules/remove", id=2)
        copy = self.server.db_path.with_suffix(".restored")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as restored:
            db.backup(restored)
        self.server.db_path = copy
        openbooks.initialize(copy)
        line, = self.get("bank")["lines"]
        self.assertEqual((line["category"], line["memo"], line["automatic"]), ("Other", "CAFE", None))
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1800})
        expected = dict(category_rule_id=1, rule_account="Checking", rule_memo="Cafe", rule_category="Meals")
        self.assertEqual({key: line[key] for key in expected}, expected)
        self.post("bank/undo", decision_id=line["decision_id"])
        self.assertEqual(self.api("GET")["totals"], {})
        self.assertIsNone(self.get("bank")["lines"][0]["category_rule_id"])
        removed, created = self.get("activity?entity=bank_decisions&q=Cafe")["events"]
        self.assertEqual((created["actor"], created["action"], removed["action"]), ("Manual", "insert", "delete"))
        self.assertEqual(created["after_data"], removed["before_data"])
        self.assertEqual({key: created["after_data"][key] for key in expected}, expected)

    def test_only_the_current_matching_debit_rule_can_be_confirmed(self):
        rule = dict(account="Checking", memo="Cafe", category="Meals")
        self.post("rules/save", **rule)
        self.upload(f"{DAY},Cafe,-18\n{DAY},Cafe,18\n{DAY},Cafe annex,-19")
        self.upload(f"{DAY},Cafe,-20", "Savings")
        fields = dict(kind="create", payee="Cafe", category="Meals", category_rule_id=1)
        for change in (dict(id=1, category="Other"), dict(id=2, kind="refund", account="Meals"),
                       dict(id=3), dict(id=4), dict(id=1, category_rule_id=True)):
            self.post("bank/decide", status=400, **{**fields, **change})
        self.post("rules/remove", id=1)
        self.post("bank/decide", status=400, id=1, **fields)
        self.post("rules/save", **rule)
        self.post("bank/decide", status=400, id=1, **fields)
        self.assertEqual(self.get("activity?entity=bank_decisions")["events"], [])
        self.assertEqual(self.api("GET")["totals"], {})
        self.post("bank/decide", id=1, kind="create", payee="Cafe", category="Meals")
        self.assertIsNone(self.get("bank")["lines"][0]["category_rule_id"])

    def test_conflicting_rule_edit_preserves_both_rules(self):
        for memo in ("One", "Two"):
            self.post("rules/save", account="Checking", memo=memo, category="Travel")
        self.post("rules/save", account="Checking", memo="two", category="Other", id=1, status=400)
        self.assertEqual(len(self.get("rules")["rules"]), 2)

    def test_time_and_payment_lifecycle(self):
        self.invoice()
        self.post("invoices/issue", customer="Studio", issued_on=DAY, entries=[1], expected_cents=12000, status=400)
        self.post("invoices/time", id=1, customer="Studio", worked_on=DAY, description="Edit",
                  minutes=12, rate="3", status=400)
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="50", expected_balance=12000)
        self.upload(f"{DAY},Customer deposit,50")
        self.assertEqual(self.get("bank?id=1")["payment"][0]["invoice_id"], 1)
        self.post("bank/decide", id=1, kind="payment", target=1)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 7000)
        self.post("invoices/remove-payment", id=1, status=400)
        self.post("invoices/void", id=1, status=400)
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="70.01", expected_balance=7000, status=400)
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="70", expected_balance=7000)
        self.post("bank/undo", deposit_id=1)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 0)
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.assertEqual(self.api("GET")["totals"], {})
        self.post("invoices/remove-payment", id=2)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 7000)

    def test_time_rounding_validation_and_void(self):
        self.invoice()
        self.post("invoices/void", id=1)
        work = dict(customer="Studio", worked_on=DAY, description="Correction", rate="1.05", minutes=30)
        self.post("invoices/time", id=1, **work)
        self.assertEqual(self.get("invoices")["unbilled"][0]["cents"], 53)
        fields = dict(customer="Studio", issued_on=DAY, entries=[1], revisions={"1": 2}, expected_cents=53)
        for change in [{"customer": "Other"}, {"issued_on": "2024-02-28"}, {"expected_cents": 45},
                       {"entries": [1, 1]}, {"entries": [1, 999]}]:
            self.post("invoices/issue", **{**fields, **change}, status=400)
        self.assertEqual(len(self.get("invoices")["invoices"]), 1)
        self.post("invoices/issue", **fields)
        new, original = self.get("invoices")["invoices"]
        self.assertEqual((new["total"], original["total"], original["balance"]), (53, 12000, 0))
        self.assertEqual(original["entries"][0]["description"], "Design")
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="0.50", expected_balance=0, status=400)
        self.post("invoices/pay", invoice_id=2, paid_on="2024-02-28", amount="0.50", expected_balance=53, status=400)

    def test_line_services_stay_with_the_work_after_void_and_rebilling(self):
        work = dict(customer="Fir Studio", worked_on=DAY, minutes=60, rate="40")
        rows = [("North", "Design", "Same"), ("South", "Design", "Same"),
                ("West", "Initial review", ""), ("West", "Final review", ""), ("", "", "Same")]
        for label, service, description in rows:
            self.post("invoices/time", **work, description=description, blank_description=not description,
                      service_customer_label=label, service=service)

        def details(lines):
            return [(t["service_customer_label"], t["service"], t["description"]) for t in lines]

        self.assertEqual(details(self.get("invoices")["unbilled"]), rows[::-1])
        issue = dict(issued_on=DAY, customer="Fir Studio", entries=[1, 2, 3, 4, 5], expected_cents=20000)
        self.post("invoices/issue", 400, **dict(issue, customer="North"))
        self.post("invoices/issue", **issue)
        self.post("invoices/void", id=1)
        self.assertEqual(details(self.get("invoices")["unbilled"]), rows[::-1])
        # The same total cannot authorize an invoice with a different project or service.
        edit = dict(work, description="Same", id=1)
        self.post("invoices/time", **edit, revision=1, service_customer_label="East")
        self.post("invoices/issue", 400, **issue)
        self.post("invoices/time", **edit, revision=2, service="Review")
        self.post("invoices/issue", 400, **issue, revisions={"1": 2})
        self.post("invoices/issue", **issue, revisions={"1": 3})
        copy = self.server.db_path.with_name("service-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        self.server.db_path = copy
        openbooks.initialize(copy)
        latest, original = self.get("invoices")["invoices"]
        self.assertEqual(details(original["entries"]), rows)
        self.assertEqual(details(latest["entries"]), [("East", "Review", "Same"), *rows[1:]])
        self.assertEqual((original["balance"], latest["balance"], latest["income"]), (0, 20000, "Services"))
        due, = self.get("books?start=2024-02-01&end=" + DAY)["aging"]
        self.assertEqual((due["customer"], due["cents"]), ("Fir Studio", 20000))

    def test_service_fields_validate_without_truncation_and_clear_independently(self):
        work = dict(customer="Studio", worked_on=DAY, minutes=60, rate="40", description="Review")
        name = " " + "🌲" * 498 + " "
        self.post("invoices/time", **work, service_customer_label=name, service="Final")
        for key in ("service", "service_customer_label"):
            for bad in (True, 1, None, [], "A\x00B", "A\nB", "A\rB", " ", name + "x"):
                self.post("invoices/time", 400, **work, id=1, revision=1, **{key: bad})
        self.post("invoices/time", **work, id=1, revision=1, service="")
        item, = self.get("invoices")["unbilled"]
        self.assertEqual((item["service_customer_label"], item["service"], item["revision"]), (name, "", 2))
        self.post("invoices/time", **work, id=1, revision=2, service_customer_label="", service=name)
        item, = self.get("invoices")["unbilled"]
        self.assertEqual((item["service_customer_label"], item["service"]), ("", name))

    def test_invoice_positions_survive_void_reuse_and_recovery(self):
        base = dict(customer="Studio", minutes=60, rate="40")
        for day, label in [(DAY, "Same"), ("2024-01-22", ""), (DAY, "Same"), ("2024-01-22", "")]:
            self.post("invoices/time", **base, worked_on=day, description=label, blank_description=not label)

        def ids(view):
            return [t["id"] for t in view]

        first, second = [2, 1, 4, 3], [1, 3, 4, 2]
        self.assertEqual(ids(self.get("invoices")["unbilled"]), [3, 1, 4, 2])
        issue = dict(customer="Studio", issued_on=DAY, expected_cents=16000)
        self.post("invoices/issue", 400, entries=[2, 1, 4, 2], **issue)
        self.post("invoices/issue", entries=first, **issue)
        self.assertEqual(ids(self.get("invoices")["invoices"][0]["entries"]), first)
        self.post("invoices/void", id=1)
        self.assertEqual(ids(self.get("invoices")["unbilled"]), [3, 1, 4, 2])
        self.post("invoices/time", id=2, revision=1, **base, worked_on=DAY, description="Updated")
        self.post("invoices/issue", 400, entries=second, **issue)
        self.post("invoices/issue", entries=second, revisions={"2": 2}, **issue)
        self.post("invoices/pay", invoice_id=2, expected_balance=16000, paid_on=DAY, amount="40")
        restored = self.server.db_path.with_name("ordered-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(restored)) as dst:
            src.backup(dst)
        self.server.db_path = restored
        for _ in range(2):
            openbooks.initialize(restored)
            by_id = {row["id"]: row for row in self.get("invoices")["invoices"]}
            self.assertEqual(ids(by_id[1]["entries"]), first)
            self.assertEqual(ids(by_id[2]["entries"]), second)
            self.assertEqual(by_id[1]["entries"][0]["description"], "")
            self.assertEqual(by_id[2]["entries"][-1]["description"], "Updated")
            self.assertEqual((by_id[1]["balance"], by_id[2]["balance"]), (0, 12000))
            self.assertEqual(by_id[2]["payments"][0]["cents"], 4000)

    def test_changed_hours_with_the_same_total_need_another_review(self):
        work = dict(customer="Studio", worked_on=DAY, description="Design", minutes=120, rate="60")
        for _ in range(2):
            self.post("invoices/time", **work)
        invoice = dict(customer="Studio", issued_on=DAY, entries=[1, 2], revisions={"1": 1, "2": 1},
                       expected_cents=24000)
        self.post("invoices/time", id=2, revision=1, **{**work, "minutes": 60, "rate": "120"})
        self.post("invoices/issue", **invoice, status=400)
        self.post("invoices/time", id=2, revision=1, **work, status=400)
        state = self.get("invoices")
        self.assertEqual(state["invoices"], [])
        self.assertEqual(len(state["unbilled"]), 2)
        invoice["revisions"] = {str(t["id"]): t["revision"] for t in state["unbilled"]}
        self.post("invoices/issue", **invoice)
        issued = self.get("invoices")["invoices"][0]
        self.assertEqual(issued["total"], 24000)
        self.assertEqual(sorted(t["minutes"] for t in issued["entries"]), [60, 120])

    def test_upgrade_keeps_existing_time_and_does_not_reset_edits(self):
        path = self.server.db_path.with_name("previous-billing.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE time_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT, worked_on TEXT,
                    description TEXT, minutes INTEGER, rate INTEGER, cents INTEGER, invoice_id INTEGER
                )
            """)
            db.execute("INSERT INTO time_entries VALUES (7, 'Studio', ?, 'Design', 60, 5000, 5000, NULL)", (DAY,))
        self.server.db_path = path
        openbooks.initialize(path)
        entry = self.get("invoices")["unbilled"][0]
        self.assertEqual((entry["id"], entry["revision"], entry["cents"]), (7, 1, 5000))
        self.assertEqual((entry["service_customer_label"], entry["service"]), ("", ""))
        self.post("invoices/time", id=7, revision=1, customer="Studio", worked_on=DAY,
                  description="Correction", minutes=90, rate="50")
        openbooks.initialize(path)
        edited = self.get("invoices")["unbilled"][0]
        self.assertEqual((edited["id"], edited["revision"], edited["cents"]), (7, 2, 7500))

    def test_parallel_partial_payments_require_a_fresh_balance_for_the_second(self):
        self.invoice()
        fields = dict(invoice_id=1, paid_on=DAY, amount="50")
        def pay(_):
            return self.post("invoices/pay", **fields, expected_balance=12000, status=None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(pay, range(2))), [200, 400])
        invoice = self.get("invoices")["invoices"][0]
        self.assertEqual((invoice["balance"], len(invoice["payments"])), (7000, 1))
        self.post("invoices/pay", **fields, status=400)
        self.post("invoices/pay", **fields, expected_balance=7000)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 2000)

    def test_parallel_payments_and_deposit_match_do_not_double_count(self):
        self.invoice()
        def pay(_):
            return self.post("invoices/pay", paid_on=DAY, amount="80", invoice_id=1, expected_balance=12000, status=None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(pay, range(2))), [200, 400])
        self.upload(f"{DAY},A,80\n{DAY},B,80")
        def match(line):
            return self.post("bank/decide", id=line, kind="payment", target=1, status=None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(match, (1, 2))), [200, 400])
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 4000)

    def test_statement_difference_carry_forward_and_latest_reopen(self):
        self.upload(f"{DAY},A,200\n{DAY},B,-75\n{DAY},C,-20")
        self.upload(f"{DAY},D,-200", "Savings")
        self.post("bank/decide", kind="transfer", id=1, target=4)
        for line in (2, 3):
            self.post("bank/decide", kind="create", payee="Store", category="Other", id=line)
        fields = dict(account="Checking", ended_on=DAY, opening="1000", closing="1125", entries=[1, 2])
        for change in [{"closing": "1125.01"}, {"entries": [1, 2, 2]}, {"entries": [4]},
                       {"ended_on": "2024-02-28"}, {"account": "Savings"}]:
            self.post("reconcile/finish", **{**fields, **change}, status=400)
        self.post("reconcile/finish", **fields)
        self.post("bank/undo", decision_id=1, status=400)
        pending = [r for r in self.get("reconcile")["lines"] if not r["statement_id"]]
        self.assertEqual([r["cents"] for r in pending], [-2000])
        fields.update(ended_on="2024-03-31", entries=[3], closing="1105")
        self.post("reconcile/finish", **fields, status=400)
        fields.update(opening="1125")
        self.post("reconcile/finish", **fields)
        self.post("reconcile/reopen", account="Checking", id=1, status=400)
        self.post("reconcile/reopen", account="Checking", id=2)
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", decision_id=1)

    def test_reconciled_deposit_cannot_be_unmatched(self):
        self.invoice()
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="50", expected_balance=12000)
        self.upload(f"{DAY},Funds,50")
        self.post("bank/decide", id=1, kind="payment", target=1)
        self.post("reconcile/finish", account="Checking", ended_on=DAY, opening="-50.00", closing="0", entries=[1])
        self.post("bank/undo", deposit_id=1, status=400)
        self.assertEqual(self.get("bank")["lines"][0]["locked"], 1)
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", deposit_id=1)

    def test_report_includes_endpoints_and_excludes_transfers_and_sales(self):
        for day, amount in [("2023-12-31", "30"), ("2024-01-01", "45"), ("2024-01-02", "1")]:
            self.api("POST", expense(paid_on=day, amount=amount, category="Software"), status=201)
        self.upload("2023-12-31,Debit,-500")
        self.upload("2023-12-31,Credit,500", "Savings")
        self.post("bank/decide", id=1, kind="transfer", target=2)
        self.invoice()
        self.post("invoices/pay", invoice_id=1, paid_on=DAY, amount="120", expected_balance=12000)
        report = self.get("reports?start=2023-12-31&end=2024-01-01")
        self.assertEqual(report["categories_total"], {"Software": 7500})
        self.assertEqual(report["total"], sum(r["cents"] for r in report["expenses"]))
        self.assertEqual(self.get("reports?start=2023-12-31&end=2024-02-29")["total"], 7600)
        self.api("GET", path="/api/reports?start=2024-01-02&end=2024-01-01", status=400)

    def test_demo_restarts_preserve_user_changes(self):
        path = self.server.db_path
        openbooks.initialize(path, demo=True)
        self.post("rules/remove", id=1)
        openbooks.initialize(path, demo=True)
        self.assertEqual(len(self.get("receipts")["receipts"]), 1)
        self.assertEqual(len(self.get("invoices")["unbilled"]), 1)
        self.assertEqual(self.get("rules")["rules"], [])
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
