import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import openbooks


def expense(**overrides):
    fields = {"payee": "Corner Store", "amount": "12.50", "category": "Meals", "paid_on": "2024-02-29"}
    return {**fields, **overrides}


class ExpenseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "expenses.sqlite3"
        openbooks.initialize(self.path)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)

    def test_totals_use_cents_and_separate_months_and_years(self):
        for paid_on, amount in [
            ("2024-12-31", "0.10"), ("2024-12-31", "0.20"),
            ("2025-01-01", "201.7"), ("2025-12-31", "3"),
        ]:
            openbooks.record(self.db, expense(paid_on=paid_on, amount=amount))
        result = openbooks.report(self.db, "2024-12")
        self.assertEqual(result["totals"], {"2024-12": 30, "2025-01": 20170, "2025-12": 300})
        self.assertEqual([e["cents"] for e in result["expenses"]], [20, 10])
        self.assertEqual(openbooks.report(self.db, "2025-02")["expenses"], [])

    def test_invalid_amounts_do_not_get_rounded_or_saved(self):
        for amount in ["", ".", "0", "0.00", "-10", 5, None, "1.234", "NaN", "3e2", "2,5", "1000000000"]:
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                openbooks.record(self.db, expense(amount=amount))
        self.assertEqual(openbooks.report(self.db, "2024-02")["totals"], {})

    def test_invalid_fields(self):
        for change in [
            {"payee": "   "}, {"payee": "a" * 101}, {"category": "unknown"},
            {"description": "x" * 201}, {"description": None},
            {"paid_on": "2023-02-29"}, {"paid_on": "2024-2-20"}, {"paid_on": "2024-01-01T14:00"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                openbooks.record(self.db, expense(**change))
        for period in ["", "2025-13", "25-10", "2024-00", "2024-01-02"]:
            with self.subTest(period=period), self.assertRaises(ValueError):
                openbooks.report(self.db, period)

    def test_records_survive_reopening_in_payment_date_order(self):
        with self.db:
            openbooks.record(self.db, expense(payee="  María's Café  ", description=" Lunch "))
            openbooks.record(self.db, expense(paid_on="2024-02-01"))
        openbooks.initialize(self.path)
        with closing(sqlite3.connect(self.path)) as another:
            rows = openbooks.report(another, "2024-02")["expenses"]
            self.assertEqual([e["paid_on"] for e in rows], ["2024-02-29", "2024-02-01"])
            self.assertEqual((rows[0]["payee"], rows[0]["description"]), ("María's Café", "Lunch"))

    def test_demo_is_separate_and_restarts_do_not_duplicate_samples(self):
        demo_path = self.path.with_name("demo.sqlite3")
        for _ in range(2):
            openbooks.initialize(demo_path, demo=True)
        with closing(sqlite3.connect(demo_path)) as demo:
            data = openbooks.report(demo, openbooks.date.today().isoformat()[:7])
            self.assertEqual(len(data["expenses"]), 12)
            self.assertEqual(len(data["totals"]), 6)
            self.assertEqual(data["totals"][data["month"]], 411314)
        self.assertEqual(openbooks.report(self.db, "2024-02")["totals"], {})


class LocalAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        server = ThreadingHTTPServer(("127.0.0.1", 0), openbooks.Handler)
        cls.addClassCleanup(server.server_close)
        server.db_path = Path(folder.name) / "expenses.sqlite3"
        server.demo = False
        openbooks.initialize(server.db_path)
        cls.port = server.server_port
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)

    def api(self, method, data=None, status=200, headers=None, path="/api/expenses?month=2024-02"):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=3)) as client:
            client.request(method, path, json.dumps(data) if data else None,
                           {"Content-Type": "application/json", **(headers or {})})
            response = client.getresponse()
            self.assertEqual(response.status, status)
            return json.loads(response.read())

    def test_record_then_recategorize(self):
        self.api("POST", expense(), status=201)
        before = self.api("GET")
        self.assertFalse(before["demo"])
        row = before["expenses"][0]
        self.api("PATCH", {"id": row["id"], "category": "Travel"})
        after = self.api("GET")
        self.assertEqual(after["expenses"], [{**row, "category": "Travel"}])
        self.assertEqual(after["totals"], {"2024-02": 1250})
        self.api("PATCH", {"id": row["id"], "category": "Not a category"}, status=400)
        self.assertEqual(self.api("GET"), after)

    def test_requests_from_unrelated_pages_and_invalid_inputs(self):
        self.api("POST", expense(), headers={"Origin": "https://example.org"}, status=403)
        self.api("GET", headers={"Host": "example.org"}, status=403)
        self.api("GET", path="/expenses.sqlite3", status=404)
        self.api("POST", expense(), headers={"Content-Type": "text/plain"}, status=400)
        self.api("POST", expense(amount="0"), status=400)
        self.api("PATCH", {"id": 999, "category": "Meals"}, status=400)
        self.api("GET", path="/api/expenses?month=2024-02-15", status=400)
