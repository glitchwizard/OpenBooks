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
        openbooks.initialize(self.server.db_path)
        self.assertEqual(before, self.books())
