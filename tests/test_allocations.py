import sqlite3
from contextlib import closing

import openbooks
from test_openbooks import LocalServer


class AllocationTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)
        self.first = dict(invoice_id=1, amount="60", expected_balance=6000)
        self.second = dict(invoice_id=2, amount="25", expected_balance=4000)
        for n, amount in enumerate([60, 40, 20], 1):
            customer = "Studio" if n < 3 else "Shop"
            self.post("invoices/time", worked_on="2024-01-01", description="Task", customer=customer,
                      minutes=60, rate=str(amount))
            self.post("invoices/issue", customer=customer, issued_on="2024-01-0" + str(n), entries=[n],
                      income="Interest" if n == 2 else "Services", expected_cents=amount * 100)
        self.body = dict(allocations=[self.first, self.second], amount="85", paid_on="2024-01-31")

    def post(self, path, status=200, **fields):
        return self.api("POST", fields, path="/api/" + path, status=status)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def books(self, end="2024-02-28"):
        return self.get("books?start=2024-01-01&end=" + end)

    def balances(self):
        return {r["id"]: r["balance"] for r in self.get("invoices")["invoices"]}

    def advance(self, **kwargs):
        fields = dict(paid_on="2024-01-29", amount="85", allocations=[self.first],
                      credit=dict(amount="25", account="Unapplied cash payment income"))
        self.post("invoices/pay", **dict(fields, **kwargs))
        return dict(payment_id=1, invoice_id=2, amount="25", applied_on="2024-02-03",
                    expected_credit=2500, expected_balance=4000)

    def test_customer_credit_keeps_the_receipt_and_one_deposit_across_restore(self):
        credit = self.advance()
        prior = self.books("2024-01-31")
        self.assertEqual(prior["financials"]["income"], 8500)
        self.assertEqual({r["account"]: r["cents"] for r in prior["entries"]},
                         {"Undeposited payments": 8500, "Services": -6000, "Unapplied cash payment income": -2500})
        before, = [r for r in prior["aging"] if r["cents"] < 0]
        self.assertEqual((before["customer"], before["received_on"], before["group"], before["cents"]),
                         ("Studio", "2024-01-29", "1–30", -2500))
        self.assertFalse(any(r["cents"] < 0 for r in self.books("2024-01-28")["aging"]))
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-01-29,Studio,85,one")
        candidate, = self.get("bank?id=1")["payment"]
        self.assertEqual((candidate["cents"], candidate["credit_remaining"]), (8500, 2500))
        self.post("bank/decide", id=1, kind="payment", target=1)
        journal = self.books("2024-01-31")["entries"]
        self.post("invoices/apply-credit", **credit)
        self.post("invoices/apply-credit", 400, **credit)
        self.post("invoices/pay", 400, **dict(self.second, paid_on="2024-02-04"))
        self.post("invoices/void", 400, id=2)
        restored = self.server.db_path.with_name("credit-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(restored)) as db:
            source.backup(db)
        self.server.db_path = restored
        openbooks.initialize(restored)
        self.assertEqual(self.books("2024-01-31")["entries"], journal)
        self.assertEqual(self.books("2024-01-31")["aging"], prior["aging"])
        self.assertEqual(self.balances(), {1: 0, 2: 1500, 3: 2000})
        self.assertFalse(any(r["cents"] < 0 for r in self.books()["aging"]))
        february = self.get("books?start=2024-02-01&end=2024-02-28")
        self.assertEqual(february["financials"]["income"], 0)
        self.assertEqual({r["account"]: r["cents"] for r in february["entries"]},
                         {"Interest": -2500, "Unapplied cash payment income": 2500})
        matched, = self.get("bank")["lines"]
        self.assertEqual((matched["payment_id"], matched["invoice_numbers"], matched["credit_remaining"]), (1, "1, 2", 0))
        self.post("invoices/remove-payment", 400, id=1)
        self.post("invoices/unapply-credit", id=1)
        self.assertEqual(self.balances()[2], 4000)
        self.assertEqual(self.get("invoices")["credits"][0]["remaining"], 2500)
        self.assertEqual(self.get("bank")["lines"][0]["deposit_id"], matched["deposit_id"])
        self.post("invoices/apply-credit", **credit)
        self.post("invoices/unapply-credit", 400, id=1)
        self.post("bank/undo", deposit_id=matched["deposit_id"])
        self.post("invoices/remove-payment", 400, id=1)
        self.post("invoices/unapply-credit", id=2)
        self.post("invoices/remove-payment", id=1)
        self.assertEqual(self.get("invoices")["credits"], [])
        self.assertEqual(self.books()["financials"]["income"], 0)
        self.assertEqual(self.balances(), {1: 6000, 2: 4000, 3: 2000})

    def test_customer_credit_validates_amount_party_dates_and_stale_balances(self):
        for account, amount in [("Checking", "25"), ("Services", "0"), ("Services", "25.01")]:
            self.post("invoices/pay", 400, paid_on="2024-01-29", amount="85", allocations=[self.first],
                      credit=dict(account=account, amount=amount))
        credit = self.advance()
        for change in [dict(expected_credit=True), dict(expected_credit=1), dict(expected_balance=3999),
                       dict(amount="25.01"), dict(amount="0"), dict(applied_on="2024-01-28"),
                       dict(applied_on="2024-02-30"), dict(payment_id=2),
                       dict(invoice_id=3, amount="20", expected_balance=2000)]:
            self.post("invoices/apply-credit", 400, **dict(credit, **change))
        self.post("invoices/apply-credit", **dict(credit, amount="10"))
        self.assertEqual(self.get("invoices")["credits"][0]["remaining"], 1500)
        self.post("invoices/apply-credit", 400, **dict(credit, amount="10"))
        self.post("invoices/apply-credit", **dict(credit, amount="15", applied_on="2024-03-01",
                                                  expected_balance=3000, expected_credit=1500))
        self.assertEqual([r["cents"] for r in self.books()["aging"] if r["cents"] < 0], [-1500])
        self.assertEqual(self.balances()[2], 1500)
        self.post("invoices/pay", invoice_id=2, amount="15", expected_balance=1500, paid_on="2024-03-02")
        self.assertEqual(self.books("2024-03-31")["financials"]["income"], 10000)

    def test_apply_only_after_issue_and_skip_reclassification_for_same_account(self):
        credit = self.advance(credit=dict(amount="25", account="Services"))
        self.post("invoices/time", worked_on="2024-02-01", description="Follow-up", customer="Studio",
                  minutes=60, rate="20")
        self.post("invoices/issue", issued_on="2024-02-03", customer="Studio", entries=[4], expected_cents=2000)
        credit.update(invoice_id=4, amount="20", expected_balance=2000)
        self.post("invoices/apply-credit", 400, **dict(credit, applied_on="2024-02-02"))
        self.post("invoices/apply-credit", 400, **dict(credit, amount="20.01"))
        before = self.books()["entries"]
        self.post("invoices/apply-credit", **credit)
        self.post("invoices/void", 400, id=4)
        self.assertEqual(self.get("invoices")["received"], 8500)
        self.assertEqual(self.get("invoices")["credits"][0]["remaining"], 500)
        self.assertEqual(self.books()["entries"], before)
        self.assertEqual(self.balances()[4], 0)
        self.post("invoices/unapply-credit", id=1)
        self.assertEqual(self.balances()[4], 2000)
        self.assertEqual(self.get("invoices")["received"], 8500)
        self.assertEqual(len(self.get("activity?entity=credit_applications&action=delete")["events"]), 1)

    def test_single_deposit_multiple_invoices_and_income_accounts(self):
        self.post("invoices/pay", **self.body)
        self.assertEqual(self.balances(), {1: 0, 2: 1500, 3: 2000})
        self.assertEqual(sum(r["cents"] for r in self.books("2024-01-30")["aging"]), 12000)
        self.assertEqual(sum(r["cents"] for r in self.books("2024-01-31")["aging"]), 3500)
        self.post("invoices/void", 400, id=2)
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-02-01,Studio,85,a")
        self.assertFalse(self.get("bank?id=1")["payment"])
        candidate, = self.get("bank?id=1&near=1")["payment"]
        self.assertEqual((candidate["invoice_numbers"], candidate["cents"]), ("1, 2", 8500))
        match = dict(id=1, kind="payment", near=True, target=candidate["id"])
        self.post("bank/decide", **match)
        self.post("bank/decide", 400, **match)
        self.post("invoices/remove-payment", 400, id=candidate["id"])
        applied = [p for inv in self.get("invoices")["invoices"] for p in inv["payments"]]
        self.assertEqual(sorted(r["cents"] for r in applied), [2500, 6000])
        self.assertTrue(all(p["id"] == candidate["id"] and p["account"] == "Checking" for p in applied))
        self.post("invoices/pay", invoice_id=2, amount="15", expected_balance=1500, paid_on="2024-02-15")
        self.assertEqual(self.balances()[2], 0)
        books = self.books()
        self.assertEqual(books["financials"]["income"], 10000)
        self.assertEqual(books["financials"]["debits"], books["financials"]["credits"])
        lines = {r["account"]: r["cents"] for r in books["entries"] if r["source"] == "Payment 1"}
        self.assertEqual(lines, {"Interest": -2500, "Services": -6000, "Undeposited payments": 8500})
        self.post("bank/undo", deposit_id=self.get("bank")["lines"][0]["deposit_id"])
        self.post("invoices/remove-payment", id=1)
        self.assertEqual(self.balances(), {1: 6000, 2: 2500, 3: 2000})
        self.assertEqual(self.books()["financials"]["income"], 1500)
        self.assertEqual(len(self.get("activity?entity=payment_allocations&action=delete")["events"]), 2)

    def test_clearing_status_follows_a_direct_payment_independently_of_the_import(self):
        self.post("invoices/pay", **self.body, deposit_to="Savings")
        register = "reconcile?account=Savings"
        manual, = self.get(register)["lines"]
        self.assertEqual(manual["clearing"], "Uncleared")
        self.post("bank/import", account="Savings", csv="date,description,amount,id\n2024-01-31,Deposit,85,s1")
        self.post("bank/decide", id=1, kind="payment", target=1)
        request = dict(account="Savings", id=manual["id"], token=manual["clearing_token"], clearing="Cleared")
        self.post("reconcile/mark", 400, **request)
        linked, = self.get(register)["lines"]
        self.assertEqual(linked["clearing"], "Uncleared")
        self.post("reconcile/mark", **dict(request, token=linked["clearing_token"]))
        self.assertEqual(self.get("bank")["lines"][0]["clearing"], "Cleared")
        self.post("reconcile/finish", account="Savings", entries=[], payment_ids=[1],
                  opening="0", closing="85", ended_on="2024-01-31")
        self.assertEqual(self.get("bank")["lines"][0]["clearing"], "Reconciled")
        self.post("reconcile/reopen", account="Savings", id=1)
        self.post("bank/undo", deposit_id=1)
        self.assertEqual(self.get(register)["lines"][0]["clearing"], "Cleared")
        self.post("invoices/remove-payment", id=1)
        self.assertFalse(self.get(register)["lines"])
        self.post("bank/decide", id=1, kind="income", account="Services")
        self.assertEqual(self.get(register)["lines"][0]["clearing"], "Unknown")

    def test_direct_payment_keeps_one_bank_posting_through_match_restore_and_unmatch(self):
        self.post("invoices/pay", **self.body, deposit_to="Savings")
        self.assertFalse(self.get("bank")["lines"])
        self.assertFalse(self.get("reconcile")["lines"])
        self.assertEqual(self.balances(), {1: 0, 2: 1500, 3: 2000})
        register = "reconcile?account=Savings"
        original, = self.get(register)["lines"]
        self.assertEqual((original["payment_id"], original["cents"], original["statement_id"]), (1, 8500, None))
        self.assertIsNone(original["bank_id"])
        journal = self.books()["entries"]
        self.assertCountEqual([(r["account"], r["cents"]) for r in journal],
                              [("Savings", 8500), ("Services", -6000), ("Interest", -2500)])
        self.assertTrue(all(r["source"] == "Payment 1" and r["day"] == "2024-01-31" for r in journal))
        csv = "date,description,amount,id\n2024-02-07,Deposit,85,s1"
        self.post("bank/import", account="Savings", csv=csv)
        self.assertFalse(self.get("bank?id=1")["payment"])
        candidate, = self.get("bank?id=1&near=1")["payment"]
        self.assertEqual((candidate["id"], candidate["direct_account"]), (1, "Savings"))
        match = dict(id=1, kind="payment", target=1, near=True)
        self.post("bank/decide", **match)
        self.post("bank/decide", 400, **match)
        self.post("invoices/remove-payment", 400, id=1)
        row, = self.get("bank")["lines"]
        linked, = self.get(register)["lines"]
        self.assertEqual((linked["id"], linked["bank_id"], linked["matched_on"]), (original["id"], 1, "2024-02-07"))
        self.assertEqual(self.books()["entries"], journal)
        close = dict(account="Savings", opening="0", closing="85", ended_on="2024-02-07", entries=[],
                     payment_ids=[1], count=1, start="2024-01-01", inflow="85", outflow="0")
        self.post("reconcile/finish", 400, **dict(close, ended_on="2024-02-06"))
        self.post("reconcile/finish", 400, **dict(close, entries=[1]))
        self.post("reconcile/finish", **close)
        backup = self.server.db_path.with_name("direct-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(backup)) as db:
            source.backup(db)
        self.server.db_path = backup
        openbooks.initialize(backup)
        self.assertEqual(self.post("bank/import", account="Savings", csv=csv)["skipped"], 1)
        self.assertEqual(self.get(register)["history"][0]["entries"], 1)
        self.assertEqual(self.get("bank")["lines"][0]["locked"], 1)
        undo = dict(deposit_id=row["deposit_id"])
        self.post("bank/undo", 400, **undo)
        self.post("invoices/remove-payment", 400, id=1)
        self.post("reconcile/reopen", account="Savings", id=1)
        self.post("bank/undo", **undo)
        self.assertEqual(self.get(register)["lines"], [original])
        self.assertEqual(len(self.get(register)["pending"]), 1)
        prior, = self.get(register)["retired"][0]["lines"]
        self.assertEqual((prior["bank_id"], prior["follow_up"]["state"]), (1, "outstanding"))
        self.assertEqual(self.books()["entries"], journal)
        self.assertEqual(self.get("invoices")["received"], 8500)
        self.post("bank/decide", **match)
        self.post("bank/undo", 400, **undo)
        self.post("bank/undo", deposit_id=self.get("bank")["lines"][0]["deposit_id"])
        self.post("invoices/remove-payment", id=1)
        self.assertFalse(self.get(register)["lines"])
        self.assertEqual(self.get(register)["retired"][0]["lines"][0]["follow_up"]["state"], "unverified")
        self.assertEqual(self.books()["financials"]["income"], 0)
        self.assertEqual(self.balances(), {1: 6000, 2: 4000, 3: 2000})

    def test_direct_payment_validates_bank_and_protects_unmatched_statement_entry(self):
        chart = "code,name,type,parent,active\nbank2,Reserve,bank,,yes\ncard2,Card,card,,yes\nold,Old,bank,,no"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        for bad in ("old", "card2", "Interest", "missing", "", True, None):
            self.post("invoices/pay", 400, **self.body, deposit_to=bad)
        self.assertFalse(self.books()["entries"])
        credit = self.advance(deposit_to="bank2")
        self.post("invoices/apply-credit", **credit)
        self.assertEqual(self.books()["financials"]["income"], 8500)
        self.assertEqual(self.get("invoices")["credits"][0]["remaining"], 0)
        close = dict(account="bank2", opening="0", closing="85", ended_on="2024-01-31", entries=[], payment_ids=[1])
        self.post("reconcile/finish", 400, **dict(close, account="Checking"))
        for bad in ([True], [1, 1], [2], "1"):
            self.post("reconcile/finish", 400, **dict(close, payment_ids=bad))
        self.post("reconcile/finish", **close)
        self.post("invoices/unapply-credit", id=1)
        self.post("invoices/remove-payment", 400, id=1)
        self.post("rules/configure", name="Income", priority=10, account="bank2", direction="in",
                  field="description", operator="contains", pattern="shop", kind="income",
                  destination="Services", enabled=True, auto=True)
        self.post("bank/import", account="bank2", csv="date,description,amount,id\n2024-02-01,Shop,85,p")
        self.assertIsNone(self.get("bank")["lines"][0]["kind"])
        self.post("bank/decide", 400, kind="payment", id=1, target=1, near=True)
        self.post("reconcile/reopen", account="bank2", id=1)
        self.post("invoices/remove-payment", id=1)
        self.post("bank/decide", 400, kind="payment", id=1, target=1, near=True)
        self.assertEqual(self.books()["financials"]["income"], 0)

    def test_direct_payment_never_groups_or_crosses_accounts_and_keeps_its_identity(self):
        for invoice, balance, account in [(1, 6000, "Checking"), (2, 4000, "Savings"), (3, 2000, "Checking")]:
            self.post("invoices/pay", invoice_id=invoice, amount="20", paid_on="2024-01-31",
                      expected_balance=balance, deposit_to=account)
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-01-31,Shop,20,a\n"
                  "2024-01-31,Other,40,b\n2024-02-08,Late,20,c\n2024-01-31,Fee,-5,d")
        keys = {r["imported_id"]: r["id"] for r in self.get("bank")["lines"]}
        candidates = self.get(f"bank?id={keys['a']}")["payment"]
        self.assertEqual([p["id"] for p in candidates], [1, 3])
        self.post("bank/decide", 400, id=keys["a"], kind="payment", target=2)
        self.post("bank/decide", 400, id=keys["c"], kind="payment", target=1, near=True)
        self.post("bank/decide", 400, id=keys["b"], kind="payment_group", payment_ids=[1, 3])
        self.post("bank/decide", id=keys["a"], kind="payment", target=3)
        self.post("bank/decide", id=keys["d"], kind="create", category="Other", payee="Bank")
        self.post("reconcile/finish", account="Checking", opening="0", closing="15", ended_on="2024-01-31",
                  entries=[keys["d"]], payment_ids=[1], count=2, start="2024-01-01", inflow="20", outflow="5",
                  note="Second receipt and unmatched credit outstanding")
        view = self.get("reconcile")
        self.assertEqual(view["history"][0]["entries"], 2)
        self.assertEqual({r["payment_id"]: r["statement_id"] for r in view["lines"] if r.get("payment_id")},
                         {1: 1, 3: None})
        self.assertEqual(self.get("invoices")["received"], 6000)

    def test_early_credit_both_boundaries_stale_choice_and_group_date_limit(self):
        for invoice, day, balance in [(1, "2024-01-24", 6000), (2, "2024-02-07", 4000), (3, "2024-02-07", 2000)]:
            self.post("invoices/pay", invoice_id=invoice, amount="20", paid_on=day, expected_balance=balance)
        csv = ("date,description,amount,id\n2024-01-31,Credit,20,a\n2024-01-30,Earlier,20,b\n"
               "2024-02-01,Later,20,c\n2024-01-31,Combined,40,d")
        self.post("bank/import", account="Checking", csv=csv)
        keys = {r["imported_id"]: r["id"] for r in self.get("bank")["lines"]}

        def options(ref):
            return self.get(f"bank?id={keys[ref]}&near=1")

        self.assertFalse(self.get(f"bank?id={keys['a']}")["payment"])
        self.assertEqual([p["id"] for p in options("a")["payment"]], [1, 2, 3])
        self.assertEqual([p["id"] for p in options("b")["payment"]], [1])
        self.assertEqual([p["id"] for p in options("c")["payment"]], [2, 3])
        self.assertFalse(options("d").get("payment_group"))
        self.post("bank/decide", 400, id=keys["d"], kind="payment_group", payment_ids=[2, 3], near=True)
        self.post("bank/decide", 400, id=keys["b"], kind="payment", target=2, near=True)
        self.post("bank/decide", 400, id=keys["c"], kind="payment", target=1, near=True)
        self.post("bank/decide", 400, id=keys["a"], kind="payment", target=2)
        self.post("bank/decide", id=keys["c"], kind="payment", target=2, near=True)
        self.post("bank/decide", 400, id=keys["a"], kind="payment", target=2, near=True)
        self.assertEqual([p["id"] for p in options("a")["payment"]], [1, 3])
        self.post("bank/decide", id=keys["a"], kind="payment", target=1, near=True)
        self.assertEqual(self.get("invoices")["received"], 6000)

    def test_early_credit_keeps_bank_and_book_dates_across_close_restore_and_undo(self):
        self.post("invoices/pay", paid_on="2024-02-07", **self.first)
        self.post("rules/configure", name="Shop", priority=10, account="Checking", direction="in",
                  field="description", operator="contains", pattern="shop", kind="income",
                  destination="Services", enabled=True, auto=True)
        csv = "date,description,amount,id\n2024-01-31,Shop,60,a"
        self.post("bank/import", account="Checking", csv=csv)
        row, = self.get("bank")["lines"]
        self.assertIsNone(row["kind"])
        self.assertTrue(row["hold"])
        match = dict(id=row["id"], kind="payment", target=1, near=True)
        self.post("bank/decide", **match)
        reviewed, = self.get("bank")["lines"]
        self.assertEqual((reviewed["posted_on"], reviewed["later_payment_on"]), ("2024-01-31", "2024-02-07"))
        self.assertFalse(self.books("2024-02-06")["entries"])
        self.assertEqual(self.books("2024-01-31")["financials"]["income"], 0)
        journal = self.books()["entries"]
        self.assertEqual({r["day"] for r in journal}, {"2024-02-07"})
        self.assertCountEqual([(r["account"], r["cents"]) for r in journal],
                              [("Checking", 6000), ("Undeposited payments", -6000),
                               ("Undeposited payments", 6000), ("Services", -6000)])
        jan = dict(account="Checking", ended_on="2024-01-31", opening="0", note="Payment dated in February")
        self.post("reconcile/finish", 400, **jan, closing="60", entries=[row["id"]])
        self.post("reconcile/finish", **jan, closing="0", entries=[])
        self.assertEqual(self.get("reconcile")["history"][0]["deferred"], str(row["id"]))
        self.post("reconcile/finish", account="Checking", ended_on="2024-02-07", opening="0", closing="60",
                  entries=[row["id"]])
        backup = self.server.db_path.with_name("early-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(backup)) as db:
            source.backup(db)
        self.server.db_path = backup
        openbooks.initialize(backup)
        self.assertEqual(self.post("bank/import", account="Checking", csv=csv)["skipped"], 1)
        self.assertEqual(self.books()["entries"], journal)
        line, = self.get("reconcile")["lines"]
        self.assertEqual((line["posted_on"], line["later_payment_on"]), ("2024-01-31", "2024-02-07"))
        undo = dict(deposit_id=reviewed["deposit_id"])
        self.post("bank/undo", 400, **undo)
        self.post("reconcile/reopen", id=2, account="Checking")
        self.post("bank/undo", **undo)
        retired, = self.get("reconcile")["retired"][0]["lines"]
        self.assertEqual((retired["posted_on"], retired["later_payment_on"]), ("2024-01-31", "2024-02-07"))
        self.assertFalse(self.books("2024-01-31")["entries"])
        self.assertEqual(self.balances()[1], 0)
        self.assertEqual(self.books()["financials"]["income"], 6000)
        self.post("bank/decide", **match)
        self.post("bank/undo", 400, **undo)
        self.assertEqual(sum(r["cents"] for r in self.books()["entries"] if r["account"] == "Checking"), 6000)

    def test_grouped_deposit_is_one_credit_after_restore_reimport_and_reopen(self):
        self.post("invoices/pay", **self.body)  # One receipt spread across two invoices.
        self.post("invoices/pay", invoice_id=3, amount="20", expected_balance=2000, paid_on="2024-01-31")
        csv = "date,description,amount,id\n2024-01-31,Combined,105,abc"
        self.post("bank/import", account="Checking", csv=csv)
        options = self.get("bank?id=1")
        self.assertFalse(options["payment"])
        self.assertEqual([(p["id"], p["customer"], p["cents"]) for p in options["payment_group"]],
                         [(1, "Studio", 8500), (2, "Shop", 2000)])
        match = dict(id=1, kind="payment_group", payment_ids=[2, 1])
        self.post("bank/decide", **match)
        self.post("bank/decide", 400, **match)
        row, = self.get("bank")["lines"]
        self.assertEqual([r["id"] for r in row["payments"]], [1, 2])
        self.assertEqual((row["kind"], row["payment_id"]), ("payment", None))
        self.assertEqual(self.get("invoices")["received"], 10500)
        self.assertTrue(all(i["payments"][0]["account"] == "Checking" for i in self.get("invoices")["invoices"]))
        self.assertEqual(len(self.get("activity?entity=deposit_links&action=insert")["events"]), 2)
        journal = self.books()["entries"]
        self.assertEqual(self.books()["financials"]["income"], 10500)
        self.assertEqual([(r["account"], r["cents"]) for r in journal if r["source"] == "Bank 1"],
                         [("Checking", 10500), ("Undeposited payments", -10500)])
        self.assertEqual(len(self.get("reconcile")["lines"]), 1)
        self.post("reconcile/finish", account="Checking", ended_on="2024-01-31", opening="0", closing="105", entries=[1])
        restored = self.server.db_path.with_name("group-copy.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(restored)) as db:
            source.backup(db)
        self.server.db_path = restored
        openbooks.initialize(restored)
        self.assertEqual(self.post("bank/import", account="Checking", csv=csv)["skipped"], 1)
        saved, = self.get("bank")["lines"]
        self.assertEqual(row["clearing"], "Unknown")
        self.assertEqual(saved, dict(row, locked=1, statement_id=1, clearing="Reconciled"))
        self.assertEqual(self.books()["entries"], journal)
        for payment in (1, 2):
            self.post("invoices/remove-payment", 400, id=payment)
        self.post("bank/undo", 400, deposit_id=row["deposit_id"])
        self.post("reconcile/reopen", account="Checking", id=1)
        self.assertEqual(self.get("bank")["lines"], [row])
        self.post("bank/undo", deposit_id=row["deposit_id"])
        self.assertEqual(self.get("bank?id=1"), options)
        self.assertTrue(all(i["payments"][0]["account"] is None for i in self.get("invoices")["invoices"]))
        self.assertEqual(self.balances(), {1: 0, 2: 1500, 3: 0})
        self.assertEqual(sum(r["cents"] for r in self.books()["entries"] if r["account"] == "Checking"), 0)
        self.post("bank/decide", **match)
        self.post("bank/undo", 400, deposit_id=row["deposit_id"])
        self.assertEqual(self.get("bank")["lines"][0]["payments"], row["payments"])

    def test_grouped_deposit_rechecks_equal_choices_dates_and_exact_cents(self):
        for invoice, balance in enumerate([6000, 4000, 2000], 1):
            self.post("invoices/pay", invoice_id=invoice, amount="20", expected_balance=balance, paid_on="2024-01-31")
        self.post("rules/configure", name="Income", priority=10, account="Checking", direction="in",
                  field="description", operator="contains", pattern="deposit", kind="income",
                  destination="Services", enabled=True, auto=True)
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-02-07,Deposit,40,a\n"
                  "2024-01-31,Short,39.99,b\n2024-02-08,Late,40,c\n2024-01-30,Early,40,d\n"
                  "2024-01-31,Single,20,e\n2024-01-31,Debit,-40,f")
        rows = {r["imported_id"]: r for r in self.get("bank")["lines"]}
        self.assertIsNone(rows["a"]["kind"])  # The rule must not post this as more income.
        key = rows["a"]["id"]
        self.assertFalse(self.get(f"bank?id={key}").get("payment_group"))
        choices = self.get(f"bank?id={key}&near=1")["payment_group"]
        self.assertEqual([p["id"] for p in choices], [1, 2, 3])
        chart = "code,name,type,parent,active\ncard1,Studio card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.post("bank/import", account="card1", csv="date,description,amount,id\n2024-01-31,Card,40,g")
        match = dict(id=key, kind="payment_group", near=True, payment_ids=[2, 3])
        rows = {r["imported_id"]: r for r in self.get("bank")["lines"]}
        for ref in ("b", "c", "d", "f", "g"):
            self.post("bank/decide", 400, **dict(match, id=rows[ref]["id"]))
        self.post("bank/decide", 400, **dict(match, near=False))
        for ids in ([], [1], [1, 1], [1, True], [1, 2, 3], [2, 99], "12"):
            self.post("bank/decide", 400, **dict(match, payment_ids=ids))
        self.assertFalse(self.get("reconcile")["lines"])
        self.post("bank/decide", id=rows["e"]["id"], kind="payment", target=2)
        self.post("bank/decide", 400, **match)
        self.assertEqual([p["id"] for p in self.get(f"bank?id={key}&near=1")["payment_group"]], [1, 3])
        self.post("bank/decide", **dict(match, payment_ids=[1, 3]))
        self.assertFalse(self.get("bank?id=" + str(rows["b"]["id"])).get("payment_group"))
        self.assertEqual(self.get("invoices")["received"], 6000)
        self.assertEqual(self.books()["financials"]["income"], 6000)

    def test_grouped_deposit_upgrade_preserves_single_link_and_retired_ids(self):
        self.post("invoices/pay", paid_on="2024-01-31", **self.first)
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-01-31,Studio,60,a")
        self.post("bank/decide", id=1, kind="payment", target=1)
        original = self.books()["entries"]
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("DROP VIEW deposit_summary")
            db.execute("DROP TABLE deposit_links")
            db.execute("""CREATE TABLE deposit_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
                line_id INTEGER NOT NULL UNIQUE REFERENCES bank_lines(id))""")
            db.execute("INSERT INTO deposit_links VALUES (1,1,1)")
            db.execute("UPDATE sqlite_sequence SET seq=7 WHERE name='deposit_links'")
        openbooks.initialize(self.server.db_path)
        self.assertEqual(self.books()["entries"], original)
        self.post("bank/undo", deposit_id=1)
        self.post("bank/decide", id=1, kind="payment", target=1)
        self.assertEqual(self.get("bank")["lines"][0]["deposit_id"], 8)
        self.post("bank/undo", 400, deposit_id=1)

    def test_reject_bad_splits_atomically(self):
        for change in [
            dict(paid_on="2024-01-01"), dict(amount="84.99"), dict(allocations=[]),
            dict(allocations=[self.first, None]), dict(invoice_id=1),
            dict(allocations=[self.first, dict(self.second, expected_balance=4500)]),
            dict(allocations=[self.first, dict(self.second, invoice_id=1)]),
            dict(amount="80", allocations=[self.first, dict(invoice_id=3, amount="20", expected_balance=2000)]),
            dict(amount="101", allocations=[self.first, dict(self.second, amount="41")]),
            dict(amount="60", allocations=[self.first, dict(self.second, amount="0")]),
        ]:
            with self.subTest(change=change):
                self.post("invoices/pay", 400, **dict(self.body, **change))
        self.assertEqual(self.books()["entries"], [])
        self.post("invoices/pay", invoice_id=2, amount="1", expected_balance=4000, paid_on="2024-01-29")
        self.post("invoices/pay", 400, **self.body)
        self.assertEqual(self.balances(), {1: 6000, 2: 3900, 3: 2000})

    def test_credit_account_upgrade_has_one_system_entry_and_preserves_the_actor(self):
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("DELETE FROM chart WHERE code='Unapplied cash payment income'")
            start = db.execute("SELECT count(*) FROM activity").fetchone()[0]
        for _ in range(2):
            openbooks.initialize(self.server.db_path)
            with closing(sqlite3.connect(self.server.db_path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM activity").fetchone()[0], start + 1)
                self.assertEqual(db.execute("SELECT actor,entity,action FROM activity ORDER BY id DESC LIMIT 1").fetchone(),
                                 ("OpenBooks upgrade", "chart", "insert"))
                self.assertEqual(db.execute("SELECT actor FROM activity_context").fetchone(), ("Manual",))

    def test_legacy_payment_upgrade_and_repeat_start_preserve_journal(self):
        self.post("invoices/pay", paid_on="2024-01-31", **self.first)
        self.post("bank/import", account="Checking", csv="date,description,amount,id\n2024-01-31,Studio,60,a")
        self.post("bank/decide", id=1, kind="payment", target=1)
        original = self.books()["entries"]
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("DROP VIEW payment_summary")
            db.execute("DROP TABLE payment_allocations")
        for _ in range(2):
            openbooks.initialize(self.server.db_path)
            self.assertEqual(self.books()["entries"], original)
            self.assertEqual(self.balances()[1], 0)
            self.assertEqual(self.get("bank")["lines"][0]["payment_id"], 1)
            self.post("invoices/remove-payment", 400, id=1)
