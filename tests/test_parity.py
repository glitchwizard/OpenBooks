import sqlite3
from contextlib import closing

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
