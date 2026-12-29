import base64
import sqlite3
from contextlib import closing

import ledger
import openbooks
from test_openbooks import LocalServer, expense

DAY = "2024-02-29"
CHART = """code,name,type,parent,active
bank2,Checking,bank,,yes
store,Workshop,expense,,yes
north,North,expense,,yes
ns,Supplies,expense,north,yes
ss,Supplies,expense,store,yes
card1,Company card,card,,yes
old,Retired,bank,,no"""


class BooksTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def post(self, path, status=200, **fields):
        return self.api("POST", fields, status=status, path="/api/" + path)

    def books(self):
        return self.get("books?start=2024-01-01&end=2024-12-31")

    def upload(self, rows, account="Checking", status=200):
        return self.post("bank/import", status, account=account, csv="date,description,amount,id\n" + rows)

    def mapping(self, text=CHART):
        plan = self.post("books/preview", csv=text)
        self.assertFalse(plan["errors"])
        self.post("books/chart", csv=text, token=plan["token"])
        return plan

    def test_identity_preview_and_repeat(self):
        preview = self.mapping()
        self.assertTrue(preview["rows"][0]["duplicate"])
        self.assertEqual(self.mapping()["rows"][1]["action"], "Unchanged")
        self.assertNotIn("old", self.books()["accounts"])
        self.upload(f"{DAY},Cafe,-35.00,one", "bank2")
        self.post("bank/decide", kind="create", id=1, category="ss", payee="Shop")
        self.mapping(CHART.replace("Checking", "New title"))
        view = self.books()
        self.assertEqual(view["labels"]["bank2"], "New title [bank2]")
        self.assertNotEqual(view["labels"]["ns"], view["labels"]["ss"])
        self.assertEqual({r["account"]: r["cents"] for r in view["entries"]}, {"bank2": -3500, "ss": 3500})
        for text in [CHART.replace("bank2,Checking,bank", "bank2,Checking,other"),
                     CHART.replace("north,yes", "ns,yes")]:
            bad = self.post("books/preview", csv=text)
            self.assertTrue(bad["errors"])
            self.post("books/chart", 400, csv=text, token=bad["token"])
        self.post("books/chart", 400, csv=CHART, token=preview["token"])

    def test_receipt_choices_and_links_keep_codes_when_parent_names_change(self):
        self.mapping()
        for category in ("ns", "ss"):
            self.api("POST", expense(category=category, amount="16"), status=201)
        self.post("receipts/add", vendor="Shop", paid_on=DAY, amount="16")
        view = self.get("receipts")
        pending, = view["receipts"]
        self.assertEqual([view["labels"][e["category"]] for e in pending["choices"]],
                         ["North / Supplies [ns]", "Workshop / Supplies [ss]"])
        self.post("receipts/link", id=1, kind="match", expense_id=2)
        self.mapping(CHART.replace("Workshop", "Studio").replace("store,yes", "store,no"))
        view = self.get("receipts")
        linked, = view["receipts"]
        self.assertEqual((linked["expense_id"], linked["category"]), (2, "ss"))
        self.assertNotIn("ss", view["categories"])
        self.assertEqual(view["labels"]["ss"], "Studio / Supplies [ss]")

    def test_balance_reversal_and_lock(self):
        with closing(sqlite3.connect(self.server.db_path)) as db:
            with self.assertRaises(ValueError):
                ledger.post(db, "Test", DAY, "", "Test", {"Meals": 3500, "Checking": -3499})
            self.assertEqual(db.execute("SELECT count(*) FROM journal").fetchone()[0], 0)
        self.upload(f"{DAY},Paper,-35,id")
        self.post("bank/decide", kind="create", id=1, category="Other", payee="Paper")
        self.api("PATCH", {"id": 1, "category": "Software"})
        self.post("reconcile/finish", account="Checking", ended_on=DAY, opening="35", closing="0", entries=[1])
        self.api("PATCH", {"id": 1, "category": "Rent"}, status=400)
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("bank/undo", decision_id=1)
        rows = self.books()["entries"]
        self.assertEqual(len(rows), 8)
        self.assertEqual(sum(bool(r["reversal_of"]) for r in rows), 4)
        for key in ("Checking", "Software", "Other"):
            self.assertEqual(sum(r["cents"] for r in rows if r["account"] == key), 0)

    def test_reconciled_category_correction_survives_restore_without_bank_movement(self):
        self.mapping("code,name,type,parent,active,source_id,section\nfees,Fees,expense,,yes,fees,other_expense")
        self.upload(f"{DAY},Cafe,-18,d1")
        self.post("rules/save", account="Checking", memo="Cafe", category="Meals")
        self.post("bank/decide", kind="create", id=1, category="Meals", payee="", category_rule_id=1)
        self.post("receipts/add", vendor="Cafe", amount="18", paid_on=DAY)
        self.post("receipts/link", kind="match", id=1, expense_id=1)
        self.post("reconcile/finish", account="Checking", ended_on=DAY, opening="18", closing="0", entries=[1],
                  start="2024-02-01", outflow="18", inflow="0", count=1)
        self.post("reconcile/finish", account="Checking", ended_on="2024-03-31", opening="0", closing="0", entries=[])
        statement = self.get("reconcile")
        original = self.books()["entries"]
        row, = self.api("GET")["expenses"]
        self.assertEqual((row["statement_id"], row["statement_account"], row["ended_on"]), (1, "Checking", DAY))
        change = dict(id=1, statement_id=1, previous="Meals", category="fees")
        self.post("books/reclassify", **change)
        self.post("books/reclassify", status=400, **change)
        self.api("PATCH", {"id": 1, "category": "Travel"}, status=400)
        self.post("bank/undo", decision_id=1, status=400)

        copy = self.server.db_path.with_suffix(".restored")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as restored:
            db.backup(restored)
        self.server.db_path = copy
        openbooks.initialize(copy)
        self.assertEqual(self.get("reconcile"), statement)
        self.assertEqual(self.get("receipts")["receipts"][0]["expense_id"], 1)
        bank, = self.get("bank")["lines"]
        self.assertEqual((bank["locked"], bank["rule_category"], bank["category"]), (1, "Meals", "fees"))
        self.assertEqual(self.get(f"reports?start={DAY}&end={DAY}")["categories_total"], {"fees": 1800})
        book = self.books()
        self.assertEqual(book["entries"][2:], original)
        self.assertEqual([(r["day"], r["account"], r["cents"]) for r in book["entries"][:2]],
                         [(DAY, "fees", 1800), (DAY, "Meals", -1800)])
        self.assertIn("Statement #1", book["entries"][0]["reason"])
        self.assertEqual(book["financials"]["sections"]["other_expense"], 1800)
        self.assertEqual(book["financials"]["sections"]["expense"], 0)
        self.assertEqual(book["financials"]["profit"], -1800)
        event, = self.get("activity?entity=expenses&action=update")["events"]
        self.assertEqual((event["before_data"]["category"], event["after_data"]["category"]), ("Meals", "fees"))

    def test_reclassification_requires_current_statement_and_only_moves_expenses(self):
        self.upload(f"{DAY},Shop,-35,d1")
        self.post("bank/decide", kind="create", id=1, category="Other", payee="Shop")
        change = dict(id=1, statement_id=1, previous="Other", category="Rent")
        self.post("books/reclassify", status=400, **change)
        close = dict(account="Checking", ended_on=DAY, opening="35", closing="0", entries=[1])
        self.post("reconcile/finish", **close)
        for invalid in (dict(category="Checking"), dict(category="Other"), dict(statement_id=True),
                        dict(statement_id=2), dict(previous="Travel"), dict(id=True), dict(amount="1")):
            self.post("books/reclassify", status=400, **{**change, **invalid})
        self.assertEqual(len(self.books()["entries"]), 2)
        self.post("reconcile/reopen", account="Checking", id=1)
        self.post("reconcile/finish", **close)
        self.post("books/reclassify", status=400, **change)
        for previous, new in (("Other", "Meals"), ("Meals", "Travel"), ("Travel", "Other"), ("Other", "Rent")):
            self.post("books/reclassify", id=1, statement_id=2, previous=previous, category=new)
            self.assertEqual(self.get(f"reports?start={DAY}&end={DAY}")["categories_total"], {new: 3500})
            rows = self.books()["entries"]
            self.assertEqual([r["cents"] for r in rows if r["account"] == "Checking"], [-3500])
            self.assertEqual(sum(r["cents"] for r in rows if r["account"] == new), 3500)
            self.assertEqual(sum(r["cents"] for r in rows), 0)
        self.post("reconcile/reopen", account="Checking", id=2)
        self.post("bank/undo", decision_id=1)
        rows = self.books()["entries"]
        for account in {r["account"] for r in rows}:
            self.assertEqual(sum(r["cents"] for r in rows if r["account"] == account), 0)

    def test_reconciled_card_match_keeps_items_and_uses_purchase_date(self):
        self.mapping()
        items = [dict(description="Paper", amount="10"), dict(description="Ink", amount="2.50")]
        self.api("POST", expense(items=items), status=201)
        self.upload("2024-03-01,Shop,-12.50,d1", account="card1")
        self.post("bank/decide", id=1, kind="match", target=1, near=True)
        self.post("reconcile/finish", account="card1", ended_on="2024-03-31", opening="0",
                  closing="-12.50", entries=[1])
        before, = self.api("GET")["expenses"]
        self.post("books/reclassify", id=1, statement_id=before["statement_id"], previous="Meals", category="store")
        self.assertEqual(self.api("GET")["expenses"], [{**before, "category": "store"}])
        self.assertEqual(self.get(f"reports?start={DAY}&end={DAY}")["categories_total"], {"store": 1250})
        self.assertEqual(self.get("reports?start=2024-03-01&end=2024-03-31")["total"], 0)
        self.assertEqual([r["cents"] for r in self.books()["entries"] if r["account"] == "card1"], [-1250])
        self.post("reconcile/reopen", account="card1", id=1)
        self.post("bank/undo", decision_id=1)
        self.assertEqual(self.api("GET")["expenses"][0]["category"], "store")
        self.assertEqual(self.books()["financials"]["expense"], 1250)

    def test_unassigned_and_backfill(self):
        self.api("POST", expense(amount="12"), status=201)
        self.assertEqual(len(self.books()["unassigned"]), 1)
        self.post("books/fund", account="Checking", id=1)
        self.upload(f"{DAY},Cafe,-12,a", "Savings")
        self.post("bank/decide", 400, kind="match", id=1, target=1)
        self.upload(f"{DAY},Cafe,-12,b")
        self.post("bank/decide", kind="match", id=2, target=1)
        before = self.books()
        self.assertEqual(before["unassigned"], [])
        self.assertEqual(len(before["entries"]), 6)
        self.post("books/fund", 400, id=1, previous="Checking")
        openbooks.initialize(self.server.db_path)
        self.assertEqual(before, self.books())

    def opening(self, csv="Checking,940,1000\nSavings,100,100\nOwner equity,-1040,",
                carry="account,reference,amount\nChecking,old-1,-60"):
        fields = dict(day="2024-01-31", csv="account,balance,statement\n" + csv, carry=carry)
        plan = self.post("books/start", **fields)
        for _ in range(2):
            self.post("books/open", **fields, token=plan["token"])
        self.assertTrue(self.post("books/start", **fields)["saved"])

    def test_opening_rejects_unknown_unbalanced_or_overlapping_rows(self):
        for text in ("BankX,10,10\nOwner equity,-10,", "Checking,10,10\nOwner equity,-9.99,",
                     "Checking,10,10.01\nOwner equity,-10,"):
            self.post("books/start", 400, day="2024-01-31", csv="account,balance,statement\n" + text)
        self.assertFalse(self.books()["entries"])
        self.opening()
        self.upload("2024-01-31,Old row,25.00,old", status=400)
        self.assertFalse(self.get("bank")["lines"])
        self.assertEqual(len(self.books()["entries"]), 3)
        self.post("reconcile/finish", 400, ended_on=DAY, closing="940", opening="940",
                  entries=[], account="Checking")

    def prior_invoice(self):
        fields = dict(customer="Studio", reference="INV-12", amount="100", issued_on="2024-01-01",
                      due="2024-01-31", history="date,amount\n2024-01-20,30")
        self.post("books/invoice", **fields)
        self.post("books/invoice", 400, **fields)
        self.post("invoices/pay", invoice_id=1, expected_balance=7000, paid_on="2024-02-10", amount="20")

    def test_aging_after_payment_preserves_earlier_balance_and_flags_review(self):
        self.opening()
        self.prior_invoice()
        self.post("books/invoice", customer="Other", reference="INV-13", amount="2",
                  issued_on="2024-01-30", disputed=True)
        for end, cents, group in (("2024-01-31", 7000, "Current"), ("2024-02-15", 5000, "1–30"),
                                  ("2024-03-15", 5000, "31–60"), ("2024-04-01", 5000, "61–90"),
                                  ("2024-06-30", 5000, "Over 90")):
            report = self.get("books?start=2024-01-01&end=" + end)
            first = next(r for r in report["aging"] if r["reference"] == "INV-12")
            self.assertEqual((first["cents"], first["group"]), (cents, group))
            self.assertEqual(report["financials"]["income"], 0 if end == "2024-01-31" else 2000)
            self.assertTrue(any(r["disputed"] and r["group"] == "Missing due date" for r in report["aging"]))

    def test_independent_statement_totals_and_pending_explanation(self):
        fields = dict(account="Checking", ended_on=DAY, opening="0", closing="0", entries=[],
                      start="2024-02-01", count=2, outflow="42", inflow="42")
        self.post("reconcile/finish", 400, **fields)
        self.upload(f"{DAY},A,-42,a\n{DAY},B,42,b")
        fields.update(count=0, outflow="0", inflow="0")
        self.post("reconcile/finish", 400, **fields)
        self.post("reconcile/finish", **fields, note="Both pending entries appear on the next statement")
        history = self.get("reconcile")["history"][0]
        self.assertEqual((history["checked"], history["deferred"]), (0, "1, 2"))
        self.post("reconcile/finish", 400, **{**fields, "start": "2024-03-02", "ended_on": "2024-03-31"},
                  note="Test gap")

    def test_one_month_and_restore(self):
        self.mapping()
        self.opening()
        self.prior_invoice()
        evidence = b"%PDF-1.4 fictional invoice"
        self.post("receipts/add", vendor="Paper", amount="20", paid_on="2024-02-09",
                  file=base64.b64encode(evidence).decode())
        self.post("receipts/link", id=1, kind="create", category="Other")
        checking = """2024-02-01,Earlier check,-60,a
2024-02-10,Studio,20,b
2024-02-11,Capital,150,c
2024-02-12,Draw,-40,d
2024-02-13,Paper,-20,e
2024-02-14,Card,-50,f
2024-02-15,Savings,-200,g"""
        self.upload(checking)
        self.assertEqual(self.upload(checking)["added"], 0)
        self.upload("2024-02-03,Shop,-80,h\n2024-02-07,Return,15,i\n2024-02-14,Card,50,j", "card1")
        self.upload("2024-02-16,Savings,200,k\n2024-02-28,Interest,8.65,l", "Savings")
        def decide(key, kind, **fields):
            self.post("bank/decide", id=key, kind=kind, **fields)
        decide(1, "carry", ref="old-1")
        decide(2, "payment", target=1)
        decide(3, "owner", account="Owner equity")
        decide(4, "owner", account="Owner equity")
        self.assertFalse(self.get("bank?id=5")["match"])
        self.assertEqual(self.get("bank?id=5&near=1")["match"][0]["paid_on"], "2024-02-09")
        decide(5, "match", near=True, target=1)
        decide(6, "transfer", target=10)
        decide(7, "transfer", near=True, target=11)
        decide(8, "create", category="Software", payee="Shop")
        decide(9, "refund", account="Software")
        decide(12, "income", account="Interest")
        for account, start, end, ids, debit, credit in (
                ("Checking", "1000", "800", list(range(1, 8)), "370", "170"),
                ("card1", "0", "-15", [8, 9, 10], "80", "65"),
                ("Savings", "100", "308.65", [11, 12], "0", "208.65")):
            self.post("reconcile/finish", account=account, opening=start, closing=end, ended_on=DAY,
                      entries=ids, count=len(ids), start="2024-02-01", outflow=debit, inflow=credit)
        self.post("bank/undo", 400, decision_id=self.get("bank")["lines"][0]["decision_id"])
        before = self.books()
        self.assertFalse(before["carry"])
        self.assertFalse(before["unassigned"])
        self.assertEqual(before["aging"][0]["cents"], 5000)
        f = before["financials"]
        self.assertEqual((f["income"], f["expense"], f["profit"]), (2865, 8500, -5635))
        self.assertEqual((f["assets"], f["liabilities"], f["equity"]), (110865, 1500, 109365))
        self.assertEqual(f["debits"], f["credits"])
        report = self.get("reports?start=2024-02-01&end=" + DAY)
        self.assertEqual(report["categories_total"], {"Other": 2000, "Software": 6500})
        restored = self.server.db_path.with_suffix(".restored")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(restored)) as dst:
            src.backup(dst)
        self.server.db_path = restored
        openbooks.initialize(restored)
        self.assertEqual(self.books(), before)
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute("SELECT attachment FROM receipts WHERE id=1").fetchone()[0], evidence)
        self.assertEqual(self.get("receipts")["receipts"][0]["expense_id"], 1)
        self.assertEqual(self.get("invoices")["invoices"][0]["balance"], 5000)
        self.assertEqual(self.get("reconcile")["history"][0]["checked"], 7)
        self.assertEqual(sum(r["kind"] == "transfer" for r in self.get("bank")["lines"]), 4)

    def test_overlapping_downloads_and_repeated_purchases(self):
        self.opening("Checking,100,100\nSavings,0,0\nOwner equity,-100,", "")
        row = "2024-02-01,Cafe,-12,y"
        self.assertEqual(self.upload("2024-02-01,Cafe,-12,x\n" + row), {"added": 2, "skipped": 0})
        self.assertEqual(self.upload(row + "\n2024-02-12,Transfer,-50,z"), {"added": 1, "skipped": 1})
        savings = "2024-02-12,Transfer,50,a\n2024-02-29,Interest,8.65,b"
        self.upload(savings, "Savings")
        self.assertEqual(sum(bool(r["similar"]) for r in self.get("bank")["lines"]), 2)
        self.post("bank/decide", kind="create", id=1, category="Meals", payee="Cafe")
        self.post("bank/decide", kind="create", id=2, category="Meals", payee="Cafe", reviewed_matches=[])
        self.post("bank/decide", kind="transfer", id=3, target=4)
        self.post("bank/decide", kind="income", id=5, account="Interest")
        self.post("bank/undo", decision_id=4)
        self.assertEqual(self.books()["financials"]["income"], 0)
        self.post("bank/decide", kind="income", id=5, account="Interest")
        self.assertEqual(self.upload(savings, "Savings"), {"added": 0, "skipped": 2})
        for account, start, end, ids, outflow, inflow in (
                ("Checking", "100", "26", [1, 2, 3], "74", "0"),
                ("Savings", "0", "58.65", [4, 5], "0", "58.65")):
            self.post("reconcile/finish", account=account, opening=start, closing=end, ended_on=DAY,
                      entries=ids, count=len(ids), start="2024-02-01", outflow=outflow, inflow=inflow)
        self.assertEqual(len(self.get("bank")["lines"]), 5)
        f = self.books()["financials"]
        self.assertEqual((f["income"], f["expense"], f["profit"], f["assets"]), (865, 2400, -1535, 8465))

    def test_amount_alone_does_not_decide_and_transfer_spans_months(self):
        for day in ("01", "03"):
            self.api("POST", expense(amount="20", paid_on="2024-04-" + day), status=201)
        self.upload("2024-03-31,Move,-50,t\n2024-04-03,Store,-20,c")
        self.upload("2024-04-01,Move,50,s", "Savings")
        self.assertEqual([r["id"] for r in self.get("bank?id=2&near=1")["match"]], [2, 1])
        self.post("bank/decide", 400, id=2, kind="match", target=1)
        self.post("bank/decide", id=2, kind="match", target=1, near=True)
        self.assertEqual(self.books()["financials"]["expense"], 4000)
        self.assertEqual([r["id"] for r in self.books()["unassigned"]], [2])
        self.post("bank/decide", id=1, kind="transfer", target=3, near=True)
        for account, end, ids, closing, expected in (
                ("Checking", "2024-03-31", [1], "-50", 5000),
                ("Savings", "2024-04-30", [3], "50", 0)):
            self.post("reconcile/finish", account=account, ended_on=end, entries=ids, opening="0", closing=closing)
            self.post("bank/undo", 400, decision_id=2)
            rows = self.get("books?start=2024-01-01&end=" + end)["financials"]["rows"]
            self.assertEqual(next(r["ending"] for r in rows if r["code"] == "Transfers in transit"), expected)

    def test_prior_invoice_next_month_deposit_and_income(self):
        fields = dict(day="2023-12-31", csv="account,balance,statement\nChecking,940,1000\nOwner equity,-940,",
                      carry="account,reference,amount\nChecking,outgoing,-60")
        plan = self.post("books/start", **fields)
        self.post("books/open", **fields, token=plan["token"])
        self.post("books/invoice", customer="Studio", reference="DEC", amount="120", issued_on="2023-12-01")
        self.post("invoices/pay", invoice_id=1, expected_balance=12000, paid_on="2024-01-30", amount="50")
        self.upload("2024-01-01,Old check,-60,a\n2024-01-11,Paper,-20,b\n2024-01-12,Move,-200,c\n2024-02-01,Studio,50,d")
        self.upload("2024-01-12,Move,200,e\n2024-01-31,Interest,8.65,f", "Savings")
        self.post("bank/decide", id=1, kind="carry", ref="outgoing")
        self.post("bank/decide", id=2, kind="create", category="Other", payee="Paper")
        self.post("bank/decide", id=3, kind="transfer", target=5)
        self.post("bank/decide", id=6, kind="income", account="Interest")
        self.post("bank/decide", 400, id=4, kind="payment", target=1)
        self.post("bank/decide", id=4, kind="payment", target=1, near=True)
        january = self.get("books?start=2024-01-01&end=2024-01-31")
        f = january["financials"]
        self.assertEqual((f["income"], f["expense"], f["profit"]), (5865, 2000, 3865))
        self.assertEqual(january["aging"][0]["cents"], 7000)
        for report, expected in ((january, 5000), (self.books(), 0)):
            balances = {r["code"]: r["ending"] for r in report["financials"]["rows"]}
            self.assertEqual(balances["Undeposited payments"], expected)
            self.assertEqual(report["financials"]["profit"], 3865)
            self.assertEqual(balances["Checking"], 77000 - expected)

    def test_year_boundary_and_restore_before_opening(self):
        saved = self.server.db_path.with_suffix(".pre")
        with closing(sqlite3.connect(self.server.db_path)) as src, closing(sqlite3.connect(saved)) as dst:
            src.backup(dst)
        self.opening("Checking,100,100\nOwner equity,-100,", "")
        self.upload("2024-12-31,Interest,5,old\n2025-01-01,Paper,-1,new")
        self.post("bank/decide", id=1, kind="income", account="Interest")
        self.post("bank/decide", id=2, kind="create", payee="Paper", category="Other")
        f = self.get("books?start=2025-01-01&end=2025-01-31")["financials"]
        self.assertEqual((f["prior"], f["earnings"], f["profit"], f["equity"]), (500, -100, -100, 10400))
        self.server.db_path = saved
        openbooks.initialize(saved)
        self.assertIsNone(self.books()["cutoff"])
        self.assertEqual(self.books()["entries"], [])
        self.assertFalse(self.get("bank")["lines"])

    def test_card_repayment_and_as_of_date(self):
        self.mapping()
        self.opening("Checking,900,900\ncard1,-100,-100\nOwner equity,-800,", "")
        self.upload("2024-02-03,Payment,-40,a")
        self.upload("2024-02-03,Payment,40,b", "card1")
        self.post("bank/decide", id=1, kind="transfer", target=2)
        for end, cash, debt in (("2024-02-29", 86000, 6000), ("2024-01-31", 90000, 10000)):
            f = self.get("books?start=2024-01-01&end=" + end)["financials"]
            self.assertEqual((f["assets"], f["liabilities"], f["equity"], f["profit"]), (cash, debt, 80000, 0))

    def test_wrong_funding_account_reversal(self):
        self.api("POST", expense(amount="15"), status=201)
        self.post("books/fund", account="Checking", id=1)
        self.post("books/fund", 400, previous="Savings", id=1)
        self.post("books/fund", previous="Checking", id=1)
        self.post("books/fund", account="Savings", id=1)
        view = self.books()
        self.assertEqual(view["assigned"][0]["account"], "Savings")
        self.assertEqual(len(view["entries"]), 14)
        balances = {r["code"]: r["ending"] for r in view["financials"]["rows"]}
        self.assertEqual((balances["Checking"], balances["Savings"], balances["Unassigned funding"]), (0, -1500, 0))

    def test_grouped_settlements_stay_unresolved(self):
        self.opening("Checking,100,100\nOwner equity,-100,", "")
        for key, amount in ((1, 60), (2, 40)):
            self.post("books/invoice", customer="Studio", reference=f"A-{key}", amount=str(amount),
                      issued_on="2024-01-01")
            self.post("invoices/pay", invoice_id=key, expected_balance=amount * 100, paid_on=DAY, amount=str(amount))
        self.upload(f"{DAY},Net,97,n")
        self.assertEqual(self.get("bank?id=1&near=1")["payment"], [])
        self.post("bank/decide", 400, id=1, kind="payment", target=1)
        self.assertFalse(self.books()["aging"])
        self.assertEqual(self.books()["financials"]["income"], 10000)
        self.assertEqual(len(self.get("reconcile")["pending"]), 1)
        # In the separate-fee case both payments can be identified independently.
        self.upload(f"{DAY},A,60,a\n{DAY},B,40,b\n{DAY},Fee,-3,c", "Savings")
        self.post("bank/decide", id=2, kind="payment", target=1)
        self.post("bank/decide", id=3, kind="payment", target=2)
        self.post("bank/decide", id=4, kind="create", category="Other", payee="Processor")
        f = self.books()["financials"]
        self.assertEqual((f["income"], f["expense"], f["profit"]), (10000, 300, 9700))
        self.assertEqual(next(r["ending"] for r in f["rows"] if r["code"] == "Savings"), 9700)
        self.assertFalse(self.books()["aging"])
