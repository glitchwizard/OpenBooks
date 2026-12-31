import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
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
            {"description": "x" * 2001}, {"description": None},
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


class LocalServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        server = ThreadingHTTPServer(("127.0.0.1", 0), openbooks.Handler)
        cls.addClassCleanup(server.server_close)
        server.db_path = Path(folder.name) / "expenses.sqlite3"
        server.demo = False
        openbooks.initialize(server.db_path)
        cls.server = server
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
            if status is None:
                response.read()
                return response.status
            self.assertEqual(response.status, status)
            return json.loads(response.read())


class LocalAPITests(LocalServer):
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


class BankReviewTests(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def upload(self, csv, account="Checking", status=200):
        return self.api("POST", {"account": account, "csv": csv}, path="/api/bank/import", status=status)

    def lines(self):
        return self.api("GET", path="/api/bank")["lines"]

    def options(self, line):
        return self.api("GET", path=f"/api/bank?id={line}")

    def decide(self, line, kind, target=None, status=200, **fields):
        return self.api("POST", {"kind": kind, "id": line, "target": target, **fields},
                        path="/api/bank/decide", status=status)

    def undo(self, key, status=200):
        return self.api("POST", {"decision_id": key}, path="/api/bank/undo", status=status)

    def test_refund_payees_are_distinct_after_reimport_and_restore(self):
        csv = ("date,description,amount,bank_text,id\n"
               "2024-02-01,Return note,12,Bank A,a\n2024-02-01,Return note,12,Bank B,b")
        self.upload(csv)
        for value in (None, False, "  ", "x" * 101, "a\x00b"):
            self.decide(1, "refund", account="Office supplies", payee=value, status=400)
        self.assertTrue(all(row["decision_id"] is None for row in self.lines()))
        self.decide(1, "refund", account="Office supplies", payee=" Paper House ")
        self.decide(2, "refund", account="Office supplies")
        self.assertEqual(self.upload(csv), {"added": 0, "skipped": 2})
        report_path = "/api/reports?start=2024-02-01&end=2024-02-29"
        report = self.api("GET", path=report_path)
        self.assertEqual(report["total"], -2400)
        self.assertEqual(report["categories_total"], {"Office supplies": -2400})
        self.assertEqual(sorted((x["id"], x["payee"], x["description"], x["bank_text"], x["cents"])
                                for x in report["expenses"]),
                         [(1, "Paper House", "Return note", "Bank A", -1200), (2, "", "Return note", "Bank B", -1200)])
        copy = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as restored:
            db.backup(restored)
        openbooks.initialize(copy)
        self.server.db_path = copy
        self.assertEqual(self.api("GET", path=report_path), report)
        first, second = self.lines()
        self.assertEqual((first["payee"], second["payee"]), ("Paper House", ""))
        self.undo(first["decision_id"])
        self.assertEqual(self.api("GET", path=report_path)["total"], -1200)
        self.decide(1, "refund", account="Office supplies", payee="")
        self.assertEqual(self.api("GET", path=report_path)["total"], -2400)
        self.assertEqual(self.lines()[0]["payee"], "")

    def test_card_refund_payee_follows_only_the_active_journal_entry(self):
        chart = {"csv": "code,name,type,parent,active\ncard1,Studio card,card,,yes"}
        plan = self.api("POST", chart, path="/api/books/preview")
        self.api("POST", dict(chart, token=plan["token"]), path="/api/books/chart")
        csv = ("date,description,amount,bank_text,id\n"
               "2024-02-01,Return note,12,Counter B,unknown\n2024-02-01,Return note,12,Counter A,named")
        self.upload(csv, "card1")
        ids = {row["imported_id"]: row["id"] for row in self.lines()}
        self.decide(ids["unknown"], "refund", account="Software")
        self.decide(ids["named"], "refund", account="Software", payee="Paper House")
        dates = "?start=2024-02-01&end=2024-02-29"

        def check(payee):
            self.assertEqual(self.upload(csv, "card1"), {"added": 0, "skipped": 2})
            entries = self.api("GET", path="/api/books" + dates)["entries"]
            for ref, raw, name in (("named", "Counter A", payee), ("unknown", "Counter B", "")):
                active = [r for r in entries if r["bank_text"] == raw]
                self.assertEqual([(r["account"], r["cents"]) for r in active], [("card1", 1200), ("Software", -1200)])
                for row in active:
                    self.assertEqual((row["source"], row["memo"], row["bank_description"], row["recorded_name"]),
                                     (f"Bank {ids[ref]}", "Return note", "Return note", name))
            self.assertEqual(self.api("GET", path="/api/reports" + dates)["total"], -2400)
            return entries

        before = check("Paper House")
        self.assertEqual(len(before), 4)
        self.restore_bank_copy()
        self.assertEqual(check("Paper House"), before)
        named, = [r for r in self.lines() if r["imported_id"] == "named"]
        self.undo(named["decision_id"])
        self.decide(named["id"], "refund", account="Software", payee="New supplier")
        after = check("New supplier")
        self.assertEqual(len(after), 8)
        retired = [r for r in after if r["bank_text"] is None]
        self.assertEqual(len(retired), 4)
        self.assertEqual(sum(r["reversal_of"] is not None for r in retired), 2)
        self.assertTrue(all(r["recorded_name"] is None and r["memo"] == "Return note" for r in retired))

    def test_older_refund_retains_description_without_guessing_payee(self):
        path = self.server.db_path.with_suffix(".old")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE bank_decisions (id INTEGER PRIMARY KEY AUTOINCREMENT,
                          kind TEXT, expense_id INTEGER UNIQUE, target TEXT)""")
            db.execute("INSERT INTO bank_decisions VALUES (7, 'refund', NULL, 'Meals')")
            db.execute("""CREATE TABLE bank_lines (id INTEGER PRIMARY KEY, account TEXT, source_key TEXT,
                          posted_on TEXT, memo TEXT, cents INTEGER, decision_id INTEGER, bank_text TEXT)""")
            db.execute("""INSERT INTO bank_lines VALUES
                          (4, 'Checking', 'id:r', '2024-02-03', 'Cafe return', 250, 7, 'Original note')""")
        self.server.db_path = path
        openbooks.initialize(path)
        openbooks.initialize(path)
        line, = self.lines()
        self.assertEqual(line["income_description"], "")
        self.assertEqual((line["decision_id"], line["payee"], line["memo"]), (7, "", "Cafe return"))
        entries = self.api("GET", path="/api/books?start=2024-02-01&end=2024-02-29")["entries"]
        self.assertEqual([r["recorded_name"] for r in entries], ["", ""])
        report = self.api("GET", path="/api/reports?start=2024-02-01&end=2024-02-29")
        refund, = report["expenses"]
        self.assertEqual((refund["payee"], refund["description"], refund["bank_text"], refund["cents"]),
                         ("", "Cafe return", "Original note", -250))

    def test_bank_description_does_not_become_an_unknown_payee(self):
        self.upload("date,description,amount\n2024-02-29,Card reference 8,-28")
        self.decide(1, "create", category="Other", status=400)
        self.decide(1, "create", category="Other", payee="")
        row, = self.api("GET")["expenses"]
        self.assertEqual((row["payee"], row["description"]), ("", "Card reference 8"))
        self.assertEqual(self.lines()[0]["payee"], "")

    def test_reimport_of_same_batch_preserves_identical_purchases(self):
        row = '2024-02-29,"Cafe, Inc",-12.00\n'
        data = "date,description,amount\n" + row * 2 + "2024-02-28,Store,-3\n"
        self.assertEqual(self.upload(data), {"added": 3, "skipped": 0})
        self.assertEqual(self.api("GET")["totals"], {})
        for line in self.lines()[:2]:
            self.assertTrue(line["similar"])
            self.decide(line["id"], "create", payee="Cafe", category="Meals")
        again = "\ufeffDATE,Description,Amount\r\n2024-02-28,Store,-3.00\r\n" + row * 2
        self.assertEqual(self.upload(again), {"added": 0, "skipped": 3})
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 2400})
        self.assertEqual(self.api("GET")["expenses"][0]["description"], "Cafe, Inc")
        self.assertEqual(self.upload("date,description,amount\n" + row)["added"], 1)
        self.assertTrue(next(r for r in self.lines() if r["id"] == 4)["similar"])
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 2400})

    def test_reference_conflict_rolls_back_whole_file_and_ids_are_per_account(self):
        header = "id,description,amount,date\n"
        data = header + "x1,Station,-25,2024-02-29\n"
        self.upload(data)
        self.assertEqual(self.upload(data, "Savings")["added"], 1)
        self.assertEqual(self.upload(data + "x2,Cafe,-1.40,2024-02-28")["skipped"], 1)
        self.upload(header + "x3,Taxi,-20,2024-02-01\nx1,Station,-30,2024-02-29", status=400)
        self.assertEqual(len(self.lines()), 3)

    def restore_bank_copy(self):
        target = self.server.db_path.with_suffix(".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(target)) as copy:
            db.backup(copy)
        openbooks.initialize(target)
        self.server.db_path = target

    def test_income_line_survives_restore_separately_from_memo_and_raw_text(self):
        data = ("date,description,amount,id,bank_text\n"
                "2024-02-29,Studio deposit,18.75,c1,Raw 54\n2024-02-28,,18.75,c2,Raw 55")
        self.upload(data)
        notes = ("Backdrop rental", "x" * 2000)
        for bad in (None, 0, "a\x00b", "x" * 2001):
            self.decide(1, "income", account="Interest", description=bad, status=400)
        for line, note in zip(self.lines(), notes):
            self.decide(line["id"], "income", account="Interest", description=note)
        self.assertEqual(self.upload(data)["skipped"], 2)
        self.restore_bank_copy()
        self.assertEqual(self.upload(data)["skipped"], 2)
        expected = [("Studio deposit", "Raw 54", notes[0]), ("", "Raw 55", notes[1])]
        self.assertEqual([(r["memo"], r["bank_text"], r["income_description"]) for r in self.lines()], expected)
        path = "/api/books?start=2024-02-01&end=2024-02-29"
        entries = self.api("GET", path=path)["entries"]
        income = [r for r in entries if r["account"] == "Interest"]
        self.assertEqual([(r["memo"], r["bank_text"], r["income_description"]) for r in income], expected)
        self.assertEqual([r["cents"] for r in income], [-1875, -1875])
        first = self.lines()[0]
        self.undo(first["decision_id"])
        self.decide(first["id"], "income", account="Interest")
        self.assertEqual(self.lines()[0]["income_description"], "")
        history = self.api("GET", path=path)["entries"]
        source = "Bank " + str(first["id"])
        self.assertCountEqual([r["income_description"] for r in history if r["source"] == source],
                              ["", "", None, None, None, None])

    def test_income_and_card_names_survive_repeat_restore_and_undo(self):
        chart = {"csv": "code,name,type,parent,active\ncard1,Studio card,card,,yes"}
        plan = self.api("POST", chart, path="/api/books/preview")
        self.api("POST", dict(chart, token=plan["token"]), path="/api/books/chart")
        header = "date,description,amount,id,bank_text\n"
        checking = header + "2024-02-29,Deposit,18.75,d,Raw 54\n2024-02-28,Pay card,-32,c,Raw 55"
        card = header + "2024-02-28,Received,32,r,Raw 56"
        self.upload(checking)
        self.upload(card, "card1")
        deposit, payment, receipt = self.lines()
        for bad in (None, 0, "  ", "a\x00b", "x" * 101):
            self.decide(deposit["id"], "income", account="Interest", payee=bad, status=400)
            self.decide(payment["id"], "transfer", receipt["id"], payee=bad, status=400)
        self.decide(deposit["id"], "income", account="Interest", description="Rental", payee="Delta Stage")
        self.decide(receipt["id"], "transfer", payment["id"], payee="Example Card")
        self.restore_bank_copy()
        self.assertEqual(self.upload(checking)["skipped"], 2)
        self.assertEqual(self.upload(card, "card1")["skipped"], 1)
        saved, outgoing, incoming = self.lines()
        self.assertEqual(outgoing["decision_id"], incoming["decision_id"])
        self.assertEqual([(r["payee"], r["memo"], r["bank_text"]) for r in self.lines()],
                         [("Delta Stage", "Deposit", "Raw 54"), ("Example Card", "Pay card", "Raw 55"),
                          ("Example Card", "Received", "Raw 56")])
        self.assertEqual(saved["income_description"], "Rental")
        path = "/api/books?start=2024-02-01&end=2024-02-29"
        entries = self.api("GET", path=path)["entries"]
        self.assertCountEqual([r["recorded_name"] for r in entries], ["Delta Stage"] * 2 + ["Example Card"] * 4)
        self.assertCountEqual([(r["account"], r["cents"]) for r in entries],
                              [("Checking", 1875), ("Interest", -1875), ("Checking", -3200), ("card1", 3200),
                               ("Transfers in transit", 3200), ("Transfers in transit", -3200)])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for table in ("expenses", "invoices", "payments", "deposit_links"):
                self.assertIsNone(db.execute("SELECT 1 FROM " + table).fetchone())
        self.undo(incoming["decision_id"])
        self.assertTrue(all(r["decision_id"] is None for r in self.lines()[1:]))
        self.decide(payment["id"], "transfer", receipt["id"])
        self.assertEqual([r["payee"] for r in self.lines()], ["Delta Stage", "", ""])
        self.assertFalse(any(r["recorded_name"] == "Example Card" for r in self.api("GET", path=path)["entries"]))

    def test_transfer_between_banks_cannot_take_a_card_name(self):
        header = "date,description,amount,id\n"
        self.upload(header + "2024-02-28,Move,-32,a")
        self.upload(header + "2024-02-28,Receive,32,b", "Savings")
        self.assertFalse(self.options(1)["transfer"][0]["card_repayment"])
        self.decide(1, "transfer", 2, payee="Example Card", status=400)
        self.assertTrue(all(r["decision_id"] is None for r in self.lines()))
        self.decide(1, "transfer", 2)
        self.assertTrue(all(not r["payee"] for r in self.lines()))

    def test_blank_credit_needs_stable_id_and_keeps_bank_text_after_restore(self):
        self.upload("date,description,amount\n2024-02-29,,18.75", status=400)
        data = "date,description,amount,id,bank_text\n2024-02-29,,18.75,c1,Raw credit"
        self.assertEqual(self.upload(data), {"added": 1, "skipped": 0})
        row, = self.lines()
        self.assertEqual((row["memo"], row["bank_text"], row["kind"]), ("", "Raw credit", None))
        self.assertEqual(self.upload(data), {"added": 0, "skipped": 1})
        self.upload(data.replace("Raw credit", "Different text"), status=400)
        self.decide(row["id"], "income", account="Interest")
        self.restore_bank_copy()
        self.assertEqual(self.upload(data)["skipped"], 1)
        saved, = self.lines()
        self.assertEqual(saved["payee"], "")
        self.assertEqual((saved["memo"], saved["bank_text"], saved["kind"]), ("", "Raw credit", "income"))
        entries = self.api("GET", path="/api/books?start=2024-02-01&end=2024-02-29")["entries"]
        self.assertEqual(sorted((e["account"], e["cents"]) for e in entries), [("Checking", 1875), ("Interest", -1875)])
        self.assertTrue(all(e["memo"] == e["bank_description"] == "" for e in entries))

    def test_blank_debit_keeps_original_bank_text_and_separate_purchase_description(self):
        chart = {"csv": "code,name,type,parent,active\ncard1,Studio card,card,,yes"}
        plan = self.api("POST", chart, path="/api/books/preview")
        self.api("POST", dict(chart, token=plan["token"]), path="/api/books/chart")
        self.api("POST", expense(amount="18.75", description="Paper for proofs"), status=201)
        header = "date,description,amount,id,bank_text\n"
        csv = header + "2024-02-29,,-18.75,d1,Raw supplier detail"
        self.assertEqual(self.upload(csv, "card1"), {"added": 1, "skipped": 0})
        row, = self.lines()
        self.assertEqual((row["memo"], row["bank_text"], row["kind"]), ("", "Raw supplier detail", None))
        self.assertEqual(row["matches"], 1)
        self.decide(row["id"], "match", 1)
        self.restore_bank_copy()
        self.assertEqual(self.upload(csv, "card1"), {"added": 0, "skipped": 1})
        self.upload(csv.replace("Raw supplier detail", "Changed"), "card1", status=400)
        saved, = self.lines()
        self.assertEqual((saved["memo"], saved["bank_text"], saved["kind"]), ("", "Raw supplier detail", "match"))
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1875})
        entries = self.api("GET", path="/api/books?start=2024-02-01&end=2024-02-29")["entries"]
        active = [e for e in entries if e["bank_description"] is not None]
        self.assertEqual(sorted((e["account"], e["cents"]) for e in active), [("Meals", 1875), ("card1", -1875)])
        self.assertTrue(all((e["bank_description"], e["bank_text"], e["description"]) ==
                            ("", "Raw supplier detail", "Paper for proofs") for e in active))
        self.undo(saved["decision_id"])
        self.assertEqual(self.lines()[0]["memo"], "")
        purchase, = self.api("GET")["expenses"]
        self.assertEqual(purchase["description"], "Paper for proofs")

    def test_bank_creation_keeps_expense_line_separate_after_link_and_restore(self):
        csv = "date,description,amount,id,bank_text\n2024-02-29,,-15.50,order,Counter sale"
        self.upload(csv)
        self.decide(1, "create", payee="", category="Office supplies", expense_description="Paper order")
        receipt = dict(vendor="Shop", amount="15.50", paid_on="2024-02-29")
        self.api("POST", receipt, path="/api/receipts/add")
        self.api("POST", dict(id=1, kind="match", expense_id=1), path="/api/receipts/link")
        self.restore_bank_copy()
        self.assertEqual(self.upload(csv), {"added": 0, "skipped": 1})
        linked, = self.api("GET", path="/api/receipts")["receipts"]
        self.assertEqual(linked["description"], "")
        self.assertEqual(linked["items"], [dict(description="Paper order", cents=1550)])
        self.assertEqual(linked["bank_entry"], dict(id=1, kind="create", posted_on="2024-02-29",
                                                    memo="", bank_text="Counter sale", cents=-1550))
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1550})
        self.undo(1, status=400)
        self.api("POST", dict(id=1, revision=2, expense_id=1), path="/api/receipts/unlink")
        self.undo(1)
        self.assertFalse(self.api("GET")["expenses"])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM expense_items").fetchone())
        row, = self.lines()
        self.assertEqual((row["memo"], row["bank_text"], row["kind"]), ("", "Counter sale", None))

    def test_bank_creation_preserves_purchase_memo_separately_from_description_and_item(self):
        data = ("date,description,amount,id,bank_text\n2024-02-12,Shop,-12,a,Raw one\n"
                "2024-02-13,Store,-18,b,Raw two\n2024-02-14,Kiosk,-5,c,Raw three")
        self.upload(data)
        for key, memo, item in [(1, "", "Cards"), (2, "Reprint", "Posters"), (3, "x" * 2000, "Paper")]:
            self.decide(key, "create", payee="Press", category="Office supplies",
                        expense_memo=memo, expense_description=item)
        self.api("POST", dict(vendor="Press", amount="18", paid_on="2024-02-13"), path="/api/receipts/add")
        self.api("POST", dict(id=1, kind="match", expense_id=2), path="/api/receipts/link")
        self.restore_bank_copy()
        self.assertEqual(self.upload(data), {"added": 0, "skipped": 3})
        purchases = {row["id"]: row for row in self.api("GET")["expenses"]}
        self.assertEqual([purchases[i]["description"] for i in (1, 2, 3)], ["", "Reprint", "x" * 2000])
        self.assertEqual(purchases[1]["items"], [dict(description="Cards", cents=1200)])
        linked, = self.api("GET", path="/api/receipts")["receipts"]
        self.assertEqual((linked["description"], linked["items"]), ("Reprint", [dict(description="Posters", cents=1800)]))
        self.assertEqual((linked["bank_entry"]["memo"], linked["bank_entry"]["bank_text"]), ("Store", "Raw two"))
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 3500})
        self.undo(1)
        row, = [r for r in self.lines() if r["id"] == 1]
        self.assertEqual((row["memo"], row["bank_text"], row["kind"]), ("Shop", "Raw one", None))
        self.decide(1, "create", payee="", category="Office supplies")
        replacement, = [r for r in self.api("GET")["expenses"] if not r["payee"]]
        self.assertEqual(replacement["description"], "Shop")

    def test_invalid_expense_memo_keeps_bank_row_pending(self):
        self.upload("date,description,amount\n2024-02-29,Shop,-10")
        for value in (None, False, 3, "bad\x00note", "x" * 2001):
            self.decide(1, "create", payee="", category="Other", expense_memo=value, status=400)
        self.assertFalse(self.api("GET")["expenses"])
        self.assertIsNone(self.lines()[0]["kind"])

    def test_optional_bank_creation_line_uses_item_validation_and_the_full_debit(self):
        self.upload("date,description,amount\n2024-02-29,Store,-12\n2024-02-29,Shop,-8")
        ids = {line["memo"]: line["id"] for line in self.lines()}
        for invalid in (None, 0, "   ", "a\x00b", "x" * 2001):
            self.decide(ids["Store"], "create", payee="Shop", category="Other", expense_description=invalid, status=400)
        self.assertFalse(self.api("GET")["expenses"])
        self.assertTrue(all(row["kind"] is None for row in self.lines()))
        description = "Paper\n" + "x" * 1994
        self.decide(ids["Store"], "create", payee="Shop", category="Other", expense_description=description)
        self.decide(ids["Shop"], "create", payee="", category="Other", expense_description="")
        report = self.api("GET", path="/api/reports?start=2024-02-01&end=2024-02-29")
        self.assertEqual(report["total"], 2000)
        by_memo = {e["description"]: e for e in report["expenses"]}
        self.assertEqual(by_memo["Store"]["items"], [dict(description=description, cents=1200)])
        self.assertNotIn("items", by_memo["Shop"])

    def test_blank_debit_requires_both_stable_id_and_original_text(self):
        self.upload("date,description,amount,bank_text\n2024-02-29,,-20,Raw text", status=400)
        header = "date,description,amount,id,bank_text\n"
        for bad in (",Raw", "ref,", "ref,   ", "ref," + "x" * 501):
            self.upload(header + "2024-02-28,,-10,one,Example\n2024-02-29,,-20," + bad, status=400)
        self.assertEqual(self.lines(), [])

    def test_invalid_import_never_partially_saves(self):
        start = "date,description,amount,id\n2024-02-28,Desk,-123,x\n"
        for bad in ["2024-02-30,Coffee,-1,y", "2024-02-29,Coffee,1.234,y",
                    "2024-02-29,Other,1,x", "2024-02-29,Coffee,-2,", "2024-02-29,,-1,y", "2024-02-29,,1,x",
                    "2024-02-29,,1.234,y", "2024-02-29,,1,",
                    "2024-02-29,A,0,y", '2024-02-29,"unfinished,1,y', "2024-02-29,Too,few"]:
            with self.subTest(bad=bad):
                self.upload(start + bad, status=400)
        self.upload(start, "Other", status=400)
        for invalid in [None, "", "date,description,amount", "date,date,amount\n1,A,-2", "x" * 262145]:
            self.upload(invalid, status=400)
        self.api("POST", {"csv": start, "account": "Checking"}, path="/api/bank/import",
                 headers={"Origin": "https://elsewhere.example"}, status=403)
        self.assertEqual(self.lines(), [])

    def test_matching_keeps_manual_expense_and_undo_preserves_new_category(self):
        self.api("POST", expense(amount="25"), status=201)
        before = self.api("GET")
        openbooks.initialize(self.server.db_path)
        self.upload("date,description,amount\n2024-02-29,Corner,-25\n")
        self.assertEqual(self.lines()[0]["matches"], 1)
        self.decide(1, "match", 1)
        self.assertEqual(self.api("GET"), before)
        self.api("PATCH", {"id": 1, "category": "Software"})
        self.assertEqual(self.lines()[0]["category"], "Software")
        key = self.lines()[0]["decision_id"]
        self.undo(key)
        self.assertEqual(self.api("GET")["expenses"][0]["category"], "Software")
        self.decide(1, "match", 1)
        self.undo(key, status=400)
        self.assertEqual(self.lines()[0]["kind"], "match")

    def test_two_simultaneous_links_only_claim_one_manual_payment(self):
        self.api("POST", expense(amount="12"), status=201)
        self.upload("date,description,amount\n2024-02-29,Shop,-12\n2024-02-29,Store,-12")
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda line: self.decide(line, "match", 1, status=None), (1, 2)))
        self.assertEqual(sorted(statuses), [200, 400])
        self.assertEqual(sum(line["kind"] == "match" for line in self.lines()), 1)
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1200})

    def test_transfer_references_distinguish_identical_pairs_after_restore_and_undo(self):
        header = "date,description,amount,id,bank_text\n"
        out = header + "2024-02-29,Move,-25,001,Debit\n2024-02-29,Move,-25,002,Debit"
        incoming = header + "2024-02-29,Move,25,001,North\n2024-02-29,Move,25,002,South"
        self.upload(out)
        self.upload(incoming, "Savings")
        choices = self.options(2)["transfer"]
        self.assertEqual([(x["id"], x["imported_id"], x["bank_text"]) for x in choices],
                         [(3, "001", "North"), (4, "002", "South")])
        self.decide(2, "transfer", 3)
        self.decide(4, "transfer", 1)
        self.assertEqual(self.upload(incoming, "Savings"), {"added": 0, "skipped": 2})
        copy = self.server.db_path.with_name("pairs.sqlite3")
        with closing(sqlite3.connect(self.server.db_path)) as source, closing(sqlite3.connect(copy)) as target:
            source.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)
        rows = {x["id"]: x for x in self.lines()}
        for left, right in ((1, 4), (2, 3), (3, 2), (4, 1)):
            self.assertEqual(rows[left]["paired_id"], right)
            self.assertEqual(rows[left]["paired_imported_id"], rows[right]["imported_id"])
            self.assertEqual(rows[left]["paired_account"], rows[right]["account"])
        self.undo(rows[3]["decision_id"])
        remaining = {x["id"]: x["paired_id"] for x in self.lines()}
        self.assertEqual(remaining, {1: 4, 2: None, 3: None, 4: 1})
        self.assertEqual(self.options(2)["transfer"], choices[:1])
        self.assertEqual(self.api("GET")["expenses"], [])

    def test_transfer_references_keep_batch_keys_out_of_nearby_choices(self):
        self.upload("date,description,amount,id\n2024-02-29,Move,-25,id:004")
        self.upload("date,description,amount\n2024-03-01,Move,25", "Savings")
        self.assertFalse(self.options(1)["transfer"])
        other, = self.api("GET", path="/api/bank?id=1&near=1")["transfer"]
        self.assertIsNone(other["imported_id"])
        self.assertNotIn("source_key", other)
        self.decide(1, "transfer", 2, near=True)
        debit, credit = sorted(self.lines(), key=lambda x: x["id"])
        for row in (debit, credit):
            self.assertNotIn("source_key", row)
            self.assertNotIn("paired_key", row)
        self.assertEqual((debit["imported_id"], credit["paired_imported_id"]), ("id:004", "id:004"))
        self.assertIsNone(credit["imported_id"])
        self.assertIsNone(debit["paired_imported_id"])
        self.assertEqual(debit["paired_id"], credit["id"])

    def test_ambiguous_transfer_requires_choice_then_undo_restores_both_sides(self):
        header = "date,description,amount\n"
        self.upload(header + "2024-02-29,Transfer,-500")
        self.upload(header + "2024-02-29,A,500\n2024-02-29,B,500", "Savings")
        self.assertEqual(self.lines()[0]["transfers"], 2)
        self.assertEqual(len(self.options(1)["transfer"]), 2)
        self.decide(1, "transfer", status=400)
        self.assertTrue(all(line["kind"] is None for line in self.lines()))
        self.decide(3, "transfer", 1)
        self.assertEqual([r["kind"] for r in self.lines()], ["transfer", None, "transfer"])
        self.decide(2, "transfer", 1, status=400)
        self.assertEqual(self.api("GET")["totals"], {})
        self.undo(self.lines()[2]["decision_id"])
        self.assertTrue(all(line["kind"] is None for line in self.lines()))

    def test_block_wrong_date_amount_direction_and_same_account(self):
        header = "date,description,amount\n"
        self.upload(header + "2024-02-29,Debit,-12\n2024-02-29,Refund,12")
        self.upload(header + "2024-02-28,Early,12\n2024-02-29,Other,11\n2024-02-29,Debit,-12", "Savings")
        self.api("POST", expense(amount="12", paid_on="2024-02-28"), status=201)
        self.assertEqual(self.options(1), {"transfer": [], "match": []})
        for bad in [1, 2, 3, 4, 5, None, 2**65, True, "3"]:
            self.decide(1, "transfer", bad, status=400)
        self.decide(1, "match", 1, status=400)
        self.decide(2, "create", payee="Incorrect", category="Other", status=400)
        self.assertTrue(all(row["decision_id"] is None for row in self.lines()))

    def test_create_uses_bank_amount_once_and_reversal_only_removes_created_expense(self):
        self.api("POST", expense(), status=201)
        original = self.api("GET")
        self.upload("date,description,amount\n2024-02-29,Travel,-0.01")
        self.decide(1, "create", category="Unknown", payee="Vendor", status=400)
        self.decide(1, "create", category="Travel", payee="Vendor", amount="900", paid_on="2025-09-01")
        self.decide(1, "create", category="Travel", payee="Vendor", status=400)
        self.assertEqual(self.api("GET")["totals"], {"2024-02": 1251})
        self.undo(self.lines()[0]["decision_id"])
        self.assertEqual(self.api("GET"), original)
        self.assertIsNone(self.lines()[0]["decision_id"])

    def test_original_database_upgrade_prevents_stale_edits_after_undo(self):
        path = self.server.db_path.with_name("original.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE expenses (
                id INTEGER PRIMARY KEY, paid_on TEXT NOT NULL, payee TEXT NOT NULL,
                category TEXT NOT NULL, description TEXT NOT NULL,
                cents INTEGER NOT NULL CHECK (typeof(cents) = 'integer' AND cents > 0)
            )""")
            db.execute("INSERT INTO expenses VALUES (7, '2024-02-03', 'Old store', 'Other', '', 250)")
        self.server.db_path = path
        openbooks.initialize(path)
        before = self.api("GET")["expenses"][0]
        self.upload("date,description,amount\n2024-02-29,Vendor,-25")
        self.decide(1, "create", category="Travel", payee="Vendor")
        removed_id = self.api("GET")["expenses"][0]["id"]
        self.undo(self.lines()[0]["decision_id"])
        openbooks.initialize(path)
        self.api("POST", expense(), status=201)
        self.api("PATCH", {"id": removed_id, "category": "Travel"}, status=400)
        current = self.api("GET")["expenses"]
        self.assertEqual(current[1], before)
        self.assertGreater(current[0]["id"], removed_id)
        self.assertEqual(current[0]["category"], "Meals")
