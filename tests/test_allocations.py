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
