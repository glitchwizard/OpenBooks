import base64
import sqlite3
from contextlib import closing
from http.client import HTTPConnection
from unittest.mock import patch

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

    def test_itemized_purchase_matches_one_receipt_and_one_debit_after_restore(self):
        items = [dict(description="Paper", amount="11"), dict(description="Envelopes", amount="17.00")]
        expected = [dict(description="Paper", cents=1100), dict(description="Envelopes", cents=1700)]
        self.api("POST", expense(amount="28", paid_on=DAY, category="Office supplies",
                                 description="Workshop", items=items), status=201)
        self.post("receipts/add", vendor="Shop", amount="28", paid_on=DAY)
        self.post("bank/import", account="Checking", csv=f"date,description,amount\n{DAY},Shop,-28")
        self.restore_receipts()
        candidate, = self.get("bank?id=1")["match"]
        self.assertEqual(candidate["items"], expected)
        self.post("bank/decide", kind="match", id=1, target=candidate["id"])
        receipt, = self.get("receipts")["receipts"]
        choice, = receipt["choices"]
        self.assertEqual(choice["items"], expected)
        self.assertEqual(self.get("receipts?near=1&id=1&revision=1")["choices"], [choice])
        self.post("receipts/link", kind="match", id=1, expense_id=choice["id"])
        self.restore_receipts()
        linked, = self.get("receipts")["receipts"]
        self.assertEqual(linked["expense_id"], 1)
        self.assertEqual((linked["description"], linked["items"]), ("Workshop", expected))
        report = self.get("reports?start=2024-01-01&end=2024-01-31")
        self.assertEqual(report["total"], 2800)
        self.assertEqual(report["categories_total"], {"Office supplies": 2800})
        purchase, = report["expenses"]
        self.assertEqual((purchase["description"], purchase["items"]), ("Workshop", expected))
        self.assertEqual((purchase["cents"], purchase["account"]), (2800, "Checking"))
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertEqual(db.execute("SELECT cents FROM postings WHERE account='Checking'").fetchall(), [(-2800,)])

    def test_create_from_receipt_keeps_purchase_details_through_restore_and_rematch(self):
        self.post("receipts/add", vendor="Example Market", paid_on=DAY, amount="25")
        self.post("receipts/link", id=1, kind="create", category="Office supplies", account="Checking",
                  payee="", description="Stock order", paid_on="2024-02-01", amount="999",
                  items=[dict(description="Paper", amount="10"), dict(description="Folders", amount="15")])
        expected = [dict(description="Paper", cents=1000), dict(description="Folders", cents=1500)]
        for origin in ("create", "match"):
            self.restore_receipts()
            row, = self.get("receipts")["receipts"]
            self.assertEqual((row["vendor"], row["payee"], row["description"]), ("Example Market", "", "Stock order"))
            self.assertEqual((row["expense_date"], row["expense_cents"], row["items"]), (DAY, 2500, expected))
            self.assertEqual((row["expense_id"], row["account"], row["link_origin"]), (1, "Checking", origin))
            self.assertEqual(self.api("GET")["totals"], {"2024-01": 2500})
            if origin == "create":
                self.post("receipts/unlink", id=1, revision=2, expense_id=1)
                self.post("receipts/link", id=1, revision=3, kind="match", expense_id=1,
                          payee="Ignore", description="Ignore", items=[])

    def test_receipt_purchase_payee_can_default_or_differ_from_vendor(self):
        for key, fields in enumerate(({}, {"payee": "Paper Shop"}), 1):
            self.post("receipts/add", vendor="Example Market", paid_on=DAY, amount=str(key))
            self.post("receipts/link", id=key, kind="create", category="Other", **fields)
        second, first = self.get("receipts")["receipts"]
        self.assertEqual((first["payee"], second["payee"]), ("Example Market", "Paper Shop"))
        self.assertEqual(second["vendor"], first["vendor"])
        self.assertNotIn("items", first)

    def test_invalid_receipt_purchase_leaves_original_review_available(self):
        self.post("receipts/add", vendor="Example Market", paid_on=DAY, amount="25")
        before = self.get("receipts")["receipts"]
        link = dict(id=1, kind="create", category="Other", account="Checking")
        for fields in (dict(items=[dict(description="Paper", amount="24.99")]),
                       dict(items=[]), dict(payee=None), dict(description="x" * 2001)):
            self.post("receipts/link", 400, **link, **fields)
            self.assertEqual(self.get("receipts")["receipts"], before)
            self.assertEqual(self.api("GET")["totals"], {})
        self.post("receipts/link", **link, items=[dict(description="Paper", amount="25")])
        row, = self.get("receipts")["receipts"]
        self.assertEqual(row["items"], [dict(description="Paper", cents=2500)])

    def test_linked_receipts_show_only_their_own_purchase_items(self):
        for label in ("Paper", "Ink"):
            items = [dict(description=label, amount="8"), dict(description="Box", amount="2")]
            self.api("POST", expense(paid_on=DAY, payee="", amount="10", items=items), status=201)
        for _ in range(3):
            self.post("receipts/add", vendor="Shop", paid_on=DAY, amount="10")
        self.post("receipts/link", id=1, kind="match", expense_id=2)
        self.post("receipts/link", id=2, kind="match", expense_id=1)
        pending, *_ = self.get("receipts")["receipts"]
        selected = next(e for e in pending["linked_choices"] if e["id"] == 2)
        self.post("receipts/link", id=3, kind="additional", expense_id=2, expected_expense=selected)
        self.restore_receipts()
        third, second, first = self.get("receipts")["receipts"]
        self.assertEqual(first["items"], [dict(description="Ink", cents=800), dict(description="Box", cents=200)])
        self.assertEqual(third["items"], first["items"])
        self.assertEqual(second["items"], [dict(description="Paper", cents=800), dict(description="Box", cents=200)])
        self.post("receipts/unlink", id=1, revision=2, expense_id=2)
        retained, other, pending = self.get("receipts")["receipts"]
        self.assertEqual((retained, other), (third, second))
        self.assertNotIn("items", pending)
        self.assertIsNone(pending["description"])
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 2000})

    def test_identical_items_keep_both_positions_and_count_once(self):
        items = [dict(description="Sketchbook", amount="14")] * 2
        self.api("POST", expense(amount="28", paid_on=DAY, items=items), status=201)
        self.api("PATCH", dict(id=1, category="Office supplies"))
        self.restore_receipts()
        month = self.get("expenses?month=2024-01")
        self.assertEqual(month["totals"], {"2024-01": 2800})
        purchase, = month["expenses"]
        self.assertEqual(purchase["items"], [dict(description="Sketchbook", cents=1400)] * 2)
        report = self.get("reports?start=2024-01-01&end=2024-01-31")
        self.assertEqual(report["categories_total"], {"Office supplies": 2800})

    def test_invalid_items_leave_no_partial_purchase(self):
        item = dict(description="Paper", amount="11")
        for items in (None, [], "bad", [None], [item, dict(item, amount="17.01")],
                      [item, dict(item, amount="17", category="Rent")],
                      [dict(item, description=" ", amount="28")], [dict(item, amount="0")],
                      [dict(item, amount="28.001")], [dict(item, description="x" * 2001, amount="28")]):
            self.api("POST", expense(amount="28", paid_on=DAY, items=items), status=400)
        self.assertFalse(self.get("expenses?month=2024-01")["totals"])
        self.assertFalse(self.get("activity?entity=expense_items")["events"])

    def test_long_descriptions_survive_review_matching_export_and_restore(self):
        prefix = "Workshop " * 28
        river, hill = prefix + "River", prefix + "Hill"
        csv = (f"date,description,amount,bank_text\n{DAY},{river},-28,Original A\n"
               f"{DAY},{hill},-28,Original B")
        self.post("rules/save", account="Checking", memo=river, category="Meals")
        self.assertEqual(self.post("bank/import", account="Checking", csv=csv)["added"], 2)
        self.assertEqual(self.post("bank/import", account="Checking", csv=csv)["skipped"], 2)
        lines = {r["memo"]: r for r in self.get("bank")["lines"]}
        self.assertEqual(lines[river]["suggested"], "Meals")
        self.assertIsNone(lines[hill]["suggested"])
        self.api("POST", expense(amount="28", paid_on=DAY, description=river + " invoice"), status=201)
        candidate, = self.get("bank?id=" + str(lines[river]["id"]))["match"]
        self.assertEqual(candidate["description"], river + " invoice")
        self.post("bank/decide", id=lines[river]["id"], kind="match", target=candidate["id"])
        self.post("bank/decide", id=lines[hill]["id"], kind="create", category="Meals", payee="")
        self.restore_receipts()
        self.assertEqual({(r["memo"], r["bank_text"]) for r in self.get("bank")["lines"]},
                         {(river, "Original A"), (hill, "Original B")})
        report = self.get("reports?start=2024-01-01&end=2024-01-31")
        self.assertEqual(report["total"], 5600)
        self.assertEqual([r["description"] for r in report["expenses"]], [hill, river + " invoice"])
        entries = self.get("books?start=2024-01-01&end=2024-01-31")["entries"]
        active = [(r["description"], r["bank_description"], r["bank_text"]) for r in entries if r["description"]]
        self.assertCountEqual(active, [(hill, hill, "Original B"), (river + " invoice", river, "Original A")] * 2)
        # The initial unassigned purchase and its reversal have two postings each.
        inactive = [r for r in entries if not r["description"]]
        self.assertEqual(len(inactive), 4)
        self.assertTrue(all(r["bank_text"] is None and r["bank_description"] is None for r in inactive))

    def test_description_limit_rejects_entire_import_without_truncation(self):
        limit = "é" * 2000
        over = limit + "x"
        csv = f"date,description,amount,bank_text\n{DAY},{limit},-28,{'b' * 500}"
        rejected = self.post("bank/import", 400, account="Checking", csv=csv + f"\n{DAY},{over},-28,")
        self.assertIn("2000 characters on line 3", rejected["error"])
        self.assertFalse(self.get("bank")["lines"])
        self.assertIn("500 characters", self.post("bank/import", 400, account="Checking", csv=csv + "b")["error"])
        self.post("rules/preview", account="Checking", direction="out", description=limit)
        self.post("rules/preview", 400, account="Checking", direction="out", description=over)
        self.post("bank/import", account="Checking", csv=csv)
        self.assertEqual(self.get("bank")["lines"][0]["memo"], limit)
        invalid = self.api("POST", expense(description=over), status=400)
        self.assertIn("2000 characters", invalid["error"])
        self.api("POST", expense(description=limit, paid_on=DAY, items=[dict(description=limit, amount="12.50")]),
                 status=201)
        saved, = self.get("expenses?month=2024-01")["expenses"]
        self.assertEqual((saved["description"], saved["items"][0]["description"]), (limit, limit))

    def test_unknown_payees_remain_distinct_after_link_and_restore(self):
        for invalid in (None, "   ", "x" * 101, False):
            self.api("POST", expense(payee=invalid), status=400)
        for memo in ("Paper order", "New folders"):
            self.api("POST", expense(payee="", description=memo, amount="28", paid_on=DAY), status=201)
        self.post("receipts/add", vendor="Shop", amount="28", paid_on=DAY)
        self.restore_receipts()
        pending, = self.get("receipts")["receipts"]
        self.assertIsNone(pending["expense_id"])
        self.assertEqual([(r["id"], r["payee"], r["description"]) for r in pending["choices"]],
                         [(1, "", "Paper order"), (2, "", "New folders")])
        self.post("receipts/link", id=1, revision=1, kind="match", expense_id=2)
        self.restore_receipts()
        linked, = self.get("receipts")["receipts"]
        self.assertEqual((linked["expense_id"], linked["payee"], linked["vendor"]), (2, "", "Shop"))
        report = self.get("reports?start=2024-01-01&end=2024-01-31")
        self.assertEqual(report["total"], 5600)
        self.assertEqual([(r["id"], r["payee"], r["description"]) for r in report["expenses"]],
                         [(2, "", "New folders"), (1, "", "Paper order")])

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

    def test_nearby_receipt_requires_choice_and_preserves_both_dates(self):
        dates = ["2023-12-24", "2023-12-25", "2024-01-01", "2024-01-02", "2024-01-08", "2024-01-09"]
        for day in dates:
            self.api("POST", expense(amount="19", paid_on=day), status=201)
        self.api("POST", expense(amount="19.01", paid_on="2024-01-02"), status=201)
        before = self.get("books?start=2023-12-01&end=2024-01-31")
        self.post("receipts/add", vendor="Studio", amount="19", paid_on="2024-01-01", file=FILE)
        row, = self.get("receipts")["receipts"]
        self.assertEqual([e["id"] for e in row["choices"]], [3])
        choices = self.get("receipts?near=1&id=1&revision=1")["choices"]
        self.assertEqual([e["id"] for e in choices], [3, 4, 2, 5])
        self.assertIsNone(self.get("receipts")["receipts"][0]["expense_id"])
        selected = dict(id=1, revision=1, kind="match", near=True, expense_id=2, expected_expense=choices[2])
        for change in [dict(near=False), dict(near="yes"), dict(expense_id=1), dict(expense_id=6),
                       dict(expense_id=7), dict(expense_id=4), dict(expected_expense=None), dict(revision=2)]:
            self.post("receipts/link", 400, **dict(selected, **change))
        self.post("receipts/link", **selected)
        linked, = self.get("receipts")["receipts"]
        self.assertEqual((linked["paid_on"], linked["expense_date"]), ("2024-01-01", "2023-12-25"))
        self.assertEqual(linked["link_origin"], "match")
        self.assertEqual(self.get("books?start=2023-12-01&end=2024-01-31"), before)
        self.post("receipts/unlink", id=1, revision=2, expense_id=2)
        self.post("receipts/link", 400, **selected)
        self.assertEqual(self.get("books?start=2023-12-01&end=2024-01-31"), before)
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertEqual(self.get("receipts?near=1&id=1&revision=3")["choices"], choices)

    def test_nearby_purchase_rechecked_against_other_tab(self):
        self.api("POST", expense(amount="19", paid_on="2024-02-02"), status=201)
        for i in range(2):
            self.post("receipts/add", vendor="Studio", amount="19", paid_on="2024-01-31")
        query = "receipts?near=1&id=1&revision=1"
        candidate, = self.get(query)["choices"]
        selected = dict(id=1, revision=1, kind="match", near=True, expense_id=1, expected_expense=candidate)
        self.api("PATCH", dict(id=1, category="Travel"))
        self.post("receipts/link", 400, **selected)
        selected["expected_expense"], = self.get(query)["choices"]
        self.post("receipts/link", **dict(selected, id=2))
        self.post("receipts/link", 400, **selected)
        self.assertFalse(self.get(query)["choices"])
        self.post("receipts/link", 400, id=1, revision=1, kind="create", category="Other",
                  near=True, reviewed_matches=[1])
        self.post("receipts/correct", id=1, revision=1, vendor="Studio", amount="18", paid_on="2024-01-31")
        self.api("GET", path="/api/" + query, status=400)
        self.assertEqual(self.get("expenses?month=2024-02")["totals"], {"2024-02": 1900})

    @patch("receipt_reader._read", return_value=(b"Willow Stationery\n1/10/2024\n1/11/2024\nSubtotal $30\nTotal $32", False))
    def test_private_suggestions_require_review_and_cannot_overwrite_corrections(self, read):
        self.api("POST", expense(payee="Willow Stationery", amount="32", paid_on=DAY), status=201)
        added = self.post("receipts/add", file=FILE, filename="stationery.pdf")
        version = dict(id=added["id"], revision=1)
        before = self.get("receipts")
        journal = self.get("books?start=2024-01-01&end=2024-01-31")
        preview = self.post("receipts/suggest", **version)
        read.assert_called_once_with(PDF, "pdf", 1)
        self.assertEqual(preview["suggestions"], {"vendor": "Willow Stationery", "cents": 3200})
        self.assertEqual(self.get("receipts"), before)
        self.post("receipts/link", 400, **version, kind="match", expense_id=1)
        self.post("receipts/correct", **version, vendor="Willow", paid_on=DAY, amount="32")
        row, = self.get("receipts")["receipts"]
        self.assertEqual([e["id"] for e in row["choices"]], [1])
        self.post("receipts/link", **dict(version, revision=2), kind="match", expense_id=1)
        self.post("receipts/suggest", 400, **version)
        self.post("receipts/unlink", id=1, expense_id=1, revision=3)
        self.post("receipts/correct", id=1, revision=4, vendor="Willow", paid_on=DAY, amount="")
        self.post("receipts/suggest", 400, id=1, revision=5)
        read.assert_called_once()
        self.assertIsNone(self.get("receipts")["receipts"][0]["cents"])
        self.assertEqual(self.get("books?start=2024-01-01&end=2024-01-31"), journal)
        self.assertEqual(self.original("receipts/file?id=1"), PDF)

    @patch("receipt_reader._read", return_value=(b"Printed Name\nJan 11, 2024\nTotal $32.00", False))
    def test_history_suggestions_only_fill_blanks_and_check_file_integrity(self, read):
        self.package(dict(id="receipt:r", status="pending", vendor="Known payee",
                          filename="shop.pdf", file=FILE, cents=1900))
        original = self.get("history?ref=receipt:r")["versions"][0]
        self.post("history/receipt", version=original["version"])
        guess = self.post("receipts/suggest", id=1, revision=1)
        self.assertEqual(guess["suggestions"], {"paid_on": DAY})
        self.assertEqual(self.get("history?ref=receipt:r")["versions"][0], original)
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("UPDATE receipts SET attachment=?", (b"changed",))
        self.post("receipts/suggest", 400, id=1, revision=1)
        read.assert_called_once()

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

    def test_receipt_suggestions_never_choose_a_local_account(self):
        source = dict(id="receipt:shop", filename="paper.pdf", file=FILE, vendor="Workshop",
                      date=DAY, status="pending", cents=1875, category="Paper", payment_account="Savings")
        self.package(source)
        original = self.get("history?ref=receipt:shop")["versions"][0]
        self.post("history/receipt", version=original["version"])
        self.post("receipts/correct", id=1, revision=1, vendor="Store", paid_on=DAY, amount="18.75")
        self.package(source)
        self.restore_receipts()
        pending, = self.get("receipts")["receipts"]
        self.assertEqual((pending["suggested_category"], pending["suggested_payment_account"]), ("Paper", "Savings"))
        self.assertIsNone(pending["account"])
        self.assertIsNone(pending["category"])
        create = dict(id=1, revision=2, kind="create", category="Office supplies", reviewed_matches=[])
        for invalid in ("unknown", "Office supplies", None, True):
            self.post("receipts/link", 400, **create, account=invalid)
        self.assertEqual(self.get("reports?start=2024-01-01&end=2024-01-31")["total"], 0)
        self.post("receipts/link", **create, account="Checking")
        self.package(source)
        self.restore_receipts()
        row, = self.get("receipts")["receipts"]
        self.assertEqual((row["account"], row["category"], row["vendor"]), ("Checking", "Office supplies", "Store"))
        self.assertEqual(self.get("history?ref=receipt:shop")["versions"], [original])
        self.post("receipts/unlink", id=1, revision=row["revision"], expense_id=row["expense_id"])
        receipt, = self.get("receipts")["receipts"]
        option, = receipt["choices"]
        self.assertEqual(option["account"], "Checking")
        self.assertEqual(receipt["suggested_payment_account"], "Savings")
        self.post("receipts/link", id=1, revision=receipt["revision"], kind="match",
                  expense_id=option["id"], account="Savings")
        self.assertEqual(self.get("receipts")["receipts"][0]["account"], "Checking")
        report = self.get("reports?start=2024-01-01&end=2024-01-31")
        self.assertEqual(report["total"], 1875)
        self.assertEqual(len(report["expenses"]), 1)

    def test_payment_account_can_stay_unknown_despite_an_exact_label(self):
        self.package(dict(id="receipt:r", status="pending", date=DAY, filename="sample.pdf",
                          vendor="Store", cents=900, category="Meals", payment_account="Checking"))
        self.post("history/receipt", version=self.get("history?ref=receipt:r")["versions"][0]["version"])
        self.post("receipts/link", id=1, revision=1, kind="create", category="Other", account="")
        row, = self.get("receipts")["receipts"]
        self.assertIsNone(row["account"])
        self.assertEqual(row["category"], "Other")
        self.assertEqual(len(self.get("books?start=2024-01-01&end=2024-01-31")["unassigned"]), 1)

    def test_nearby_receipt_shows_bank_funding_and_rechecks_it_before_matching(self):
        self.api("POST", expense(amount="28", paid_on=DAY, category="Office supplies"), status=201)
        self.post("receipts/add", vendor="Shop", amount="28", paid_on="2024-01-12")
        query = "receipts?near=1&id=1&revision=1"
        before, = self.get(query)["choices"]
        self.assertIsNone(before["account"])
        self.post("bank/import", account="Savings", csv=f"date,description,amount\n{DAY},Shop,-28")
        self.post("bank/decide", kind="match", id=1, target=before["id"])
        updated, = self.get(query)["choices"]
        self.assertEqual(updated["account"], "Savings")
        link = dict(id=1, revision=1, kind="match", near=True, expense_id=updated["id"])
        self.post("receipts/link", 400, **link, expected_expense=before)
        self.post("receipts/link", **link, expected_expense=updated)
        self.assertEqual(self.get("receipts")["receipts"][0]["account"], "Savings")

    def test_linked_receipts_follow_current_bank_decisions_for_equal_purchases(self):
        for key in (1, 2):
            self.api("POST", expense(paid_on=DAY, amount="16", payee="", description="Lunch"), status=201)
            self.post("books/fund", id=key, account="Checking")
            self.post("receipts/add", paid_on=DAY, amount="16", vendor="Cafe")
            self.post("receipts/link", kind="match", id=key, expense_id=key)
        self.post("bank/import", account="Checking", csv="date,description,amount,id,bank_text\n"
                  "2024-01-12,Cafe,-16,a,Counter A\n2024-01-12,Cafe,-16,b,Counter B")
        self.assertTrue(all(r["bank_entry"] is None for r in self.get("receipts")["receipts"]))
        self.post("bank/decide", id=1, kind="match", target=2, near=True)
        self.post("bank/decide", id=2, kind="match", target=1, near=True)
        self.restore_receipts()
        second, first = self.get("receipts")["receipts"]
        self.assertEqual(first["bank_entry"], dict(id=2, kind="match", posted_on="2024-01-12",
                                                   cents=-1600, memo="Cafe", bank_text="Counter B"))
        self.assertEqual(second["bank_entry"], dict(first["bank_entry"], id=1, bank_text="Counter A"))
        lines = self.get("bank")["lines"]
        self.assertEqual({b["id"]: b["expense_id"] for b in lines}, {1: 2, 2: 1})
        self.post("bank/undo", decision_id=next(b["decision_id"] for b in lines if b["id"] == 2))
        retained, released = self.get("receipts")["receipts"]
        self.assertEqual(retained, second)
        self.assertEqual(released, dict(first, bank_entry=None))
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 3200})

    def test_receipt_distinguishes_a_purchase_created_in_bank_review(self):
        self.post("bank/import", account="Savings", csv=f"date,description,amount,id,bank_text\n{DAY},,-12,a,Shop")
        self.post("bank/decide", id=1, kind="create", category="Other", payee="")
        self.post("receipts/add", paid_on=DAY, amount="12", vendor="Shop")
        self.post("receipts/link", kind="match", id=1, expense_id=1)
        row, = self.get("receipts")["receipts"]
        self.assertEqual(row["link_origin"], "match")
        self.assertEqual(row["bank_entry"], dict(id=1, kind="create", posted_on=DAY, cents=-1200,
                                                 memo="", bank_text="Shop"))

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

    def restore_receipts(self):
        target = self.server.db_path.with_name(self.server.db_path.name + ".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(target)) as copy:
            db.backup(copy)
        openbooks.initialize(target)
        self.server.db_path = target

    @patch("receipt_reader._read")
    def test_split_receipt_page_choices_are_explicit_and_survive_restore(self, read):
        read.side_effect = [(b"Paper Gallery\nJanuary 12, 2024", True), (b"Total $32", False)]
        self.post("receipts/add", file=FILE)
        self.restore_receipts()
        version = dict(id=1, revision=1)
        before = self.get("receipts")
        first = self.post("receipts/suggest", **version)
        second = self.post("receipts/suggest", **version, page=2)
        self.assertEqual(first, dict(suggestions={}, message="", page=1, more=True,
                                     page_suggestions=dict(vendor="Paper Gallery", paid_on="2024-01-12")))
        self.assertEqual(second, dict(suggestions={}, message="", page=2, more=False,
                                      page_suggestions=dict(cents=3200)))
        self.assertEqual(before, self.get("receipts"))
        self.post("receipts/link", 400, **version, kind="create", category="Other")
        self.post("receipts/correct", **version, vendor="Corrected", paid_on="2024-01-12", amount="32")
        self.restore_receipts()
        self.assertFalse(self.get("expenses?month=2024-01")["totals"])
        self.post("receipts/suggest", 400, id=1, revision=2, page=2)
        self.post("receipts/link", id=1, revision=2, kind="create", category="Other", reviewed_matches=[])
        self.restore_receipts()
        self.assertEqual(self.get("expenses?month=2024-01")["totals"], {"2024-01": 3200})
        self.assertEqual(self.get("receipts")["receipts"][0]["vendor"], "Corrected")
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertEqual(read.call_count, 2)

    @patch("receipt_reader._read")
    def test_unrelated_purchases_do_not_combine_or_replace_supplied_details(self, read):
        read.side_effect = [(b"Paper Gallery\n1/12/2024\nTotal $32", True),
                            (b"Blue Studio\n1/13/2024\nTotal $45", False)]
        self.api("POST", expense(payee="Studio", amount="45", paid_on="2024-01-13"), status=201)
        self.post("receipts/add", file=FILE, vendor="Studio")
        self.restore_receipts()
        version = dict(id=1, revision=1)
        for page, day, cents in [(1, "2024-01-12", 3200), (2, "2024-01-13", 4500)]:
            result = self.post("receipts/suggest", **version, page=page)
            self.assertEqual(result["suggestions"], {})
            self.assertEqual(result["page_suggestions"], dict(paid_on=day, cents=cents))
        self.post("receipts/correct", **version, vendor="Studio", paid_on="2024-01-13", amount="45")
        self.restore_receipts()
        row, = self.get("receipts")["receipts"]
        self.assertIsNone(row["expense_id"])
        self.assertEqual([e["id"] for e in row["choices"]], [1])
        self.post("receipts/link", id=1, revision=2, kind="match", expense_id=1)
        self.restore_receipts()
        self.assertEqual(self.get("receipts")["receipts"][0]["expense_id"], 1)
        self.assertEqual(self.get("expenses?month=2024-01")["totals"], {"2024-01": 4500})
        self.assertEqual(self.original("receipts/file?id=1"), PDF)

    @patch("receipt_reader._read")
    def test_invalid_page_never_reaches_reader(self, read):
        self.post("receipts/add", file=FILE)
        self.post("receipts/add", file=base64.b64encode(b"\xff\xd8\xffphoto").decode())
        for page in (0, -1, 2**31, True, "2", 1.2, None):
            self.post("receipts/suggest", 400, id=1, revision=1, page=page)
        self.post("receipts/suggest", 400, id=2, revision=1, page=2)
        read.assert_not_called()

    def test_link_origin_survives_restore_and_follows_the_current_link(self):
        self.api("POST", expense(payee="Studio", amount="19", category="Other", paid_on=DAY), status=201)
        self.post("receipts/add", vendor="Studio", amount="19", paid_on=DAY)
        self.post("receipts/add", vendor="Studio", amount="19", paid_on=DAY, file=FILE)
        self.post("receipts/link", id=1, revision=1, kind="match", expense_id=1, link_origin="create")
        self.post("receipts/link", id=2, revision=1, kind="create", category="Other", reviewed_linked=[1],
                  link_origin="match")
        self.restore_receipts()

        def origins():
            return {r["id"]: (r["expense_id"], r["link_origin"]) for r in self.get("receipts")["receipts"]}

        self.assertEqual(origins(), {1: (1, "match"), 2: (2, "create")})
        self.post("receipts/unlink", 400, id=2, revision=1, expense_id=2)
        self.assertEqual(origins()[2], (2, "create"))
        for i in (1, 2):
            self.post("receipts/unlink", id=i, revision=2, expense_id=i)
        self.assertEqual(origins(), {1: (None, None), 2: (None, None)})
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 3800})
        for i in (1, 2):
            self.post("receipts/link", id=i, revision=3, kind="match", expense_id=i)
        self.restore_receipts()
        self.assertEqual(origins(), {1: (1, "match"), 2: (2, "match")})
        self.assertEqual(self.original("receipts/file?id=2"), PDF)
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 3800})
        events = self.get("activity?entity=receipts&action=update")["events"]
        self.assertTrue(any(e["before_data"]["link_origin"] == "create"
                            and e["after_data"]["link_origin"] is None for e in events))

    def test_two_documents_share_one_purchase_after_upgrade_and_restore(self):
        self.package(dict(id="receipt:shop", status="pending", date=DAY, vendor="Studio",
                          cents=1800, filename="store.pdf", file=FILE))
        version = self.get("history?ref=receipt:shop")["versions"][0]["version"]
        self.post("history/receipt", version=version)
        self.post("bank/import", account="Checking", csv=f"date,description,amount\n{DAY},Card,-18")
        self.post("bank/decide", kind="create", id=1, payee="Studio", category="Other")
        self.post("receipts/link", kind="match", id=1, expense_id=1)
        original, = self.get("receipts")["receipts"]
        # Simulate the previous one-to-one constraint with a retired ID above the current maximum.
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("CREATE UNIQUE INDEX one_receipt ON receipts(expense_id)")
            db.execute("UPDATE sqlite_sequence SET seq=7 WHERE name='receipts'")
            events = db.execute("SELECT count(*) FROM activity").fetchone()
        self.restore_receipts()
        self.assertEqual(self.get("receipts")["receipts"], [original])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM activity").fetchone(), events)
            self.assertEqual(db.execute("SELECT source_version FROM receipts").fetchone(), (version,))
        slip = PDF.replace(b"document", b"card slip")
        self.post("receipts/add", 400, file=FILE, filename="renamed.pdf")
        self.post("receipts/add", file=base64.b64encode(slip).decode(), filename="card.pdf",
                  paid_on=DAY, vendor="Studio", amount="18")
        pending = next(r for r in self.get("receipts")["receipts"] if not r["expense_id"])
        self.assertEqual(pending["id"], 8)
        self.assertFalse(pending["choices"])
        choice, = pending["linked_choices"]
        self.assertEqual(choice["documents"], [{"id": 1, "revision": 2, "filename": "store.pdf"}])
        self.assertEqual(choice["account"], "Checking")
        self.post("receipts/link", 400, id=8, kind="match", expense_id=1)
        self.post("receipts/link", 400, id=8, kind="create", category="Other")
        self.post("receipts/link", 400, id=8, kind="additional", expense_id=1)
        self.post("receipts/link", id=8, kind="additional", expense_id=1, expected_expense=choice)
        self.restore_receipts()
        rows = self.get("receipts")["receipts"]
        self.assertEqual([(r["expense_id"], r["link_origin"]) for r in rows], [(1, "match"), (1, "match")])
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertEqual(self.original("receipts/file?id=8"), slip)
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 1800})
        self.assertEqual(len(self.get("bank")["lines"]), 1)
        self.post("receipts/unlink", id=1, revision=2, expense_id=1)
        self.post("bank/undo", 400, decision_id=1)
        self.assertEqual(next(r for r in self.get("receipts")["receipts"] if r["id"] == 8)["expense_id"], 1)
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 1800})
        self.post("receipts/unlink", id=8, revision=2, expense_id=1)
        self.post("bank/undo", decision_id=1)

    def test_additional_document_rechecks_dates_expense_and_existing_links(self):
        self.api("POST", expense(amount="18", paid_on=DAY), status=201)
        for day in (DAY, "2024-01-10", "2024-01-03"):
            self.post("receipts/add", vendor="Studio", amount="18", paid_on=day)
        self.post("receipts/link", id=1, kind="match", expense_id=1)
        query = "receipts?near=1&id=2&revision=1"
        self.assertFalse(self.get("receipts?near=1&id=3&revision=1")["linked_choices"])
        before, = self.get(query)["linked_choices"]
        selection = dict(id=2, kind="additional", expense_id=1, near=True, expected_expense=before)
        self.post("receipts/link", 400, **dict(selection, near=False))
        self.api("PATCH", dict(id=1, category="Travel"))
        self.post("receipts/link", 400, **selection)
        selection["expected_expense"], = self.get(query)["linked_choices"]
        self.post("receipts/unlink", id=1, expense_id=1)
        self.post("receipts/link", 400, **selection)
        self.post("receipts/link", id=1, revision=3, kind="match", expense_id=1)
        self.post("receipts/link", 400, **selection)
        selection["expected_expense"], = self.get(query)["linked_choices"]
        self.post("receipts/link", **selection)
        self.post("receipts/link", 400, **selection)
        self.post("receipts/unlink", id=2, revision=2, expense_id=1)
        self.assertEqual(self.get(query.replace("revision=1", "revision=3"))["linked_choices"],
                         [selection["expected_expense"]])
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 1800})

    def record_card_refund(self):
        chart = "code,name,type,parent,active\ncard1,Company card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.post("bank/import", account="card1", csv=f"date,description,amount\n{DAY},Return,18\n{DAY},Shop,-18")
        self.post("bank/decide", kind="refund", id=1, account="Office supplies", payee="Shop")
        self.post("bank/decide", kind="create", id=2, category="Office supplies", payee="Shop")

    def test_card_withdrawal_receipts_preserve_the_original_decision_and_equity(self):
        chart = "code,name,type,parent,active\ncard1,Travel card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.post("bank/import", account="card1", csv="date,description,amount,id,bank_text\n"
                  f"{DAY},Frame,-26,a,North desk\n{DAY},Frame,-26,b,South desk\n{DAY},Frame,26,c,Contribution")
        for line in (2, 1, 3):
            self.post("bank/decide", id=line, kind="owner", account="Owner equity")
        self.post("bank/import", account="Checking", csv=f"date,description,amount\n{DAY},Cash,-26")
        self.post("bank/decide", id=4, kind="owner", account="Owner equity")
        for day, content in [(DAY, PDF), ("2024-01-04", PDF + b" second")]:
            self.post("receipts/add", paid_on=day, vendor="Shop", amount="26",
                      filename="frame.pdf", file=base64.b64encode(content).decode())

        def books():
            with closing(sqlite3.connect(self.server.db_path)) as db:
                return [db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                        for table in ("journal", "postings", "bank_lines", "bank_decisions", "expenses")]

        before = books()
        exact, nearby = self.get("receipts")["receipts"]
        self.assertFalse(nearby["withdrawal_choices"])
        self.assertFalse(exact["refund_choices"] or exact["choices"])
        south, north = exact["withdrawal_choices"]
        self.assertEqual([(c["id"], c["line_id"], c["bank_text"]) for c in (south, north)],
                         [(1, 2, "South desk"), (2, 1, "North desk")])
        self.assertEqual((south["category"], south["account"], south["cents"]), ("Owner equity", "card1", 2600))
        link = dict(kind="withdrawal", withdrawal_id=1, expected_withdrawal=south)
        self.post("receipts/link", 400, kind="create", id=1, category="Other")
        for override in (dict(expense_id=1), dict(refund_id=1), dict(expected_withdrawal=north),
                         dict(withdrawal_id=3), dict(expected_withdrawal=None)):
            self.post("receipts/link", 400, id=1, **{**link, **override})
        self.post("receipts/link", 400, id=2, **link)
        self.post("receipts/link", id=1, **link)
        self.post("receipts/correct", 400, id=1, revision=2, amount="10")
        self.post("receipts/link", 400, id=1, revision=2, kind="create", category="Other")
        self.post("receipts/link", 400, id=2, near=True, **link)
        fresh, _ = self.get("receipts?near=1&id=2&revision=1")["withdrawal_choices"]
        self.assertEqual(fresh["documents"], [dict(id=1, revision=2, filename="frame.pdf")])
        self.post("receipts/link", id=2, near=True, **dict(link, expected_withdrawal=fresh))
        self.restore_receipts()
        for row in self.get("receipts")["receipts"]:
            self.assertEqual((row["withdrawal_id"], row["refund_id"], row["expense_id"]), (1, None, None))
            self.assertEqual(row["bank_entry"], dict(id=2, kind="owner", posted_on=DAY, cents=-2600,
                                                     memo="Frame", bank_text="South desk"))
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.post("receipts/unlink", 400, id=1, withdrawal_id=1, revision=1)
        self.post("receipts/unlink", 400, id=1, withdrawal_id=1, refund_id=1, revision=2)
        for key in (1, 2):
            self.post("bank/undo", 400, decision_id=1)
            self.post("receipts/unlink", id=key, withdrawal_id=1, revision=2)
        self.assertEqual(books(), before)
        self.assertEqual(self.original("receipts/file?id=2"), PDF + b" second")
        self.post("bank/undo", decision_id=1)

    def test_card_withdrawal_excludes_other_amounts_dates_and_replaced_decisions(self):
        chart = "code,name,type,parent,active\ncard1,Travel card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.post("bank/import", account="card1", csv=f"date,description,amount\n{DAY},Home,-26")
        self.post("bank/decide", id=1, kind="owner", account="Owner equity")
        for day, amount in [(DAY, "26"), ("2024-01-03", "26"), (DAY, "26.01")]:
            self.post("receipts/add", paid_on=day, vendor="Shop", amount=amount)
        for key in (2, 3):
            self.assertFalse(self.get(f"receipts?near=1&id={key}&revision=1")["withdrawal_choices"])
        old, = self.get("receipts?near=1&id=1&revision=1")["withdrawal_choices"]
        self.post("bank/undo", decision_id=1)
        self.post("bank/decide", id=1, kind="owner", account="Owner equity")
        self.post("receipts/link", 400, kind="withdrawal", id=1, withdrawal_id=1, expected_withdrawal=old)
        self.post("receipts/link", 400, kind="create", id=1, category="Other", reviewed_withdrawals=[1])
        self.post("receipts/link", kind="create", id=1, category="Other", reviewed_withdrawals=[2])

    def test_two_receipts_link_to_one_card_refund_without_touching_equal_purchase(self):
        self.record_card_refund()
        slip = PDF.replace(b"document", b"card slip")
        for day, content in [(DAY, PDF), ("2024-01-04", slip)]:
            self.post("receipts/add", paid_on=day, vendor="Shop", amount="18",
                      filename="return.pdf", file=base64.b64encode(content).decode())

        def books():
            with closing(sqlite3.connect(self.server.db_path)) as db:
                return [db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                        for table in ("journal", "postings", "bank_lines", "bank_decisions", "expenses")]

        before = books()
        first, second = self.get("receipts")["receipts"]
        debit, = first["choices"]
        credit, = first["refund_choices"]
        self.assertEqual((debit["id"], credit["id"]), (1, 1))
        self.assertEqual((credit["payee"], credit["paid_on"], credit["account"], credit["cents"],
                          credit["category"], credit["documents"]), ("Shop", DAY, "card1", 1800, "Office supplies", []))
        self.assertFalse(second["refund_choices"])
        self.post("receipts/link", 400, kind="create", id=1, category="Other", reviewed_matches=[1])
        link = dict(kind="refund", revision=1, refund_id=1, expected_refund=credit)
        self.post("receipts/link", 400, id=1, expense_id=1, **link)
        self.post("receipts/link", 400, id=2, **link)
        self.post("receipts/link", id=1, **link)
        self.post("receipts/correct", 400, id=1, revision=2, amount="19")
        self.post("receipts/link", 400, id=1, revision=2, kind="match", expense_id=1)
        self.post("receipts/link", 400, id=2, near=True, **link)
        fresh, = self.get("receipts?near=1&id=2&revision=1")["refund_choices"]
        self.assertEqual(fresh["documents"], [dict(id=1, revision=2, filename="return.pdf")])
        self.post("receipts/link", id=2, near=True, **dict(link, expected_refund=fresh))
        self.restore_receipts()
        rows = self.get("receipts")["receipts"]
        self.assertTrue(all(r["description"] is None and "items" not in r for r in rows))
        entry = dict(id=1, kind="refund", posted_on=DAY, cents=1800, memo="Return", bank_text=None)
        self.assertEqual([r["bank_entry"] for r in rows], [entry, entry])
        self.assertEqual([(r["expense_id"], r["refund_id"], r["paid_on"], r["refund_date"]) for r in rows],
                         [(None, 1, DAY, DAY), (None, 1, "2024-01-04", DAY)])
        self.assertEqual(self.original("receipts/file?id=1"), PDF)
        self.assertEqual(self.original("receipts/file?id=2"), slip)
        self.post("receipts/unlink", 400, id=1, expense_id=1, revision=2)
        self.post("receipts/unlink", 400, id=1, refund_id=1, revision=1)
        self.post("receipts/unlink", id=1, refund_id=1, revision=2)
        self.post("bank/undo", 400, decision_id=1)
        released, linked = self.get("receipts")["receipts"]
        self.assertIsNone(released["bank_entry"])
        self.assertEqual((linked["refund_id"], linked["bank_entry"]), (1, entry))
        self.post("receipts/unlink", id=2, refund_id=1, revision=2)
        self.assertEqual(books(), before)
        self.assertEqual(self.get("receipts")["receipts"][0]["choices"], [debit])
        self.post("bank/undo", decision_id=1)

    def test_equal_refunds_show_the_actual_bank_line_before_and_after_linking(self):
        chart = "code,name,type,parent,active\ncard1,Company card,card,,yes"
        self.post("books/chart", csv=chart, token=self.post("books/preview", csv=chart)["token"])
        self.post("bank/import", account="card1", csv="date,description,amount,id,bank_text\n"
                  f"{DAY},Return,18,a,North desk\n{DAY},Return,18,b,South desk\n{DAY},Shop,-18,c,Equal charge")
        for line in (2, 1):
            self.post("bank/decide", id=line, kind="refund", account="Office supplies", payee="Shop")
        self.post("bank/decide", id=3, kind="create", category="Office supplies", payee="Shop")
        self.post("receipts/add", vendor="Shop", paid_on=DAY, amount="18")
        self.post("receipts/add", vendor="Shop", paid_on="2024-01-10", amount="18")
        exact, nearby = self.get("receipts")["receipts"]
        self.assertEqual(len(exact["choices"]), 1)
        self.assertFalse(nearby["refund_choices"])
        choices = self.get("receipts?near=1&id=2&revision=1")["refund_choices"]
        self.assertEqual(choices, exact["refund_choices"])
        self.assertEqual([(r["id"], r["line_id"], r["bank_text"]) for r in choices],
                         [(1, 2, "South desk"), (2, 1, "North desk")])
        south, north = choices
        self.post("receipts/link", 400, kind="refund", id=1, refund_id=1,
                  expected_refund=dict(south, bank_text="North desk"))
        self.post("receipts/link", kind="refund", id=1, refund_id=1, expected_refund=south)
        self.post("receipts/link", kind="refund", id=2, refund_id=2, expected_refund=north, near=True)
        self.restore_receipts()
        rows = self.get("receipts")["receipts"]
        for r, choice in zip(rows, choices, strict=True):
            self.assertEqual(r["refund_id"], choice["id"])
            self.assertIsNone(r["expense_id"])
            self.assertEqual(r["bank_entry"], dict(id=choice["line_id"], kind="refund", posted_on=DAY,
                                                    cents=1800, memo="Return", bank_text=choice["bank_text"]))
        self.assertEqual({r["decision_id"]: r["id"] for r in self.get("bank")["lines"] if r["kind"] == "refund"},
                         {1: 2, 2: 1})

    def test_recheck_refund_identity_account_amount_dates_and_receipt_revision(self):
        self.record_card_refund()
        self.post("bank/import", account="Checking", csv=f"date,description,amount\n{DAY},Return,18")
        self.post("bank/decide", kind="refund", id=3, account="Office supplies", payee="Shop")
        for day, amount in [(DAY, "18"), (DAY, "19"), ("2024-01-19", "18")]:
            self.post("receipts/add", paid_on=day, vendor="Shop", amount=amount)
        query = "receipts?near=1&id={}&revision=1"
        credit, = self.get(query.format(1))["refund_choices"]
        selection = dict(kind="refund", revision=1, refund_id=1, expected_refund=credit, near=True)
        for key in (2, 3):
            self.assertFalse(self.get(query.format(key))["refund_choices"])
            self.post("receipts/link", 400, id=key, **selection)
        self.post("receipts/link", 400, id=1, kind="refund", refund_id=1)
        self.post("bank/undo", decision_id=1)
        self.post("bank/decide", kind="refund", id=1, account="Office supplies", payee="Shop")
        self.post("receipts/link", 400, id=1, **selection)
        current, = self.get(query.format(1))["refund_choices"]
        self.assertNotEqual(credit["id"], current["id"])
        selection.update(refund_id=current["id"], expected_refund=current)
        self.post("receipts/correct", id=1, revision=1, vendor="Shop", paid_on=DAY, amount="18")
        self.post("receipts/link", 400, id=1, **selection)
        self.post("receipts/link", id=1, **dict(selection, revision=2))

    def test_explicit_difference_preserves_both_totals_documents_and_postings(self):
        self.post("bank/import", account="Checking", csv=f"date,description,amount\n{DAY},Shop,-24")
        self.post("bank/decide", kind="create", id=1, category="Office supplies", payee="Shop")
        self.post("receipts/add", vendor="Shop", amount="24", paid_on=DAY)
        self.post("receipts/link", id=1, kind="match", expense_id=1)
        self.post("receipts/add", vendor="Shop", amount="20", paid_on=DAY, filename="shop.pdf", file=FILE)
        query = "receipts?different=1&id=2&revision=1"
        before = self.get("receipts")
        near = self.get("receipts?near=1&id=2&revision=1")
        for review in (before["receipts"][0], near):
            self.assertFalse(review["choices"] or review["linked_choices"])
        self.assertFalse(self.get("receipts?different=1&id=2&revision=1").get("choices"))
        choice, = self.get(query)["purchases"]
        self.assertEqual(self.get("receipts"), before)
        self.assertEqual(choice["documents"][0]["id"], 1)
        self.assertEqual((choice["paid_on"], choice["cents"], choice["account"]), (DAY, 2400, "Checking"))
        selected = dict(id=2, revision=1, expense_id=1, expected_expense=choice)
        for kind in ("match", "additional", "difference"):
            self.post("receipts/link", 400, kind=kind, **selected)
        for value in (False, 1, "yes"):
            self.post("receipts/link", 400, kind="difference", acknowledge_difference=value, **selected)

        def postings():
            with closing(sqlite3.connect(self.server.db_path)) as db:
                return db.execute("SELECT * FROM postings ORDER BY entry,account").fetchall()

        original = postings()
        self.post("receipts/link", kind="difference", acknowledge_difference=True, **selected)
        self.restore_receipts()
        linked, other = self.get("receipts")["receipts"]
        self.assertEqual((linked["expense_id"], linked["cents"], linked["expense_cents"]), (1, 2000, 2400))
        self.assertEqual(self.original("receipts/file?id=2"), PDF)
        self.assertEqual(postings(), original)
        self.assertEqual(self.api("GET")["totals"], {"2024-01": 2400})
        self.post("receipts/unlink", id=2, expense_id=1, revision=2)
        pending, retained = self.get("receipts")["receipts"]
        self.assertEqual(retained, other)
        self.assertIsNone(pending["expense_cents"])
        self.assertEqual(pending["cents"], 2000)
        self.assertEqual(postings(), original)
        self.assertEqual(len(self.get("bank")["lines"]), 1)

    def test_difference_rechecks_dates_amount_purchase_documents_and_receipt(self):
        for day, amount in [(DAY, "20"), ("2024-01-04", "16"), ("2024-01-19", "21")]:
            self.api("POST", expense(amount=amount, paid_on=day), status=201)
        self.post("receipts/add", vendor="Shop", amount="20", paid_on=DAY)
        self.post("receipts/add", vendor="Shop", amount="16", paid_on="2024-01-04")
        query = "receipts?different=1&id=1&revision=1"
        choice, = self.get(query)["purchases"]
        self.assertEqual((choice["id"], choice["cents"]), (2, 1600))
        selection = dict(id=1, revision=1, kind="difference", expense_id=2, acknowledge_difference=True)
        self.post("receipts/link", 400, **selection)
        selection["expected_expense"] = choice
        self.api("PATCH", dict(id=2, category="Travel"))
        self.post("receipts/link", 400, **selection)
        selection["expected_expense"], = self.get(query)["purchases"]
        self.post("receipts/link", id=2, expense_id=2, kind="match")
        self.post("receipts/link", 400, **selection)
        selection["expected_expense"], = self.get(query)["purchases"]
        self.post("receipts/correct", id=1, revision=1, vendor="Shop", amount="20", paid_on=DAY)
        self.post("receipts/link", 400, **selection)
        self.post("receipts/link", **dict(selection, revision=2))
        self.assertEqual(self.get("receipts")["receipts"][0]["expense_cents"], 1600)

    def test_upgrade_of_revisioned_receipts_does_not_guess_link_origin(self):
        path = self.server.db_path.with_suffix(".reviewed")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, paid_on TEXT, vendor TEXT,
                       cents INTEGER, extension TEXT, attachment BLOB, file_hash BLOB UNIQUE,
                       expense_id INTEGER UNIQUE REFERENCES expenses(id), revision INTEGER NOT NULL DEFAULT 1,
                       filename TEXT, source_ref TEXT UNIQUE, source_version INTEGER REFERENCES source_revisions(version))""")
            db.execute("""CREATE TABLE expenses (id INTEGER PRIMARY KEY, paid_on TEXT, payee TEXT, category TEXT,
                       description TEXT, cents INTEGER)""")
            db.execute("INSERT INTO expenses VALUES (5,?,'Shop','Other','',1900)", (DAY,))
            db.execute("""INSERT INTO receipts(id,paid_on,vendor,cents,expense_id,revision)
                          VALUES (9,?,'Shop',1900,5,6)""", (DAY,))
        self.server.db_path = path
        openbooks.initialize(path)
        self.restore_receipts()
        row, = self.get("receipts")["receipts"]
        self.assertEqual((row["expense_id"], row["revision"], row["link_origin"]), (5, 6, None))
        self.post("receipts/unlink", id=9, revision=6, expense_id=5)
        self.post("receipts/link", id=9, revision=7, kind="match", expense_id=5)
        row, = self.get("receipts")["receipts"]
        self.assertEqual((row["expense_id"], row["link_origin"]), (5, "match"))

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
        self.assertIsNone(row["link_origin"])
        self.assertEqual(self.original("receipts/file?id=9"), PDF)
        self.post("receipts/unlink", id=9, revision=1, expense_id=5)
        self.post("receipts/add", vendor="Next")
        self.assertEqual({r["id"] for r in self.get("receipts")["receipts"]}, {9, 10})

    def test_pending_bill_replay_restore_and_original_are_separate_from_spending(self):
        vendor = dict(id="vendor:22", name="Example Supply")
        bill = dict(id="bill:31", reference="S-48", party=vendor["id"], source="Upload", category="Supplies",
                    date="2024-01-12", due="2024-02-11", cents=4800, status="pending", filename="bill.pdf", file=FILE)
        self.package(bill, vendor)
        self.assertEqual(self.package(bill, vendor)["counts"], {"unchanged": 2})
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        queue = self.get("history?view=bills")
        self.assertEqual((queue["total"], queue["bill_count"]), (1, 1))
        item, = queue["items"]
        self.assertEqual((item["label"], item["party"], item["date"], item["due"], item["cents"]),
                         ("S-48", vendor["name"], bill["date"], bill["due"], 4800))
        self.assertEqual((item["source"], item["category"]), ("Upload", "Supplies"))
        saved, = self.get("history?ref=bill:31")["versions"]
        self.assertEqual(self.original("history/file?version=" + str(saved["version"])), PDF)
        self.post("history/receipt", 400, version=saved["version"])
        self.assertEqual(self.get("receipts")["receipts"], [])
        self.assertEqual(self.get("history")["report"]["totals"]["expense"], 0)
        self.assertFalse(self.get("expenses?month=2024-01")["totals"])
        self.assertEqual(self.get("books?start=2024-01-01&end=2024-02-29")["entries"], [])

    def test_partial_pending_bills_stay_visible_and_cannot_post(self):
        draft = dict(id="bill:7", reference="77", status="pending", vendor="Store")
        for change in (dict(entry="entry:1"), dict(status="paid"), dict(due="2024-02-31"),
                       dict(cents=0), dict(payment="pay"), dict(party="customer:8")):
            plan = self.post("history/preview", source="Example books", records=[dict(draft, **change)])
            self.assertFalse(plan["ready"])
        self.package(draft, dict(draft, id="bill:8", vendor="Other", date="2099-01-01"))
        queue = self.get("history?view=bills")
        self.assertEqual(queue["bill_count"], 2)
        self.assertEqual(queue["total"], 2)
        self.assertIn("Original file unavailable.", queue["warnings"]["bill:7"])
        self.assertIn("Bill date unknown.", queue["warnings"]["bill:7"])
        self.assertIsNone(queue["items"][0]["cents"])
        self.assertFalse(self.get("expenses?month=2024-01")["totals"])
