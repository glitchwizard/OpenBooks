import base64
import sqlite3
from contextlib import closing
from http.client import HTTPConnection

import openbooks
from test_openbooks import LocalServer, expense

PDF = b"%PDF-1.4\n%fictional document\n%%EOF"
FILE = base64.b64encode(PDF).decode()
DAY = "2024-01-11"


class DocumentTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, path):
        return self.api("GET", path="/api/" + path)

    def post(self, path, status=200, **fields):
        return self.api("POST", fields, status=status, path="/api/" + path)

    def package(self, *records):
        body = dict(source="Example books", records=list(records))
        review = self.post("history/preview", **body)
        self.assertTrue(review["ready"], review["items"])
        return self.post("history/save?token=" + review["token"], **body)

    def original(self, path, mime="application/octet-stream"):
        with closing(HTTPConnection("127.0.0.1", self.port)) as client:
            client.request("GET", "/api/" + path)
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), mime)
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            return response.read()

    def test_prefilled_date_correction_stale_review_unlink_and_original(self):
        self.api("POST", expense(payee="Studio", amount="19", paid_on=DAY), status=201)
        self.post("receipts/add", vendor="Studio", amount="19", paid_on="2024-01-12", file=FILE)
        self.assertFalse(self.get("receipts")["receipts"][0]["choices"])
        corrected = dict(id=1, revision=1, vendor="Studio", amount="19", paid_on=DAY)
        self.post("receipts/correct", **corrected)
        self.post("receipts/correct", 400, **dict(corrected, amount="21"))
        self.post("receipts/link", 400, id=1, kind="create", category="Other", revision=1)
        self.post("receipts/link", 400, id=1, kind="match", expense_id=1)
        row, = self.get("receipts")["receipts"]
        self.assertEqual([e["id"] for e in row["choices"]], [1])
        self.post("receipts/link", id=1, revision=2, kind="match", expense_id=1)
        self.post("receipts/correct", 400, **dict(corrected, revision=3))
        self.post("receipts/unlink", id=1, revision=3, expense_id=1)
        self.post("receipts/link", 400, id=1, revision=2, kind="match", expense_id=1)
        self.assertEqual(self.get("expenses?month=2024-01")["totals"], {"2024-01": 1900})
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertEqual(self.original("receipts/preview?id=1", "application/pdf"), PDF)
        events = self.get("activity?entity=receipts&action=update")["events"]
        self.assertEqual(events[-1]["before_data"]["paid_on"], "2024-01-12")
        self.assertEqual(events[-1]["after_data"]["paid_on"], DAY)
        self.assertNotIn("attachment", events[-1]["after_data"])

    def test_incomplete_file_does_not_post(self):
        self.post("receipts/add", 400, vendor="", amount="", paid_on="")
        self.post("receipts/add", file=FILE, filename="partial.pdf")
        self.post("receipts/add", 400, file=FILE)
        partial, = self.get("receipts")["receipts"]
        self.assertFalse(partial["complete"])
        self.assertIsNone(partial["cents"])
        self.post("receipts/link", 400, id=1, kind="create", category="Other")
        values = dict(id=1, revision=1, vendor="Shop", amount="19")
        self.post("receipts/correct", 400, paid_on="2024-02-30", **values)
        self.post("receipts/correct", **values)
        self.post("receipts/link", 400, id=1, kind="create", category="Other", revision=2)
        self.assertEqual(self.get("expenses?month=2024-01")["totals"], {})
        self.post("receipts/correct", **dict(values, paid_on=DAY, revision=2))
        self.post("receipts/link", id=1, kind="create", category="Other", revision=3)
        self.assertEqual(self.get("expenses?month=2024-01")["totals"], {"2024-01": 1900})

    def test_copy_pending_history_once_preserves_source(self):
        receipt = dict(id="receipt:1", status="pending", party="vendor:1", filename="scan.pdf",
                       cents=1900, file=FILE)
        vendor = dict(id="vendor:1", name="Pine")
        self.package(receipt, vendor)
        self.assertEqual(self.get("receipts")["receipts"], [])
        original = self.get("history?ref=receipt:1")["versions"][0]
        self.post("history/receipt", version=original["version"])
        self.post("history/receipt", 400, version=original["version"])
        self.package(receipt, vendor)
        row, = self.get("receipts")["receipts"]
        self.assertEqual((row["vendor"], row["cents"], row["paid_on"]), ("Pine", 1900, None))
        self.post("receipts/correct", id=1, revision=1, vendor="Pine", amount="19", paid_on=DAY)
        self.assertEqual(self.get("history?ref=receipt:1")["versions"], [original])
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertFalse(self.get("expenses?month=2024-01")["totals"])

    def test_legacy_receipt_migration_keeps_key_file_and_link(self):
        import hashlib
        path = self.server.db_path.with_suffix(".legacy")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, paid_on TEXT NOT NULL,
                vendor TEXT NOT NULL, cents INTEGER NOT NULL, extension TEXT, attachment BLOB, file_hash BLOB UNIQUE,
                expense_id INTEGER UNIQUE REFERENCES expenses(id))""")
            db.execute("""CREATE TABLE expenses (id INTEGER PRIMARY KEY, paid_on TEXT, payee TEXT, category TEXT,
                       description TEXT, cents INTEGER)""")
            db.execute("INSERT INTO expenses VALUES (5,?,'Shop','Other','',1900)", (DAY,))
            db.execute("INSERT INTO receipts VALUES (9,?,'Shop',1900,'pdf',?,?,5)",
                       (DAY, PDF, hashlib.sha256(PDF).digest()))
        self.server.db_path = path
        openbooks.initialize(path)
        openbooks.initialize(path)
        row, = self.get("receipts")["receipts"]
        self.assertEqual((row["id"], row["expense_id"]), (9, 5))
        self.assertEqual(self.original("receipts/file?id=9"), PDF)
        self.post("receipts/unlink", id=9, revision=1, expense_id=5)
        self.post("receipts/add", vendor="Next")
        self.assertEqual({r["id"] for r in self.get("receipts")["receipts"]}, {9, 10})
