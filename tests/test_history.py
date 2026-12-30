import base64
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from http.client import HTTPConnection

import history
import openbooks
from test_openbooks import LocalServer


DAY = "2024-01-31"


def account(key, section, **props):
    return dict(id="account:" + key, name=key, section=section, active=True) | props


def entry(ref, debit, credit, cents, day=DAY, **attrs):
    return dict(id="entry:" + ref, date=day, description="Example " + ref, kind="purchase", postings=[
        dict(account="account:" + debit, cents=cents), dict(account="account:" + credit, cents=-cents)]) | attrs


def document(key, content, **fields):
    return dict(id="receipt:" + key, date=DAY, filename="slip.pdf", status="pending",
                file=base64.b64encode(b"%PDF-" + content).decode()) | fields


def invoice(ref, customer, cents, **fields):
    return dict(id="invoice:" + ref, reference=ref, date=DAY, due="2024-02-08", status="open",
                customer="customer:" + customer, cents=cents, lines=[dict(id="a", cents=cents)]) | fields


def payment(ref, customer, invoice_ref, cents, day=DAY, **fields):
    return dict(id="payment:" + ref, customer="customer:" + customer, date=day, cents=cents,
                allocations=[dict(invoice="invoice:" + invoice_ref, cents=cents)]) | fields


class HistoryCase(LocalServer):
    def setUp(self):
        self.server.db_path = self.server.db_path.with_name(self._testMethodName + ".sqlite3")
        openbooks.initialize(self.server.db_path)

    def get(self, query=""):
        return self.api("GET", path="/api/history" + query)

    def post(self, records, path="preview", status=200):
        return self.api("POST", dict(source="Example", records=records), status=status, path="/api/history/" + path)

    def save(self, records, changed=False):
        result = self.post(records)
        self.assertTrue(result["ready"], [item for item in result["items"] if "problem" in item][:6])
        path = "save?token=" + result["token"]
        if changed:
            self.post(records, path, 400)
            path += "&accept=1"
        self.post(records, path)
        return result

    def restore(self):
        copy = self.server.db_path.with_name(self.server.db_path.name + ".copy")
        with closing(sqlite3.connect(self.server.db_path)) as db, closing(sqlite3.connect(copy)) as target:
            db.backup(target)
        self.server.db_path = copy
        openbooks.initialize(copy)


class HistoryTests(HistoryCase):
    def test_transaction_list_ids_swapped_between_equal_charges_survive_restore_for_review(self):
        rows = [account("card", "card"), account("parts", "expense")]
        for key, original in (("001", "002"), ("002", "001"), ("003", "003")):
            rows.append(entry(key, "parts", "card", 1900, description="Lunch",
                              transaction_list={"Transaction ID": original, "Num": "1"}))
        warning = "Transaction list ID differs from the entry reference."
        expected = {"entry:001": [warning], "entry:002": [warning]}
        self.assertEqual(self.save(rows)["warnings"], expected)
        self.restore()
        result = self.post(rows[::-1], "compare")
        self.assertEqual(result["counts"], {"unchanged": 5})
        self.assertFalse(result["agrees"])
        self.assertEqual(result["warnings"], expected)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 5})
        for item in rows[2:]:
            detail = self.get("?ref=" + item["id"])
            self.assertEqual(detail["warnings"], expected.get(item["id"], []))
            version, = detail["versions"]
            self.assertEqual(version["record"], item)
        self.assertEqual(self.get()["report"]["totals"]["expense"], 5700)

    def test_transaction_list_id_reused_across_batches_warns_each_entry_until_corrected(self):
        first = entry("1", "parts", "card", 1900, transaction_list={"Transaction ID": "1"})
        base = [account("card", "card"), account("parts", "expense"), first]
        self.assertEqual(self.save(base)["warnings"], {})
        later = entry("01", "parts", "card", 1900, transaction_list={"Transaction ID": "1"})
        shared = "Multiple entries share this transaction list ID."
        preview = self.post([later])
        self.assertEqual(preview["warnings"][first["id"]], [shared])
        self.assertIn(shared, preview["warnings"][later["id"]])
        self.save([later])
        self.assertEqual(self.get("?ref=entry:1")["warnings"], [shared])
        fixed = dict(later, transaction_list={"Transaction ID": "01"})
        self.assertEqual(self.save([fixed], changed=True)["warnings"], {})
        self.assertTrue(self.post(base + [fixed], "compare")["agrees"])
        self.assertEqual(self.get("?ref=entry:1")["warnings"], [])
        latest, prior = self.get("?ref=entry:01")["versions"]
        self.assertEqual([latest["record"], prior["record"]], [fixed, later])

    def test_transaction_list_ids_use_exact_text_and_ignore_unknowns_and_document_numbers(self):
        rows = [account("card", "card"), account("parts", "expense")]
        for key, original in (("A", "A"), ("a", "a"), ("B:1", "B:1"), ("no", None), ("blank", "")):
            rows.append(entry(key, "parts", "card", 1900, transaction_list={"Transaction ID": original, "Num": "A"}))
        rows.append(entry("other", "parts", "card", 1900, transaction_list={"Num": "A"}))
        rows.append(entry("alone", "parts", "card", 1900))
        self.assertEqual(self.save(rows)["warnings"], {})
        self.assertTrue(self.post(rows, "compare")["agrees"])

    def test_compare_three_full_imports_after_restore_without_writing(self):
        customers = [dict(id=f"customer:{i}", name=f"Shop {i}") for i in range(30000)]
        for start in range(0, len(customers), 10000):
            self.save(customers[start:start + 10000])
        self.restore()

        same = self.post(customers[::-1], "compare")
        self.assertTrue(same["agrees"])
        self.assertFalse(same["ready"])
        self.assertEqual(same["counts"], {"unchanged": 30000})

        changed = customers.copy()
        changed[9999] = dict(changed[9999], name="Renamed")
        changed[20000] = dict(id="customer:extra", name="Another shop")
        result = self.post(changed, "compare")
        self.assertFalse(result["agrees"])
        self.assertEqual(result["counts"], {"unchanged": 29998, "changed": 1, "unexpected": 1, "missing": 1})
        self.assertEqual({r["id"]: r["state"] for r in result["items"] if r["state"] != "unchanged"},
                         {"customer:9999": "changed", "customer:20000": "unexpected", "customer:extra": "missing"})
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM source_revisions").fetchone()[0], len(customers))
            self.assertEqual(history.current(db), {row["id"]: row for row in customers})

    def test_comparison_limit_does_not_expand_preview_or_save(self):
        customer = dict(id="customer:shop", name="Shop")
        for path in ("preview", "save"):
            error = self.post([customer] * 10001, path, 400)
            self.assertIn("10,000", error["error"])
        error = self.post([customer] * 30001, "compare", 400)
        self.assertIn("30,000", error["error"])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            with self.assertRaisesRegex(ValueError, "Comparisons cannot save"):
                history.plan(db, dict(source="Example", records=[customer]), compare=True, save=True)

    def test_only_comparison_accepts_three_batches_of_bytes(self):
        for action, mib in (("preview", 16), ("save", 16), ("compare", 48)):
            # The server rejects an oversized Content-Length before reading the body.
            error = self.api("POST", path="/api/history/" + action, status=400,
                             headers={"Content-Length": str(mib * 1024 * 1024 + 1)})
            self.assertIn("size limit", error["error"])

        customer = dict(id="customer:one", name="One")
        self.save([customer])
        # Pad with JSON whitespace to test the exact byte limit independently of record count.
        body = json.dumps(dict(source="Example", records=[customer])).encode().ljust(48 * 1024 * 1024)
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=15)) as client:
            client.request("POST", "/api/history/compare", body, {"Content-Type": "application/json"})
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read())["agrees"])

    def deposit_pair(self, ref, bank, offset, kind="Deposit"):
        first = {"Transaction type": kind, "Transaction date": "01/31/2024", "Account Name": bank,
                 "Debit": "1,200.00", "Credit": "", "Cleared": "Reconciled",
                 "Num": "007", "Name": "Pine", "Description": ""}
        second = dict(first, Debit="", Credit="1200.00", Cleared="Uncleared" if kind == "Deposit" else "",
                      Num="", Name="", Description="Offset only")
        second["Account Name"] = offset
        return entry(ref, bank, offset, 120000, kind=kind, source_lines=[first, second])

    def test_deposit_detail_preserves_each_line_and_counts_each_entry_once_after_restore(self):
        records = [account("River", "bank"), account("Lake", "bank"), account("Sales", "income"),
                   account("Opening", "equity"), account("Due", "asset"),
                   self.deposit_pair("z", "River", "Sales"), self.deposit_pair("b", "Lake", "Opening"),
                   self.deposit_pair("a", "River", "Due", "Payment"),
                   entry("old", "Lake", "Sales", 500, "2024-01-30", kind="Deposit"),
                   entry("later", "Lake", "Sales", 400, "2024-02-01", kind="Payment")]
        self.save(records)
        query = "?start=" + DAY + "&end=" + DAY
        result = self.get(query)
        report = result["deposit_detail"]
        self.assertEqual(report["review"], [])
        lake, river = report["groups"]
        self.assertEqual([lake["account"], river["account"]], ["account:Lake", "account:River"])
        self.assertEqual([item["id"] for item in river["items"]], ["entry:a", "entry:z"])
        deposit, = lake["items"]
        self.assertEqual(deposit["lines"], [
            dict(account="Lake", number="007", name="Pine", description="", cleared="Reconciled", display_cents=120000),
            dict(account="Opening", number="", name="", description="Offset only", cleared="Uncleared", display_cents=120000)])
        payment = river["items"][0]
        self.assertEqual((payment["kind"], payment["date"]), ("Payment", DAY))
        self.assertEqual([(r["cleared"], r["display_cents"]) for r in payment["lines"]],
                         [("Reconciled", 120000), ("", -120000)])
        self.assertEqual(self.get()["deposit_detail"]["review"], ["entry:old", "entry:later"])
        self.restore()
        self.assertEqual(self.save(records[::-1])["counts"], {"unchanged": len(records)})
        again = self.get(query + "&q=unrelated&type=account")
        self.assertEqual(again["deposit_detail"], report)
        self.assertEqual(again["report"], result["report"])
        self.assertEqual(self.get("?ref=entry:b")["versions"][0]["record"], records[6])

    def test_deposit_detail_flags_unsupported_layouts_and_inconsistent_originals(self):
        accounts = [account("Bank", "bank"), account("Sales", "other_income"), account("Cash", "bank"),
                    account("Other", "income", account_list={"full_name": "Duplicate"}),
                    account("Duplicate", "income")]
        good = self.deposit_pair("ok", "Bank", "Sales")
        first, second = good["source_lines"]
        bad = [self.deposit_pair("ambiguous", "Bank", "Duplicate"),
               self.deposit_pair("banks", "Bank", "Cash"), self.deposit_pair("reversed", "Sales", "Bank"),
               self.deposit_pair("wrong", "Bank", "Sales", "Payment"),
               dict(good, id="entry:split", postings=[good["postings"][0],
                    dict(account="account:Sales", cents=-60000), dict(account="account:Other", cents=-60000)])]
        for i, lines in enumerate([None, [first], [first, None], [second, first],
                                   [dict(first, Credit="0.00"), second], [first, dict(second, Credit="1200.01")],
                                   [first, dict(second, Cleared="Unknown")], [dict(first, Name=[]), second],
                                   [first, dict(second, **{"Transaction type": "Payment"})],
                                   [first, dict(second, **{"Transaction date": "01/30/2024"})],
                                   [first, dict(second, **{"Account Name": "Other"})]]):
            bad.append(dict(good, id="entry:bad" + str(i), source_lines=lines))
        self.save(accounts + bad + [good, entry("ignore", "Cash", "Bank", 1000, kind="Transfer")])
        result = self.get()["deposit_detail"]
        self.assertEqual(result["review"], sorted(e["id"] for e in bad))
        group, = result["groups"]
        self.assertEqual([r["id"] for r in group["items"]], ["entry:ok"])

    def test_account_filter_keeps_the_two_sides_of_a_transfer_separate(self):
        transfer = entry("move", "Savings", "Checking", 120000, kind="Transfer", source_lines=[
            {"Transaction date": "01/31/2024", "Account Name": "Savings", "Debit": "1,200.00",
             "Credit": "", "Cleared": "Reconciled"},
            {"Transaction date": "01/31/2024", "Account Name": "Checking", "Debit": "",
             "Credit": "1200.00", "Cleared": "Uncleared"}])
        self.save([account("Savings", "bank"), account("Checking", "bank"), transfer])
        original = self.get("?type=entry")
        self.assertEqual(original["counts"], {"other": 1})
        for restored in (False, True):
            if restored:
                self.restore()
            for name, status in (("Savings", "reconciled"), ("Checking", "uncleared")):
                query = "?type=entry&account=account:" + name
                result = self.get(query + "&status=" + status.capitalize())
                self.assertEqual(result["counts"], {status: 1})
                self.assertEqual([(r["id"], r["status"]) for r in result["items"]], [("entry:move", status)])
                self.assertEqual(self.get(query + "&status=cleared")["total"], 0)
                self.assertEqual(result["report"], original["report"])
            self.assertEqual(self.get("?ref=entry:move")["versions"][0]["record"], transfer)

    def test_zero_transfer_needs_explicit_zero_on_one_side_of_each_selected_line(self):
        lines = [{"Transaction date": "01/31/2024", "Account Name": name,
                  "Debit": "0.00", "Credit": "", "Cleared": status}
                 for name, status in [("A", "Reconciled"), ("B", "Uncleared")]]
        zero = entry("zero", "A", "B", 0, kind="Transfer", source_lines=lines)
        blank = dict(zero, id="entry:blank", source_lines=[dict(lines[0], Debit=""), lines[1]])
        self.save([account("A", "bank"), account("B", "bank"), zero, blank])
        self.assertEqual(self.get("?type=entry&account=account:A")["counts"], {"reconciled": 1, "other": 1})
        self.assertEqual(self.get("?type=entry&account=account:B")["counts"], {"uncleared": 2})

    def test_card_status_requires_consistent_source_evidence(self):
        debit = {"Transaction date": "01/31/2024", "Account Name": "Card",
                 "Debit": "12.00", "Credit": "", "Cleared": "Cleared"}
        credit = dict(debit, Debit="", Credit="12.00", Cleared="Uncleared")

        def pair(key, lines, **extra):
            return entry(key, "Card", "Card", 1200, kind="Credit Card Credit", source_lines=lines, **extra)

        self.save([account("Card", "card"), pair("conflict", [debit, credit]),
                   pair("same", [debit, dict(credit, Cleared="Cleared")]),
                   pair("explicit", [debit, credit], status="review"),
                   pair("short", [debit]), pair("missing", [None, credit]),
                   pair("wrong", [dict(debit, Debit="12.01"), credit]),
                   pair("stale", [dict(debit, **{"Transaction date": "02/01/2024"}), credit]),
                   pair("swapped", [credit, debit]), pair("unknown", [debit, dict(credit, Cleared="")]),
                   pair("name", [debit, dict(credit, **{"Account Name": "Other"})])])
        query = "?type=entry&account=account:Card"
        self.assertEqual(self.get(query)["counts"], {"cleared": 1, "mixed": 1, "review": 1, "other": 7})
        self.assertEqual([r["id"] for r in self.get(query + "&status=cleared")["items"]], ["entry:same"])
        self.assertEqual(self.get(query + "&status=mixed")["items"][0]["id"], "entry:conflict")
        self.save([account("second", "card", name="Card")])
        self.assertEqual(self.get(query)["counts"], {"review": 1, "other": 9})

    def test_equity_spending_traces_split_without_posting_on_import_or_restore(self):
        source = entry("owner-paid", "supplies", "capital", 2500, kind="Journal Entry")
        source["postings"] = [dict(account="account:supplies", cents=700),
                              dict(account="account:travel", cents=1800),
                              dict(account="account:capital", cents=-2500)]
        rows = [account("supplies", "expense"), account("travel", "other_expense"),
                account("capital", "equity"), source]
        period = "?start=2024-01-31&end=2024-01-31"
        before = self.api("GET", path="/api/books" + period)
        self.save(rows)
        result = self.get(period)["spending_comparison"]
        self.assertEqual((result["historical"], result["working"], result["difference"]), (2500, 0, 2500))
        self.assertEqual((result["funded"], result["remaining"]), (2500, 0))
        item, = result["entries"]
        self.assertEqual((item["id"], item["date"], item["cents"]), (source["id"], DAY, 2500))
        self.assertEqual(item["costs"] + item["equity"], source["postings"])
        self.assertEqual(self.get("?ref=" + item["id"])["versions"][0]["record"], source)
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": 4})
        self.restore()
        self.assertEqual(self.get(period + "&q=absent")["spending_comparison"], result)
        self.assertEqual(self.api("GET", path="/api/books" + period), before)
        self.assertEqual(self.api("GET", path="/api/reports" + period)["expenses"], [])

    def test_spending_comparison_tracks_residual_refunds_reversals_and_period(self):
        credit = entry("return", "capital", "supplies", 300, kind="Journal Entry")
        mixed = entry("mixed", "supplies", "cash", 1000, kind="Journal Entry")
        mixed["postings"][1]["cents"] = -400
        mixed["postings"].append(dict(account="account:capital", cents=-600))
        rows = [account("supplies", "expense"), account("capital", "equity"), account("cash", "bank"),
                entry("prior", "supplies", "capital", 800, "2023-12-31"),
                entry("later", "supplies", "capital", 900, "2024-02-01"),
                entry("paid", "supplies", "capital", 2000, "2024-01-01"), credit, mixed]
        self.save(rows)
        query = "?start=2024-01-01&end=2024-01-31"
        self.api("POST", dict(paid_on=DAY, amount="8", category="Meals", payee=""), status=201)
        self.api("POST", dict(account="Checking", csv=f"date,description,amount\n{DAY},Return,1"),
                 path="/api/bank/import")
        self.api("POST", dict(kind="refund", id=1, account="Meals"), path="/api/bank/decide")
        working = self.api("GET", path="/api/reports" + query)
        self.assertEqual(working["total"], 700)
        result = self.get(query)["spending_comparison"]
        self.assertEqual(result["working"], working["total"])
        self.assertEqual((result["historical"], result["difference"]), (2700, 2000))
        self.assertEqual((result["funded"], result["remaining"]), (1700, 300))
        self.assertEqual([(r["id"], r["cents"]) for r in result["entries"]],
                         [("entry:paid", 2000), ("entry:return", -300)])
        self.assertEqual(self.api("GET", path="/api/reports" + query), working)

    def test_year_close_is_not_an_equity_reversal(self):
        self.save([account("supplies", "expense"), account("owner", "equity"),
                   account("retained", "equity", year_starts=["2025-01-01"]),
                   entry("paid", "supplies", "owner", 700),
                   entry("close", "retained", "supplies", 700, "2024-12-31",
                         kind="Closing Entry", closes_on="2025-01-01")])
        result = self.get("?start=2024-01-01&end=2025-01-01")["spending_comparison"]
        self.assertEqual((result["funded"], result["remaining"]), (700, 0))
        self.assertEqual([item["id"] for item in result["entries"]], ["entry:paid"])

    def test_equity_comparison_uses_latest_entry_and_excludes_provisional_closes(self):
        rows = [account("supplies", "expense"), account("owner", "equity"),
                account("retained", "equity", year_starts=["2025-01-01"]),
                entry("review", "supplies", "retained", 900, kind="Journal Entry"),
                entry("paid", "supplies", "owner", 400)]
        self.save(rows)
        revised = entry("paid", "supplies", "owner", 700)
        self.save([revised], changed=True)
        result = self.get("?start=2024-01-01&end=2025-01-01")
        self.assertIn("entry:review", result["report"]["review"])
        comparison = result["spending_comparison"]
        self.assertEqual((comparison["historical"], comparison["funded"]), (700, 700))
        self.assertEqual([item["id"] for item in comparison["entries"]], [revised["id"]])

    def test_offsetting_originals_keep_gross_activity_and_both_lines(self):
        transfer = entry("zero", "cash", "card", 0, kind="Transfer")
        credit = entry("offset", "card", "card", 2100, kind="Credit Card Credit")
        rows = [account("cash", "bank"), account("card", "card"), transfer, credit]
        self.assertEqual(set(self.save(rows)["warnings"]), {"entry:zero", "entry:offset"})
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 4})
        self.restore()
        for row in (transfer, credit):
            result = self.get("?ref=" + row["id"])
            self.assertTrue(result["warnings"])
            self.assertEqual([v["record"] for v in result["versions"]], [row])
        accounts = {r["id"]: r for r in self.get()["report"]["accounts"]}
        card = accounts["account:card"]
        self.assertEqual((card["debit"], card["credit"], card["ending"]), (2100, 2100, 0))
        self.assertEqual(accounts["account:cash"]["entries"], ["entry:zero"])
        self.assertEqual(self.post(rows, "compare")["counts"], {"unchanged": 4})
        changed = entry("offset", "card", "card", 2200, kind=credit["kind"])
        compare = self.post(rows[:2] + [changed], "compare")
        self.assertEqual(compare["counts"], {"unchanged": 2, "unexpected": 1, "changed": 1})
        self.assertEqual({r["state"]: r["id"] for r in compare["items"] if r["state"] != "unchanged"},
                         {"unexpected": transfer["id"], "changed": credit["id"]})
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for table in ("journal", "postings", "bank_decisions", "bank_lines", "expenses"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_offsetting_originals_require_exact_source_shapes(self):
        rows = [account("cash", "bank"), account("card", "card")]
        zero = entry("z", "cash", "card", 0, kind="Transfer")
        offset = entry("o", "card", "card", 2100, kind="Credit Card Credit")
        for bad in [zero | dict(kind="purchase"), offset | dict(kind="purchase"),
                    entry("z", "card", "card", 0, kind="Transfer"),
                    entry("o", "cash", "cash", 1, kind=offset["kind"]),
                    offset | dict(postings=offset["postings"][:1]),
                    zero | dict(postings=zero["postings"] * 2)]:
            self.assertFalse(self.post(rows + [bad])["ready"])
        for original in (zero, offset):
            for value in (None, False, 1, 0.0):
                bad = deepcopy(original)
                bad["postings"][0]["cents"] = value
                self.assertFalse(self.post(rows + [bad])["ready"])
            bad = deepcopy(original)
            del bad["postings"][0]["cents"]
            self.assertFalse(self.post(rows + [bad])["ready"])

    def test_replay_interrupt_rejection_and_stale_preview(self):
        first = entry("one", "fees", "cash", 1800)
        second = entry("two", "fees", "cash", 1800)
        rows = [account("cash", "bank"), account("fees", "expense"), first, second]
        self.assertEqual(self.post([first])["counts"], {"unlinked": 1})
        self.assertEqual(self.post([first, first])["counts"], {"duplicate": 1})
        self.assertFalse(self.post(rows + [dict(id="unsupported:1")])["ready"])
        self.assertEqual(self.get()["total"], 0)
        # Fail on the second write, after one record has been inserted.
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("""CREATE TRIGGER interruption BEFORE INSERT ON source_revisions WHEN NEW.ref='account:fees'
                          BEGIN SELECT raise(ABORT,'interrupted'); END""")
        token = self.post(rows)["token"]
        self.post(rows, "save?token=" + token, 500)
        self.assertEqual(self.get()["total"], 0)
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("DROP TRIGGER interruption")
        self.save(rows[:-1])
        self.post(rows, "save?token=" + token, 400)
        self.assertEqual(self.save([first, second])["counts"], {"new": 1, "unchanged": 1})
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 4})
        self.assertEqual(self.get()["report"]["totals"]["expense"], 3600)
        self.assertEqual(self.post([entry("one", "fees", "cash", 1200)])["counts"], {"changed": 1})
        self.assertEqual(len(self.get("?ref=entry:one")["versions"]), 1)
        self.assertTrue(self.post(rows, "compare")["agrees"])
        self.assertEqual(self.api("GET", path="/api/books?start=2024-01-01&end=2024-12-31")["entries"], [])

    def test_classification_hierarchy_closed_year_and_refund(self):
        rows = [account("cash", "bank"), account("work", "income"), account("interest", "other_income"),
                account("overhead", "expense"), account("other", "other_expense"),
                account("fee1", "expense", name="Fees", parent="account:overhead"),
                account("fee2", "other_expense", name="Fees", parent="account:other"),
                entry("income", "cash", "work", 12000), entry("interest", "cash", "interest", 400),
                entry("ops", "fee1", "cash", 3000), entry("extra", "fee2", "cash", 500),
                entry("refund", "cash", "fee1", 600, "2025-01-02", kind="credit")]
        self.save(rows)
        misclassified = deepcopy(rows)
        misclassified[6].update(section="expense", parent="account:overhead")
        diffs = self.post(misclassified, "compare?end=2024-12-31")["differences"]
        self.assertEqual({d["field"] for d in diffs}, {"expense", "other_expense", "operating"})
        self.save([dict(rows[5], name="Fees and supplies"), dict(rows[6], active=False)], changed=True)
        totals = self.get("?end=2024-12-31")["report"]["totals"]
        self.assertEqual((totals["expense"], totals["other_expense"], totals["profit"]), (3000, 500, 8900))
        partial = self.get("?start=2025-01-01&end=2025-01-02")["report"]
        self.assertEqual(partial["totals"]["expense"], -600)
        self.assertEqual(next(r for r in partial["accounts"] if r["id"] == "account:cash")["opening"], 8900)
        self.assertFalse(self.post([dict(rows[6], parent=rows[5]["id"])])["ready"])
        self.assertFalse(self.post([dict(rows[5], code="Checking")])["ready"])
        self.assertFalse(self.post([dict(rows[1], code="Interest"), dict(rows[2], code="Interest")])["ready"])

    def statement_list(self):
        repeated = dict(downloaded=DAY, label="winter.pdf")
        return dict(id="statement_list:winter", account="account:cash", date="2024-02-05",
                    unreconciled=[repeated, deepcopy(repeated), dict(downloaded=DAY, label="2024-01-29 11:00:00")],
                    reconciled=[dict(start=DAY, end=DAY, downloaded="2024-02-01")])

    def test_statement_list_repeats_and_account_links_survive_restore_without_posting(self):
        bank = account("cash", "bank")
        report = dict(id="reconciliation:r", account=bank["id"], date=DAY, reconciled_on=DAY, closing=500)
        self.save([bank, report])
        before = self.get()["report"]
        listing = self.statement_list()
        self.save([listing])
        self.restore()
        self.assertEqual(self.save([listing])["counts"], {"unchanged": 1})
        detail = self.get("?ref=" + listing["id"])
        self.assertEqual(detail["versions"][0]["record"], listing)
        self.assertEqual(detail["related"], [bank["id"]])
        self.assertIn("unverified", " ".join(detail["warnings"]))
        found = self.get("?type=statement_list&account=account:cash&q=winter.pdf")
        self.assertEqual(found["items"][0]["status"], "observed")
        self.assertEqual(self.get("?type=statement_list&end=" + DAY)["total"], 0)
        self.assertEqual(self.get("?type=statement")["total"], 0)
        self.assertEqual(self.get("?type=reconciliation")["total"], 1)
        self.assertEqual(self.get()["report"], before)
        for change in ("omit", "swap", "move", "date", "label", "period"):
            other = deepcopy(listing)
            a, b = other["unreconciled"], other["reconciled"]
            if change == "omit":
                a.pop(1)
            elif change == "swap":
                a.reverse()
            elif change == "move":
                b.append(a.pop())
            elif change == "date":
                a[1]["downloaded"] = "2024-02-02"
            elif change == "label":
                a[1]["label"] = "summer.pdf"
            else:
                b[0]["start"] = "2024-01-01"
            check = self.post([bank, report, other], "compare")
            self.assertEqual(check["counts"], {"unchanged": 2, "changed": 1}, change)
            self.assertFalse(check["differences"])

    def test_statement_list_distinguishes_empty_from_unchecked_categories(self):
        listed = dict(id="statement_list:card", account="account:card", date=DAY, reconciled=[])
        self.save([account("card", "card"), listed])
        checked = dict(listed, unreconciled=[])
        self.assertEqual(self.save([checked], changed=True)["items"][0]["fields"], ["unreconciled"])
        self.restore()
        versions = self.get("?ref=" + listed["id"])["versions"]
        self.assertEqual([v["record"] for v in versions], [checked, listed])

    def test_statement_list_checks_each_position_and_requires_a_bank_or_card(self):
        bank = account("cash", "bank")
        listing = self.statement_list()
        self.assertFalse(self.post([account("cash", "income"), listing])["ready"])
        self.assertFalse(self.post([listing])["ready"])
        for row in (None, {}, dict(label="a"), dict(downloaded=DAY), dict(downloaded=DAY, label=" "),
                    dict(downloaded=DAY, start=DAY), dict(downloaded=DAY, end=DAY),
                    dict(downloaded=DAY, start=DAY, end="2024-01-01"),
                    dict(downloaded=DAY, start=DAY, end=DAY, label="a"),
                    dict(downloaded="2024-02-30", label="a"), dict(downloaded=DAY, label="a", closing=0),
                    dict(downloaded=DAY, label="https://example.invalid/secret.pdf")):
            bad = dict(listing, reconciled=listing["reconciled"] + [row])
            data = self.post([bank, bad])
            self.assertFalse(data["ready"], row)
            self.assertIn("Reconciled row 2", next(i["problem"] for i in data["items"] if "problem" in i))
        for bad in (dict(listing, unreconciled=None), dict(listing, reconciled={}),
                    dict(listing, cleared=[]), dict(listing, opening=0),
                    dict(id=listing["id"], account=bank["id"], date=DAY)):
            self.assertFalse(self.post([bank, bad])["ready"])
        self.assertEqual(self.get("?type=statement_list")["total"], 0)

    def test_reconciliation_labels_follow_each_versions_account_without_changing_signs(self):
        report = dict(opening=10000, cleared_in=2300, cleared_out=-700, register=11600,
                      later_cleared=0, later_uncleared=0, later_register=11600, as_of=DAY,
                      lines=[dict(group="cleared_in", date=DAY, type="Expense", cents=2300),
                             dict(group="cleared_out", date=DAY, type="Credit Card Payment", cents=-700)])
        row = dict(id="reconciliation:r", account="account:c", date=DAY,
                   reconciled_on=DAY, closing=11600, detail=report)
        accounts = [account("b", "bank"), account("c", "card")]
        self.save([*accounts, row])
        revised = dict(row, account="account:b")
        self.save([revised], changed=True)
        self.restore()
        versions = self.get("?ref=reconciliation:r")["versions"]
        self.assertEqual([v["account_section"] for v in versions], ["bank", "card"])
        self.assertEqual([v["record"] for v in versions], [revised, row])
        self.save([account("c", "bank")], changed=True)
        versions = self.get("?ref=reconciliation:r")["versions"]
        self.assertEqual([v["account_section"] for v in versions], ["bank", None])
        self.assertEqual(versions[1]["record"], row)

    def test_reconciliation_detail_checks_each_cutoff_and_restores_original_order(self):
        report = dict(opening=10000, cleared_out=-2300, cleared_in=500, outstanding=-200, register=8000,
                      later_cleared=100, later_uncleared=200, later_register=8300, as_of="2024-04-09",
                      lines=[dict(group="cleared_out", date="2024-03-25", type="Expense", cents=-2300),
                             dict(group="cleared_in", date="2024-03-27", type="Deposit", cents=500),
                             dict(group="outstanding", date="2024-03-31", type="Expense", cents=-200),
                             dict(group="later_cleared", date="2024-04-01", type="Deposit", cents=100),
                             *[dict(group="later_uncleared", date="2024-04-09", type="Deposit",
                                    reference="", payee="", cents=100) for _ in range(2)]])
        row = dict(id="reconciliation:r", account="account:b", date="2024-03-31",
                   reconciled_on="2024-04-05", closing=8200, detail=report)
        records = [account("b", "bank"), row]
        self.save(records)
        self.assertEqual(self.save(records)["counts"], {"unchanged": 2})
        for field in ("opening", "register", "later_register", "cleared_out", "cleared_in",
                      "outstanding", "later_cleared", "later_uncleared"):
            with self.subTest(field=field):
                wrong = dict(report, **{field: report[field] + 1})
                self.assertFalse(self.post([dict(row, detail=wrong)])["ready"])
        for index, patch in [(2, dict(cents=-300)), (2, dict(date="2024-04-01")), (1, dict(group="unknown")),
                             (3, dict(date="2024-03-31")), (4, dict(date="2024-04-10")), (4, dict(payee=1))]:
            wrong = deepcopy(report)
            wrong["lines"][index].update(patch)
            self.assertFalse(self.post([dict(row, detail=wrong)])["ready"])
        self.assertFalse(self.post([dict(row, closing=8201)])["ready"])
        self.restore()
        data = self.get("?ref=reconciliation:r")
        self.assertTrue(data["versions"][0]["checked_detail"])
        self.assertEqual(data["versions"][0]["record"], row)
        self.assertIn("Report arithmetic checked", data["warnings"][0])
        self.assertEqual(self.get("?type=statement")["total"], 0)
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM journal").fetchone())

    def test_original_cleared_counts_detect_merged_expenses_even_when_balanced(self):
        expense = dict(group="cleared_out", date=DAY, type="Expense", cents=-1250)
        lines = [dict(expense, reference="River", payee=""), dict(expense, reference="", payee="River")]
        report = dict(opening=10000, register=7500, cleared_out=-2500, cleared_in=0, lines=lines,
                      cleared_counts=dict(cleared_out=2, cleared_in=0))
        row = dict(id="reconciliation:r", account="account:b", date=DAY, closing=7500,
                   reconciled_on=DAY, detail=report)
        records = [account("b", "bank"), row]
        self.save(records)
        self.assertEqual(self.save(records)["counts"], {"unchanged": 2})
        self.restore()
        merged = dict(report, lines=[dict(expense, cents=-2500)])
        self.assertFalse(self.post([dict(row, detail=merged)])["ready"])
        saved, = self.get("?ref=reconciliation:r")["versions"]
        self.assertTrue(saved["checked_detail"])
        self.assertEqual(saved["record"], row)

    def test_cleared_counts_check_each_reported_direction_including_zero(self):
        payment = dict(group="cleared_out", date=DAY, type="Credit Card Payment", cents=-2500)
        charge = dict(group="cleared_in", date=DAY, type="Expense", cents=1250)
        report = dict(opening=10000, register=10000, cleared_out=-2500, cleared_in=2500,
                      lines=[payment, charge, charge])
        row = dict(id="reconciliation:r", account="account:c", date=DAY, closing=10000,
                   reconciled_on=DAY, detail=report)
        self.save([account("c", "card"), row])
        partial = dict(row, detail=dict(report, cleared_counts={"cleared_in": 2}))
        self.save([partial], changed=True)
        self.restore()
        current, previous = self.get("?ref=reconciliation:r")["versions"]
        self.assertEqual((current["record"], previous["record"]), (partial, row))
        for counts in (None, [], {}, {"outstanding": 0}, {"cleared_out": True}, {"cleared_in": "2"},
                       {"cleared_in": 2.0}, {"cleared_out": -1}, {"cleared_in": 0},
                       {"cleared_out": 2, "cleared_in": 1}):
            with self.subTest(counts=counts):
                wrong = dict(report, cleared_counts=counts)
                self.assertFalse(self.post([dict(row, detail=wrong)])["ready"])

    def test_statement_date_only_report_keeps_later_activity_unknown(self):
        report = dict(opening=10000, cleared_out=0, cleared_in=2300, outstanding=700, register=13000,
                      lines=[dict(group="cleared_in", date=DAY, type="Deposit", cents=2300),
                             dict(group="outstanding", date=DAY, type="Transfer", cents=700)])
        row = dict(id="reconciliation:a", account="account:b", date=DAY, closing=12300,
                   reconciled_on="2024-02-01", detail=report)
        later = dict(as_of="2024-02-01", later_cleared=0, later_uncleared=0, later_register=13000)
        zero = dict(row, id="reconciliation:b", detail=dict(report, **later))
        records = [account("b", "bank"), row, zero]
        self.save(records)
        self.assertEqual(self.save(records)["counts"], {"unchanged": 3})
        self.restore()
        for original in (row, zero):
            version, = self.get("?ref=" + original["id"])["versions"]
            self.assertTrue(version["checked_detail"])
            self.assertEqual(version["record"], original)
        for key in later:
            for patch in ({key: later[key]}, {k: v for k, v in later.items() if k != key}):
                with self.subTest(fields=patch):
                    self.assertFalse(self.post([dict(row, detail=dict(report, **patch))])["ready"])
        for group in ("later_cleared", "later_uncleared"):
            pair = [dict(group=group, date=later["as_of"], type="Transfer", cents=n) for n in (100, -100)]
            wrong = dict(report, lines=report["lines"] + pair)
            self.assertFalse(self.post([dict(row, detail=wrong)])["ready"])
            self.assertTrue(self.post([dict(row, detail=dict(wrong, **later))])["ready"])
        for patch in (dict(register=12999), dict(outstanding=699), dict(opening=9999),
                      dict(lines=[report["lines"][0]]), dict(later_register=None)):
            self.assertFalse(self.post([dict(row, detail=dict(report, **patch))])["ready"])

    def test_absent_outstanding_section_stays_absent_after_restore(self):
        report = dict(opening=8200, cleared_out=0, cleared_in=0, register=8200, later_cleared=0,
                      later_uncleared=0, later_register=8200, as_of=DAY, lines=[])
        row = dict(id="reconciliation:a", account="account:b", date=DAY, reconciled_on=DAY,
                   closing=8200, detail=report)
        zero = dict(row, id="reconciliation:b", detail=dict(report, outstanding=0))
        records = [account("b", "bank"), row, zero]
        self.save(records)
        self.assertEqual(self.save(records)["counts"], {"unchanged": 3})
        self.restore()
        for expected in (row, zero):
            version, = self.get("?ref=" + expected["id"])["versions"]
            self.assertTrue(version["checked_detail"])
            self.assertEqual(version["record"], expected)
        pair = [dict(group="outstanding", date=DAY, type="Expense", cents=c) for c in (-200, 200)]
        for patch in (dict(lines=pair), dict(lines=pair[:1], register=8000, later_register=8000),
                      dict(register=8100, later_register=8100), dict(outstanding=None)):
            self.assertFalse(self.post([dict(row, detail=dict(report, **patch))])["ready"])
        self.assertTrue(self.post([dict(row, detail=dict(report, outstanding=0, lines=pair))])["ready"])
        for field in ("cleared_in", "cleared_out", "later_cleared", "later_uncleared"):
            missing = report.copy()
            del missing[field]
            self.assertFalse(self.post([dict(row, detail=missing)])["ready"])

    def test_change_report_is_bound_to_one_session_and_preserves_order(self):
        base = dict(opening=8200, cleared_out=0, cleared_in=0, register=8200,
                    later_cleared=0, later_uncleared=0, later_register=8200, as_of=DAY, lines=[])
        deleted = dict(date=DAY, type="Deposit", reference="", payee="", original=500, current=0,
                       change="Deleted", amount_change=500)
        edited = dict(deleted, type="Expense", reference="P-1", payee="Paper Shop", original=100,
                      current=200, change="Edited", amount_change=-100)
        row = dict(id="reconciliation:a", account="account:b", date=DAY, reconciled_on=DAY, closing=8200,
                   detail=base, changes=0)
        other = dict(row, id="reconciliation:b", changes=900, detail=dict(base, change_lines=[deleted, edited, deleted]))
        records = [account("b", "bank"), row, other]
        self.save(records)
        self.assertEqual(self.save(records)["counts"], {"unchanged": 3})
        self.restore()
        for expected in (row, other):
            saved, = self.get("?ref=" + expected["id"])["versions"]
            self.assertTrue(saved["checked_detail"])
            self.assertEqual(saved["record"], expected)
        self.assertFalse(self.post([dict(row, detail=other["detail"])])["ready"])
        self.assertTrue(self.post([dict(row, detail=dict(base, change_lines=[]))])["ready"])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for table in ("journal", "statements", "cleared", "bank_lines"):
                self.assertIsNone(db.execute("SELECT 1 FROM " + table).fetchone())

    def change_example(self):
        fields = dict(date=DAY, type="Expense", reference="", payee="Elm")
        line = dict(fields, group="cleared_out", cents=-2500)
        deletion = dict(fields, change="Deleted", original=2500, current=0, amount_change=2500)
        move = dict(deletion, change="Moved", current=2500, payee="Oak")
        report = dict(opening=10000, cleared_out=-5000, cleared_in=0, register=5000,
                      cleared_counts={"cleared_out": 2, "cleared_in": 0},
                      lines=[line, dict(line, payee="Oak")], change_lines=[deletion, move])
        return dict(id="reconciliation:report", date=DAY, account="account:b", reconciled_on=DAY,
                    closing=5000, changes=5000, detail=report)

    def test_reused_cleared_line_warns_across_actions_and_survives_restore(self):
        self.save([account("b", "bank")])
        original = self.get()["report"]
        row = self.change_example()
        self.assertEqual(len(self.post([row])["warnings"][row["id"]]), 1)
        row["detail"]["change_lines"][1]["payee"] = "Elm"
        other = dict(self.change_example(), id="reconciliation:other")
        info = self.save([row, other])
        warnings = info["warnings"][row["id"]]
        self.assertIn("only 1 cleared", " ".join(warnings[1:]))
        self.assertIn("1, 2", " ".join(warnings[1:]))
        self.assertEqual(len(info["warnings"][other["id"]]), 1)
        self.restore()
        self.assertEqual(self.save([other, row])["counts"], {"unchanged": 2})
        self.assertEqual(self.get()["report"], original)
        saved = self.get("?ref=" + row["id"])
        self.assertEqual(saved["versions"][0]["record"], row)
        self.assertEqual(saved["warnings"], warnings)
        checked = self.post([account("b", "bank"), row, other], "compare")
        self.assertEqual(checked["warnings"][row["id"]], warnings)
        self.assertFalse(checked["differences"])

    def test_identical_cleared_lines_leave_individual_matches_open(self):
        row = self.change_example()
        row["detail"]["lines"][1]["payee"] = "Elm"
        changes = row["detail"]["change_lines"]
        changes[1] = changes[0].copy()
        info = self.save([account("b", "card"), row])
        warnings = info["warnings"][row["id"]]
        self.assertIn("multiple cleared", " ".join(warnings[1:]))
        self.assertNotIn("only", " ".join(warnings[1:]))
        self.assertEqual(self.get("?ref=" + row["id"])["related"], ["account:b"])
        changes.pop()
        row["changes"] = 2500
        self.assertIn("multiple cleared", " ".join(self.post([row])["warnings"][row["id"]]))

    def test_change_comparison_uses_original_fields_and_only_cleared_rows(self):
        self.save([account("b", "bank")])
        for patch in (dict(date="2024-01-30"), dict(type="Transfer"), dict(payee=""),
                      dict(reference="Elm", payee=""), dict(original=2400), dict(amount_change=-2500)):
            with self.subTest(patch=patch):
                row = self.change_example()
                first, second = row["detail"]["change_lines"]
                first.update(patch)
                row["changes"] = first["amount_change"] + second["amount_change"]
                info = self.post([row])
                self.assertTrue(info["ready"])
                self.assertIn("no cleared", " ".join(info["warnings"][row["id"]]))
        row = self.change_example()
        detail = row["detail"]
        first = detail["lines"][0]
        detail["lines"].append(dict(first, group="outstanding"))
        detail.update(outstanding=-2500, register=2500)
        del first["reference"]
        self.assertIn("no cleared", " ".join(self.post([row])["warnings"][row["id"]]))
        detail["change_lines"][0]["change"] = "Edited"
        self.assertEqual(len(self.post([row])["warnings"][row["id"]]), 1)

    def test_opposite_changes_can_net_to_zero_on_a_card(self):
        row = self.change_example()
        detail = row["detail"]
        detail["lines"][1].update(group="cleared_in", cents=2500)
        detail.update(cleared_in=2500, cleared_out=-2500, register=10000,
                      cleared_counts={"cleared_in": 1, "cleared_out": 1})
        detail["change_lines"][1]["amount_change"] = -2500
        row.update(changes=0, closing=10000)
        self.save([account("b", "card")])
        self.assertEqual(len(self.post([row])["warnings"][row["id"]]), 1)
        detail["change_lines"].reverse()
        for item in detail["change_lines"]:
            item["amount_change"] *= -1
        self.assertIn("no cleared", " ".join(self.post([row])["warnings"][row["id"]]))

    def test_incomplete_or_conflicting_change_rows_fail_preview(self):
        change = dict(date=DAY, type="Deposit", original=500, current=0, change="Deleted", amount_change=500)
        report = dict(opening=8200, cleared_out=0, cleared_in=0, register=8200, later_cleared=0,
                      later_uncleared=0, later_register=8200, as_of=DAY, lines=[], change_lines=[change])
        row = dict(id="reconciliation:r", date=DAY, reconciled_on=DAY, closing=8200,
                   account="account:b", detail=report)
        self.save([account("b", "bank")])
        self.assertFalse(self.post([row])["ready"])
        row["changes"] = 500
        self.assertTrue(self.post([row])["ready"])
        for bad in (None, [], {}, [None], [dict(change, current=False)], [dict(change, original=None)],
                    [dict(change, change="")], [dict(change, date="2024-02-30")], [dict(change, reference=42)],
                    [dict(change, amount_change=450)]):
            with self.subTest(bad=bad):
                self.assertFalse(self.post([dict(row, detail=dict(report, change_lines=bad))])["ready"])

    def test_older_unchecked_detail_stays_readable_but_cannot_pass_a_new_preview(self):
        import json
        row = dict(id="reconciliation:r", account="account:b", date=DAY, reconciled_on=DAY, closing=500)
        self.save([account("b", "bank"), row])
        legacy = dict(row, detail="Original notes")
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("UPDATE source_revisions SET payload=? WHERE ref=?", (json.dumps(legacy), row["id"]))
        self.restore()
        data = self.get("?ref=reconciliation:r")
        self.assertFalse(data["versions"][0]["checked_detail"])
        self.assertEqual(data["versions"][0]["record"], legacy)
        self.assertIn("Unverified report detail", data["warnings"][0])
        self.assertFalse(self.post([legacy])["ready"])
        self.save([account("another", "bank")])

    def test_reconciliation_summaries_keep_both_dates_without_creating_closes(self):
        earlier = dict(id="reconciliation:a", account="account:card", date=DAY,
                       reconciled_on="2024-02-05", closing=-5000, changes=-100, attachments_listed=True)
        later = dict(earlier, id="reconciliation:b", changes=0, auto_adjustment=0, attachments_listed=False)
        items = [account("card", "card"), earlier, later]
        self.save(items)
        self.assertEqual(self.save(items)["counts"], {"unchanged": 3})
        self.restore()
        query = "?type=reconciliation&account=account:card&status=summary&start=" + DAY + "&end=" + DAY
        result = self.get(query)
        self.assertEqual(result["counts"], {"summary": 2})
        new, old = result["items"]
        self.assertEqual((old["reconciled_on"], old["closing"], old["changes"]), ("2024-02-05", -5000, -100))
        self.assertIsNone(old["auto_adjustment"])
        self.assertTrue(old["attachments_listed"])
        self.assertEqual((new["changes"], new["auto_adjustment"], new["attachments_listed"]), (0, 0, False))
        self.assertEqual(self.get("?type=reconciliation&start=2024-02-01")["total"], 0)
        self.assertEqual(self.get("?type=statement")["total"], 0)
        self.assertIn("Summary only", self.get("?ref=reconciliation:a")["warnings"][0])
        self.save([dict(earlier, changes=-250)], changed=True)
        self.restore()
        versions = self.get("?ref=reconciliation:a")["versions"]
        self.assertEqual([v["record"]["changes"] for v in versions], [-250, -100])
        self.assertEqual(self.get("?ref=reconciliation:b")["versions"][0]["record"], later)
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for table in ("statements", "cleared", "journal", "bank_lines"):
                self.assertIsNone(db.execute("SELECT 1 FROM " + table).fetchone())

    def test_repeated_reconciliations_sort_by_end_then_work_day_then_original_position(self):
        base = dict(account="account:bank", date=DAY, reconciled_on="2024-02-06", closing=5000)
        earlier = dict(base, id="reconciliation:z", reconciled_on="2024-02-01", source_order=1)
        later_end = dict(base, id="reconciliation:next", date="2024-02-02", reconciled_on="2024-02-03")
        unknown = dict(base, id="reconciliation:unknown")
        same_day = [dict(base, id=f"reconciliation:{i}", source_order=i, changes=i)
                    for i in range(102, 0, -1)]
        records = [account("bank", "bank"), unknown, earlier, later_end, *same_day]
        self.save(records)
        self.assertEqual(self.save(records[::-1])["counts"], {"unchanged": len(records)})
        self.restore()
        query = "?type=reconciliation&account=account:bank"
        rows = self.get(query)["items"] + self.get(query + "&offset=100")["items"]
        expected = [later_end, *reversed(same_day), unknown, earlier]
        self.assertEqual([r["id"] for r in rows], [r["id"] for r in expected])
        self.assertEqual([r["source_order"] for r in rows[1:103]], list(range(1, 103)))
        self.assertEqual(self.get(query + "&end=" + DAY)["items"][0]["id"], "reconciliation:1")
        self.assertEqual(self.get("?ref=reconciliation:100")["versions"][0]["record"], same_day[2])

    def test_reconciliation_positions_must_be_positive_whole_numbers(self):
        self.save([account("bank", "bank")])
        record = dict(id="reconciliation:r", account="account:bank", date=DAY,
                      reconciled_on=DAY, closing=5000)
        for position in (None, 0, -1, True, 1.5, "1"):
            with self.subTest(position=position):
                self.assertFalse(self.post([dict(record, source_order=position)])["ready"])

    def test_summary_cannot_claim_statement_detail_or_use_an_expense_account(self):
        record = dict(id="reconciliation:r", date=DAY, reconciled_on=DAY, closing=500, account="account:bank")
        accounts = [account("bank", "bank"), account("cost", "expense")]
        self.assertTrue(self.post(accounts + [record])["ready"])
        for patch in (dict(account="account:cost"), dict(account="account:missing"), dict(status="effective"),
                      dict(attachments_listed=1), dict(reconciled_on="2024-02-30"), dict(changes=True),
                      dict(closing="500"), dict(auto_adjustment=1.5), dict(cleared=[]), dict(outstanding=[]),
                      dict(postings=[])):
            with self.subTest(patch=patch):
                self.assertFalse(self.post(accounts + [dict(record, **patch)])["ready"])
        self.assertFalse(self.post(accounts + [record, record])["ready"])

    def test_linked_activity_uses_list_order_after_restore(self):
        events = [dict(id="activity:" + key, action="Edited", links=["entry:move"], date=DAY,
                       time=DAY + clock, source_order=pos, changes={"note": "Example"})
                  for key, clock, pos in [("a", "T08:00:00Z", 3), ("z", "T09:00:00Z", 1), ("m", "T09:00:00Z", 2)]]
        events.append(dict(id="activity:b", date=DAY, action="Added", links=["entry:move"]))
        records = [account("x", "bank"), account("y", "bank"), entry("move", "x", "y", 1200, kind="Transfer")]
        self.save(records + events)
        self.assertEqual(self.save(records + events)["counts"], {"unchanged": 7})
        self.restore()
        item = self.get("?ref=entry:move")
        order = [r["id"] for r in self.get("?type=activity")["items"]]
        self.assertEqual(order, ["activity:z", "activity:m", "activity:a", "activity:b"])
        self.assertEqual(item["related"], ["account:x", "account:y"] + order)
        self.assertEqual(item["linked_activity"]["activity:z"],
                         dict(id="activity:z", date=DAY, time=DAY + "T09:00:00Z", source_order=1, action="Edited"))
        self.assertNotIn("time", item["linked_activity"]["activity:b"])

    def test_activity_uses_time_and_source_positions_before_pagination_and_after_restore(self):
        def activity(key, **fields):
            return dict(id="activity:" + key, date=DAY, action="Edited", **fields)

        events = [activity(str(i), time=DAY + "T10:00:00-07:00", source_order=i) for i in range(102, 0, -1)]
        events.extend([activity("a", time=DAY + "T17:01:00Z"), activity("z", time=DAY + "T16:59:00Z"),
                       activity("tie", time=DAY + "T17:00:00Z"), activity("local", time=DAY + "T20:00:00"),
                       activity("unknown")])
        self.save(events)
        self.assertEqual(self.save(events)["counts"], {"unchanged": 107})
        self.restore()
        items = self.get("?type=activity")["items"] + self.get("?type=activity&offset=100")["items"]
        expected = ["a", *map(str, range(1, 103)), "tie", "z", "local", "unknown"]
        self.assertEqual([r["id"] for r in items], ["activity:" + k for k in expected])
        self.assertEqual(items[1]["time"], DAY + "T10:00:00-07:00")
        self.assertEqual(items[1]["source_order"], 1)
        self.assertNotIn("time", items[-1])
        for invalid in (0, -1, True, 1.5, "2"):
            self.assertFalse(self.post([activity("bad", source_order=invalid)])["ready"])

    def test_bank_statement_states_cross_month_and_activity(self):
        rows = [account("card", "card"), account("bank", "bank"), account("moving", "asset"), account("cost", "expense"),
                entry("kit", "cost", "card", 8000), entry("credit", "card", "cost", 1500, kind="refund"),
                entry("repay", "moving", "bank", 5000, kind="transfer", links=["entry:receive"]),
                entry("receive", "card", "moving", 5000, "2024-02-01", kind="card payment", links=["entry:repay"]),
                dict(id="bank:one", account="account:card", cents=-8000, date=DAY, entry="entry:kit", status="matched"),
                dict(id="bank:two", account="account:card", cents=-8000, date=DAY, status="pending"),
                dict(id="bank:three", account="account:card", cents=-8000, date=DAY, status="excluded"),
                dict(id="bank:four", account="account:card", cents=1500, date=DAY, entry="entry:credit", status="posted"),
                dict(id="activity:1", date=DAY, action="match", links=["bank:one"])]
        close = dict(id="statement:1", account="account:card", start="2024-01-01", date=DAY, opening=0,
                     closing=-6500, cleared=["bank:one", "bank:four"], outstanding=["bank:two"], status="effective")
        rows += [close, dict(close, id="statement:2", status="superseded")]
        self.save(rows)
        self.assertFalse(self.post([dict(close, id="statement:3")])["ready"])
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        self.assertEqual(self.get("?ref=statement:1")["versions"][0]["record"], close)
        self.assertIn("Unknown actor.", self.get("?ref=activity:1")["warnings"])
        result = self.get("?type=bank&account=account:card&status=excluded&end=" + DAY)
        self.assertEqual(result["counts"], dict(excluded=1, pending=1, matched=1, posted=1))
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["report"]["totals"]["liabilities"], 6500)
        totals = self.get()["report"]["totals"]
        self.assertEqual((totals["expense"], totals["liabilities"]), (6500, 1500))

    def test_card_withdrawal_checks_the_original_debit_for_each_receipt_view(self):
        charge = entry("draw", "personal", "card", 2600, kind="Expense")
        slip = document("shop", b"Frame", entry=charge["id"], status="reviewed", cents=2600)
        observed = dict(entry=charge["id"], date=DAY, cents=2600)
        link = dict(uploaded=DAY, file_type="PDF", size="10 KB", link_label="Purchase", transaction=observed)
        register = dict(id="attachment_list:shop", date=DAY, rows=[link])
        row = dict(date=DAY, cents=2600, link_label="Expense", transaction=observed)
        reviewed = dict(id="reviewed_receipts:shop", date=DAY, visits=[dict(first=1, last=1, total=1, rows=[row])])
        package = [account("card", "card"), account("personal", "equity"), charge, slip, register, reviewed]
        result = self.save(package)
        self.assertNotIn(slip["id"], result["warnings"])
        self.restore()
        for item in (register, reviewed):
            warnings = self.get("?ref=" + item["id"])["warnings"]
            self.assertEqual(len(warnings), 1)
            self.assertIn("unverified", warnings[0])
        self.assertEqual(self.get()["report"]["totals"]["expense"], 0)
        for changed in (entry("draw", "personal", "card", 2601), entry("draw", "card", "personal", 2600),
                        dict(charge, kind="Credit Card Credit"), dict(charge, kind="Journal Entry")):
            result = self.post([changed])
            if changed["kind"] == "Journal Entry":
                self.assertFalse(result["ready"])
            else:
                self.assertIn(slip["id"], result["warnings"])
                for item in (register, reviewed):
                    self.assertTrue(any("transaction amount" in w for w in result["warnings"][item["id"]]))
        self.assertIn(slip["id"], self.post([account("card", "bank")])["warnings"])

    def test_refund_receipts_compare_against_one_card_credit_after_restore(self):
        credit = entry("return", "card", "tools", 1800, kind="Credit Card Credit")
        bank = dict(id="bank:refund", date=DAY, account="account:card", cents=1800,
                    status="matched", entry=credit["id"])
        slip = document("slip", b"Slip", status="reviewed", date="2024-01-30", cents=1800,
                        entry=credit["id"], matched_bank=bank["id"])
        other = document("store", b"Store", status="reviewed", cents=1800, entry=credit["id"])
        package = [account("card", "card"), account("tools", "expense"), credit, bank, slip, other]
        self.assertFalse(self.save(package)["warnings"])
        self.restore()
        self.assertTrue(self.post(package, "compare")["agrees"])
        self.assertEqual(self.save(package)["counts"], {"unchanged": len(package)})
        self.assertEqual(self.get()["report"]["totals"]["expense"], -1800)
        self.assertEqual(self.get("?ref=bank:refund")["versions"][0]["record"]["cents"], 1800)
        saved = self.get("?ref=receipt:slip")["versions"][0]["record"]
        self.assertEqual((saved["cents"], saved["date"], saved["entry"]), (1800, "2024-01-30", credit["id"]))
        self.assertIn(slip["id"], self.post([dict(slip, cents=1801)])["warnings"])
        self.assertFalse(self.post([dict(bank, cents=-1800)])["ready"])
        self.assertFalse(self.post([dict(slip, cents=-1800)])["ready"])

    def test_refund_receipt_requires_the_original_card_and_expense_directions(self):
        slip = document("slip", b"Slip", status="reviewed", cents=1800, entry="entry:refund")
        rows = [account("card", "card"), account("fees", "other_expense"), account("tools", "expense"),
                account("cash", "bank"), account("other", "card"), slip]
        credit = entry("refund", "card", "tools", 1800, kind="Credit Card Credit")

        def split(*lines):
            return dict(credit, postings=[dict(account="account:" + key, cents=value) for key, value in lines])

        correct = split(("fees", -200), ("card", 1800), ("tools", -1600))
        self.assertFalse(self.save(rows + [correct])["warnings"])
        for wrong in (dict(credit, kind="Expense"),
                      split(("card", -1800), ("tools", 1800)),
                      split(("cash", 1800), ("tools", -1800)),
                      split(("card", 1800), ("tools", -1900), ("fees", 100)),
                      split(("card", 800), ("tools", -1800), ("other", 1000))):
            check = self.post([wrong])
            self.assertTrue(check["ready"])
            self.assertIn("Review receipt and purchase amounts.", check["warnings"][slip["id"]])

    def test_reviewed_receipt_and_bank_match_must_share_a_purchase(self):
        rows = [account("bank", "bank"), account("tools", "expense"),
                entry("x", "tools", "bank", 900), entry("y", "tools", "bank", 900)]
        bank = dict(id="bank:debit", account="account:bank", date="2024-02-01", cents=-900,
                    status="matched", entry="entry:x")
        receipt = document("ticket", b"Sample", date="2024-01-30", status="reviewed", cents=900,
                           entry="entry:x", matched_bank=bank["id"])
        package = rows + [bank, receipt]
        self.save(package)
        self.assertEqual(self.save(package)["counts"], {"unchanged": len(package)})
        self.restore()
        self.assertTrue(self.post(package, "compare")["agrees"])
        self.assertIn(bank["id"], self.get("?ref=receipt:ticket")["related"])
        self.assertIn(receipt["id"], self.get("?ref=bank:debit")["related"])
        self.assertTrue(self.post([dict(bank, status="posted")])["ready"])

        for item in (dict(bank, entry="entry:y"), dict(receipt, entry="entry:y")):
            plan = self.post([item])
            self.assertFalse(plan["ready"])
            self.assertTrue(any("same purchase" in r.get("problem", "") for r in plan["items"]))
        self.assertFalse(self.post(rows + [dict(bank, entry="entry:y"), receipt], "compare")["agrees"])
        for state in ("pending", "excluded"):
            unlinked = {k: v for k, v in bank.items() if k != "entry"}
            self.assertFalse(self.post([dict(unlinked, status=state)])["ready"])
        for ref in ("entry:x", "bank:missing", None):
            self.assertFalse(self.post([dict(receipt, matched_bank=ref)])["ready"])
        self.assertFalse(self.post([document("open", b"Other", matched_bank=bank["id"])])["ready"])
        self.assertTrue(self.post([dict(bank, entry="entry:y"),
                                   {k: v for k, v in receipt.items() if k != "matched_bank"}])["ready"])

    def test_reviewed_receipt_without_a_known_filename_keeps_the_link_and_both_warnings(self):
        rows = [account("cash", "bank"), account("cost", "expense"),
                entry("kit", "cost", "cash", 1900), entry("parts", "cost", "cash", 1900)]
        receipt = dict(id="receipt:shop", status="reviewed", date=DAY, entry="entry:kit", cents=1900)
        package = rows + [receipt]
        self.save(package)
        self.assertEqual(self.save(package)["counts"], {"unchanged": 5})
        self.restore()
        result = self.get("?ref=receipt:shop")
        original, = result["versions"]
        self.assertEqual(original["record"], receipt)
        self.assertEqual(result["related"], ["entry:kit"])
        self.assertCountEqual(result["warnings"], ["Original filename unknown.", "Original file unavailable."])
        self.assertFalse(self.post(package, "compare")["agrees"])
        other = self.post(rows + [dict(receipt, entry="entry:parts")], "compare")
        self.assertEqual(other["counts"], {"changed": 1, "unchanged": 4})
        self.assertFalse(other["differences"])
        self.assertFalse(self.post([dict(receipt, entry="entry:missing")])["ready"])

        complete = dict(receipt, **document("shop", b"Shop", status="reviewed", filename="shop.pdf"))
        self.save([complete], changed=True)
        self.restore()
        latest, earlier = self.get("?ref=receipt:shop")["versions"]
        self.assertEqual(earlier, original)
        self.assertEqual(latest["record"]["filename"], "shop.pdf")
        self.assertTrue(self.post(rows + [complete], "compare")["agrees"])
        self.assertFalse(self.post([receipt])["ready"])
        self.assertEqual(self.get()["report"]["totals"]["expense"], 3800)

    def test_receipt_filename_exception_requires_reviewed_link_and_no_file(self):
        self.save([account("cash", "bank"), account("cost", "expense"), entry("kit", "cost", "cash", 1900)])
        receipt = dict(id="receipt:shop", status="reviewed", date=DAY, entry="entry:kit")
        for invalid in (dict(receipt, filename=" "), dict(receipt, filename=None),
                        dict(receipt, filename="x" * 256), dict(receipt, file=document("one", b"One")["file"]),
                        dict(id="receipt:pending", status="pending", date=DAY),
                        dict(id="attachment:shop", date=DAY, links=["entry:kit"]),
                        dict(id="receipt:reviewed", status="reviewed", date=DAY)):
            with self.subTest(ref=invalid["id"]):
                self.assertFalse(self.post([invalid])["ready"])

    def test_reviewed_visits_keep_blank_pages_repeats_and_only_observed_links(self):
        source = [account("bank", "bank"), account("cost", "expense"), entry("a", "cost", "bank", 1800)]
        row = dict(date="2024-01-30", cents=1800, link_label="Expense")
        linked = dict(row, description="Lunch", amount_text="$18.00", transaction=dict(
            entry="entry:a", date=DAY, cents=1800))
        first = dict(first=1, last=2, total=4, rows=[row, row])
        blank = dict(first=3, last=2, total=2, rows=[])
        again = dict(first=2, last=3, total=4, rows=[linked, row])
        record = dict(id="reviewed_receipts:sample", date=DAY, visits=[first, blank, again])
        self.save(source + [record])
        self.restore()
        listing = self.get("?type=reviewed_receipts&q=Lunch")
        self.assertEqual(listing["counts"], {"observed": 1})
        self.assertEqual(listing["report"]["totals"]["expense"], 1800)
        self.assertEqual(self.get("?type=receipt")["total"], 0)
        detail = self.get("?ref=reviewed_receipts:sample")
        self.assertEqual(detail["versions"][0]["record"], record)
        self.assertEqual(detail["related"], ["entry:a"])
        self.assertIn(record["id"], self.get("?ref=entry:a")["related"])
        warnings = " ".join(detail["warnings"])
        for text in ("unverified", "totals differ", "inconsistent page ranges · 1",
                     "Repeated positions · 1", "largest displayed total · 1"):
            self.assertIn(text, warnings)
        self.assertFalse(self.post(source + [record], "compare")["agrees"])
        for visits in ([first, again], [again, blank, first], [first, blank, dict(again, rows=[row, row])],
                       [dict(first, rows=[row]), blank, again], [first, dict(blank, total=4), again]):
            result = self.post(source + [dict(record, visits=visits)], "compare")
            self.assertEqual(result["counts"], {"unchanged": 3, "changed": 1})
            self.assertFalse(result["differences"])
            self.assertEqual(next(i for i in result["items"] if i["state"] == "changed")["fields"], ["visits"])
        revised = dict(record, visits=[first])
        self.save([revised], changed=True)
        self.restore()
        detail = self.get("?ref=reviewed_receipts:sample")
        self.assertEqual([v["record"] for v in detail["versions"]], [revised, record])
        self.assertEqual(detail["related"], [])

    def test_reviewed_page_totals_cannot_prove_coverage_or_hide_different_amounts(self):
        self.save([account("bank", "bank"), account("cost", "expense"), entry("a", "cost", "bank", 1900)])
        row = dict(date=DAY, cents=1800, link_label="Expense", transaction=dict(entry="entry:a", date=DAY, cents=1900))
        visit = dict(first=1, last=1, total=1, rows=[row])
        record = dict(id="reviewed_receipts:sample", date=DAY, visits=[visit])
        warnings = self.save([record])["warnings"][record["id"]]
        self.assertEqual(len(warnings), 2)
        self.assertIn("unverified", warnings[0])
        self.assertIn("Receipt and transaction amounts differ", warnings[1])
        outside = dict(visit, first=20, last=20, total=1)
        result = self.post([dict(record, visits=[outside])])
        self.assertTrue(any("largest displayed total · 1" in w for w in result["warnings"][record["id"]]))

    def test_reviewed_positions_distinguish_reordering_from_an_identical_reread(self):
        a = dict(date=DAY, cents=1800)
        b = dict(date=DAY, cents=2600)
        first = dict(first=1, last=3, total=3, rows=[a, b, a])
        again = dict(first=2, last=3, total=3, rows=[b, a])
        stable = dict(id="reviewed_receipts:example", date=DAY, visits=[first, again])
        result = self.save([stable])
        self.assertTrue(any("Repeated positions" in w for w in result["warnings"][stable["id"]]))
        self.assertFalse(any("Positions with different" in w for w in result["warnings"][stable["id"]]))
        blank = dict(again, rows=[])
        moved = dict(stable, visits=[first, blank, again, dict(again, rows=[a, b])])
        result = self.save([moved], changed=True)
        self.assertIn("Positions with different dates, amounts, descriptions, actions, previews, purchases or purchase documents · 2",
                      result["warnings"][stable["id"]])
        self.restore()
        latest, prior = self.get("?ref=reviewed_receipts:example")["versions"]
        self.assertEqual(latest["position_changes"], [dict(position=n, visits=[1, 3, 4]) for n in (2, 3)])
        self.assertEqual(prior["position_changes"], [])
        self.assertEqual(latest["record"], moved)
        self.assertEqual(prior["record"], stable)
        self.assertFalse(self.post([moved], "compare")["agrees"])
        self.assertEqual(self.get("?type=receipt")["total"], 0)

    def reviewed_purchase(self):
        self.save([account("cash", "bank"), account("tools", "expense"),
                   entry("elm", "tools", "cash", 2500, kind="Expense")])
        tx = dict(entry="entry:elm", date=DAY, cents=2500, document_refs=["oak", "birch", "oak"])
        row = dict(date=DAY, cents=2500, link_label="Expense", preview_ref="birch", transaction=tx)
        visit = dict(first=1, last=1, total=1, rows=[row])
        return dict(id="reviewed_receipts:lunch", date=DAY, visits=[visit])

    def test_reviewed_documents_survive_restore_without_creating_receipts(self):
        record = self.reviewed_purchase()
        before = self.get()["report"]
        saved = self.save([record])
        self.assertEqual(len(saved["warnings"][record["id"]]), 1)
        self.restore()
        self.assertEqual(self.save([record])["counts"], {"unchanged": 1})
        detail = self.get("?ref=" + record["id"])
        self.assertEqual(detail["versions"][0]["record"], record)
        self.assertEqual(detail["related"], ["entry:elm"])
        self.assertEqual(self.get()["report"], before)
        self.assertEqual(self.get("?type=receipt")["total"], 0)
        for refs in (["oak", "oak", "birch"], ["oak", "birch"], ["oak", "birch", "pine"]):
            other = deepcopy(record)
            other["visits"][0]["rows"][0]["transaction"]["document_refs"] = refs
            check = self.post([account("cash", "bank"), account("tools", "expense"),
                               entry("elm", "tools", "cash", 2500, kind="Expense"), other], "compare")
            self.assertEqual(check["counts"], {"unchanged": 3, "changed": 1})
            self.assertEqual(check["differences"], [])

    def test_reviewed_documents_warn_only_for_checked_disagreements(self):
        record = self.reviewed_purchase()
        row = record["visits"][0]["rows"][0]
        tx = row["transaction"]
        for refs in ([], ["oak", "oak"]):
            tx["document_refs"] = refs
            warnings = self.post([record])["warnings"][record["id"]]
            self.assertIn("Visit 1, row 1. The preview reference differs from the observed documents.", warnings)
        del tx["document_refs"]
        self.assertEqual(len(self.post([record])["warnings"][record["id"]]), 1)
        del row["preview_ref"]
        tx["document_refs"] = []
        self.assertEqual(len(self.post([record])["warnings"][record["id"]]), 1)

    def test_reviewed_documents_compare_known_lists_at_the_same_position(self):
        record = self.reviewed_purchase()
        visit, = record["visits"]
        unchecked = deepcopy(visit)
        del unchecked["rows"][0]["transaction"]["document_refs"]
        record["visits"] += [unchecked, deepcopy(visit)]
        self.save([record])
        changed = deepcopy(record)
        changed["visits"][-1]["rows"][0]["transaction"]["document_refs"] = ["birch", "oak", "oak"]
        self.save([changed], changed=True)
        self.restore()
        current, prior = self.get("?ref=" + record["id"])["versions"]
        self.assertEqual(current["position_changes"], [dict(position=1, visits=[1, 2, 3])])
        self.assertEqual(prior["position_changes"], [])

    def test_reviewed_documents_require_a_checked_transaction_and_bare_references(self):
        record = self.reviewed_purchase()
        row = record["visits"][0]["rows"][0]
        for bad in (None, "oak", {}, ["https://example.com/oak"], ["../file"], [False], [[]]):
            row["transaction"]["document_refs"] = bad
            self.assertFalse(self.post([record])["ready"])
        del row["transaction"]
        row["document_refs"] = ["oak"]
        self.assertFalse(self.post([record])["ready"])

    def test_reviewed_previews_reveal_same_amount_swaps_after_restore(self):
        row = dict(date=DAY, cents=2500, description="Lunch", action_label="Undo match", link_label="Expense")
        a, b = dict(row, preview_ref="slip-A"), dict(row, preview_ref="slip-B")
        first = dict(first=1, last=3, total=3, rows=[a, b, row])
        again = dict(first=1, last=3, total=3, rows=[b, a, a])
        key = "reviewed_receipts:trips"
        record = dict(id=key, date=DAY, visits=[first, again])
        warnings = self.save([record])["warnings"][key]
        self.assertTrue(any("preview" in warning and warning.endswith("· 2") for warning in warnings))
        self.restore()
        detail = self.get("?ref=" + key)
        latest, = detail["versions"]
        self.assertEqual(latest["record"], record)
        self.assertEqual(latest["position_changes"], [dict(position=n, visits=[1, 2]) for n in (1, 2)])
        self.assertEqual(self.save([record])["counts"], {"unchanged": 1})
        self.assertEqual(detail["related"], [])
        self.assertEqual(self.get()["total"], 1)
        self.assertEqual(self.get()["report"]["totals"]["expense"], 0)

    def test_reviewed_previews_keep_repeats_and_unknowns_distinct(self):
        row = dict(date=DAY, cents=2500)
        seen = dict(row, preview_ref="leaf_2")
        visit = dict(first=1, last=2, total=2, rows=[seen, row])
        again = dict(visit, rows=[seen, seen])
        key = "reviewed_receipts:repeats"
        record = dict(id=key, date=DAY, visits=[visit, again])
        self.save([record])
        version, = self.get("?ref=" + key)["versions"]
        self.assertEqual(version["position_changes"], [])
        self.assertEqual(version["record"], record)
        for replacement in (row, dict(row, preview_ref="leaf_3")):
            changed = dict(record, visits=[visit, dict(again, rows=[replacement, seen])])
            diff = self.post([changed], "compare")
            self.assertEqual(diff["counts"], {"changed": 1})
            self.assertEqual(diff["items"][0]["fields"], ["visits"])
            self.assertEqual(diff["differences"], [])

    def test_reviewed_preview_across_pages_with_no_repeated_positions(self):
        record = self.reviewed_purchase()
        key = record["id"]
        checked = record["visits"][0]["rows"][0]
        plain = dict(date=DAY, cents=2500)
        first = dict(first=1, last=2, total=4, rows=[plain, checked])
        second = dict(first=3, last=4, total=4, rows=[dict(plain, preview_ref="birch"), plain])
        record["visits"] = [first, second]
        before = self.get()["report"]
        warning = "Previews at multiple positions · 1"
        self.assertIn(warning, self.post([record])["warnings"][key])
        self.assertIn(warning, self.save([record])["warnings"][key])
        self.restore()
        detail = self.get("?ref=" + key)
        version, = detail["versions"]
        self.assertEqual(version["position_changes"], [])
        self.assertEqual(version["preview_repeats"], [dict(preview_ref="birch", appearances=[
            dict(visit=1, position=2), dict(visit=2, position=3)])])
        self.assertEqual(version["record"], record)
        self.assertEqual(detail["related"], ["entry:elm"])
        self.assertEqual(self.save([record])["counts"], {"unchanged": 1})
        self.assertEqual(self.get()["report"], before)

    def test_reviewed_preview_groups_stay_with_their_own_revision(self):
        key = "reviewed_receipts:pages"
        row = dict(date=DAY, cents=2500)
        a, b = dict(row, preview_ref="leaf"), dict(row, preview_ref="Leaf")
        first = dict(first=1, last=4, total=4, rows=[a, row, b, row])
        again = dict(first, rows=[a, a, b, b])
        record = dict(id=key, date=DAY, visits=[first, first])
        self.assertFalse(any("multiple positions" in w for w in self.save([record])["warnings"][key]))
        change = dict(record, visits=[first, again])
        self.assertIn("Previews at multiple positions · 2", self.save([change], changed=True)["warnings"][key])
        latest, prior = self.get("?ref=" + key)["versions"]
        self.assertEqual(prior["preview_repeats"], [])
        self.assertEqual(latest["preview_repeats"], [
            dict(preview_ref=ref, appearances=[dict(visit=1, position=n), dict(visit=2, position=n),
                                               dict(visit=2, position=n + 1)])
            for ref, n in (("leaf", 1), ("Leaf", 3))])
        self.assertEqual(latest["position_changes"], [])

    def test_reviewed_previews_reject_paths_urls_and_invalid_references(self):
        for value in (None, [], {}, True, 1, "", " ", "file.pdf", "dir/file", "https://example.com/doc",
                      "x?query=1", "x" * 181):
            with self.subTest(value=value):
                row = dict(date=DAY, cents=2500, preview_ref=value)
                page = dict(first=1, last=1, total=1, rows=[row])
                record = dict(id="reviewed_receipts:preview", date=DAY, visits=[page])
                self.assertFalse(self.post([record])["ready"])

    def test_reviewed_actions_survive_restore_and_compare_only_observed_labels(self):
        row = dict(date=DAY, cents=1800, link_label="Expense")
        match = dict(row, action_label="Undo match")
        added = dict(row, action_label="Undo add")
        visit = dict(first=1, last=2, total=2, rows=[row, match])
        again = dict(visit, rows=[match, row])
        key = "reviewed_receipts:actions"
        record = dict(id=key, date=DAY, visits=[visit, again])
        self.save([record])
        latest = dict(record, visits=[visit, again, dict(visit, rows=[match, added])])
        self.save([latest], changed=True)
        self.restore()
        info = self.get("?ref=" + key)
        current, previous = info["versions"]
        self.assertEqual(previous["record"], record)
        self.assertEqual(previous["position_changes"], [])
        self.assertEqual(current["record"], latest)
        self.assertEqual(current["position_changes"], [dict(position=2, visits=[1, 2, 3])])
        self.assertEqual(info["related"], [])
        self.assertEqual(self.get()["total"], 1)
        self.assertEqual(self.get()["report"]["totals"]["expense"], 0)
        for replacement in (match, row):
            copy = deepcopy(latest)
            copy["visits"][-1]["rows"][1] = replacement
            result = self.post([copy], "compare")
            self.assertEqual(result["counts"], {"changed": 1})
            self.assertEqual(result["differences"], [])
        for bad in (None, False, "", "   ", "x" * 501, "one\x00two", {"kind": "match"}):
            page = dict(visit, rows=[dict(row, action_label=bad), row])
            self.assertFalse(self.post([dict(record, visits=[page])])["ready"])

    def test_reviewed_positions_compare_only_recorded_descriptions(self):
        key = "reviewed_receipts:office"
        row = dict(date=DAY, cents=2100, link_label="Expense", action_label="Undo add")
        paper = dict(row, description="Paper")
        ink = dict(row, description="Ink")
        first = dict(first=1, last=3, total=3, rows=[row, paper, paper])
        again = dict(first=2, last=3, total=3, rows=[row, paper])
        last = dict(first=1, last=3, total=3, rows=[ink, ink, paper])
        capture = dict(id=key, date=DAY, visits=[first, again, last])
        result = self.save([capture])
        self.assertIn("Positions with different dates, amounts, descriptions, actions, previews, purchases or purchase documents · 1",
                      result["warnings"][key])
        self.restore()
        detail = self.get("?ref=" + key)
        version, = detail["versions"]
        self.assertEqual(version["position_changes"], [dict(position=2, visits=[1, 2, 3])])
        self.assertEqual(version["record"], capture)
        self.assertEqual(detail["related"], [])
        self.assertEqual(self.get()["report"]["totals"]["expense"], 0)
        for replacement in (paper, row):
            copy = deepcopy(capture)
            copy["visits"][-1]["rows"][1] = replacement
            self.assertFalse(any("Positions with different" in w for w in self.post([copy])["warnings"][key]))
            comparison = self.post([copy], "compare")
            self.assertEqual(comparison["counts"], {"changed": 1})
            self.assertEqual(comparison["differences"], [])

    def test_reviewed_positions_only_compare_explicit_purchase_references(self):
        source = [account("bank", "bank"), account("cost", "expense"),
                  entry("a", "cost", "bank", 1800), entry("b", "cost", "bank", 1800)]
        row = dict(date=DAY, cents=1800, link_label="Expense")
        a = dict(row, transaction=dict(entry="entry:a", date=DAY, cents=1800))
        b = dict(row, transaction=dict(entry="entry:b", date=DAY, cents=1800))
        page = dict(first=1, last=3, total=3, rows=[row, row, row])
        visits = [page, dict(page, rows=[a, a, row]), dict(page, rows=[a, b, dict(row, date="2024-01-29")])]
        capture = dict(id="reviewed_receipts:linked", date=DAY, visits=visits)
        self.save(source + [capture])
        self.restore()
        info = self.get("?ref=reviewed_receipts:linked")
        self.assertEqual(info["versions"][0]["position_changes"],
                         [dict(position=2, visits=[1, 2, 3]), dict(position=3, visits=[1, 2, 3])])
        self.assertEqual(info["related"], ["entry:a", "entry:b"])
        self.assertEqual(self.get()["report"]["totals"]["expense"], 3600)
        too_large = dict(page, first=2**53 - 1)
        self.assertFalse(self.post([dict(capture, visits=[too_large])])["ready"])

    def test_reviewed_visits_reject_malformed_rows_and_invented_document_links(self):
        row = dict(date=DAY, cents=1800, link_label="Expense")
        visit = dict(first=1, last=1, total=1, rows=[row])
        record = dict(id="reviewed_receipts:sample", date=DAY, visits=[visit])
        for bad in (None, {}, dict(visit, first=0), dict(visit, last=-1), dict(visit, total=True),
                    dict(visit, rows=None), dict(visit, total=2**53), dict(visit, file="fake")):
            self.assertFalse(self.post([dict(record, visits=[bad])])["ready"])
        for bad in (None, dict(row, date=""), dict(row, cents=True), dict(row, description=""),
                    dict(row, entry="entry:a"), dict(row, file="fake"), dict(row, transaction={}),
                    dict(row, transaction=dict(entry="entry:missing", date=DAY, cents=1800))):
            self.assertFalse(self.post([dict(record, visits=[dict(visit, rows=[bad])])])["ready"])
        for fields in (dict(visits=[]), dict(links=[]), dict(postings=[])):
            self.assertFalse(self.post([dict(record, **fields)])["ready"])
        self.assertFalse(self.post([record, dict(id="attachment:x", date=DAY, filename="a.pdf",
                                                 links=[record["id"]])])["ready"])
        self.assertEqual(self.get()["total"], 0)

    def test_attachment_list_preserves_repeated_rows_without_inventing_documents(self):
        image = dict(uploaded=DAY, file_type="Image", size="18 KB")
        labelled = dict(image, name="Lunch", link_label="Purchase")
        register = dict(id="attachment_list:sample", date=DAY, rows=[image, image, labelled])
        original = [account("bank", "bank"), account("cost", "expense"), entry("kit", "cost", "bank", 1900)]
        self.save(original + [register])
        self.assertEqual(self.save([register])["counts"], {"unchanged": 1})
        self.restore()
        info = self.get("?ref=attachment_list:sample")
        self.assertEqual(info["related"], [])
        self.assertIn("unverified", info["warnings"][0])
        first, = info["versions"]
        self.assertEqual(first["record"], register)
        results = self.get("?type=attachment_list&q=Lunch")
        self.assertEqual(results["counts"], {"observed": 1})
        self.assertEqual(results["report"]["totals"]["expense"], 1900)
        self.assertEqual(self.get("?type=attachment")["total"], 0)
        self.assertEqual(self.get("?type=receipt")["total"], 0)
        same = self.post(original + [register], "compare")
        self.assertEqual(same["counts"], {"unchanged": 4})
        self.assertFalse(same["agrees"])
        for rows in ([image, labelled], [labelled, image, image],
                     [image, image, dict(labelled, link_label="Refund")]):
            result = self.post(original + [dict(register, rows=rows)], "compare")
            self.assertFalse(result["agrees"])
            self.assertEqual(result["counts"], {"unchanged": 3, "changed": 1})
            self.assertEqual(next(i for i in result["items"] if i["state"] == "changed")["fields"], ["rows"])
            self.assertFalse(result["differences"])
        revised = dict(register, rows=[image, labelled])
        self.save([revised], changed=True)
        self.restore()
        latest, prior = self.get("?ref=attachment_list:sample")["versions"]
        self.assertEqual(prior, first)
        self.assertEqual(latest["record"], revised)

    def test_independent_attachment_count_survives_identical_omissions_and_correction(self):
        image = dict(uploaded=DAY, file_type="Image", size="7 KB")
        rows = [dict(image, name=str(i)) for i in range(49)] + [image]
        register = dict(id="attachment_list:sample", date=DAY, row_count=51, rows=rows)
        key = register["id"]
        note = "Independent count: 51. Listed rows: 50. Check for missing or repeated rows."
        preview = self.save([register])
        self.assertIn(note, preview["warnings"][key])
        self.restore()
        self.assertIn(note, self.get("?ref=" + key)["warnings"])
        copied = self.post([register], "compare")
        self.assertEqual(copied["counts"], {"unchanged": 1})
        self.assertIn(note, copied["warnings"][key])
        self.assertFalse(copied["agrees"])
        self.assertFalse(copied["differences"])

        corrected = dict(register, rows=rows + [image])
        self.save([corrected], changed=True)
        self.assertEqual(self.save([corrected])["counts"], {"unchanged": 1})
        self.restore()
        info = self.get("?ref=" + key)
        self.assertEqual([v["record"] for v in info["versions"]], [corrected, register])
        self.assertEqual(len(info["warnings"]), 1)
        self.assertIn("unverified", info["warnings"][0])
        self.assertFalse(self.post([corrected], "compare")["agrees"])
        extra = self.post([dict(corrected, row_count=50)], "compare")
        self.assertEqual(extra["items"][0]["fields"], ["row_count"])
        self.assertIn("Independent count: 50. Listed rows: 51. Check for missing or repeated rows.",
                      extra["warnings"][key])

    def test_attachment_count_distinguishes_unknown_from_zero_and_invalid_values(self):
        row = dict(uploaded=DAY, file_type="Image", size="7 KB")
        register = dict(id="attachment_list:test", date=DAY, rows=[row])
        for fields in ({}, {"row_count": None}, {"row_count": 1}):
            result = self.post([dict(register, **fields)])
            self.assertTrue(result["ready"])
            self.assertEqual(len(result["warnings"][register["id"]]), 1)
        zero = self.post([dict(register, row_count=0)])
        self.assertTrue(zero["ready"])
        self.assertIn("Independent count: 0.", " ".join(zero["warnings"][register["id"]]))
        for bad in (False, -1, 0.5, "1", [], {}, 2**53):
            result = self.post([dict(register, row_count=bad)])
            self.assertFalse(result["ready"])
            self.assertIn("row count", result["items"][0]["problem"])

    def test_attachment_list_tracks_observed_purchases_independently_of_file_identity(self):
        image = dict(uploaded="2024-02-12", file_type="Image", size="18 KB", link_label="Purchase")
        a = dict(image, transaction=dict(entry="entry:a", date=DAY, cents=1800))
        b = dict(image, transaction=dict(entry="entry:b", date=DAY, cents=1800))
        source = [account("bank", "bank"), account("cost", "expense"),
                  entry("a", "cost", "bank", 1800, kind="Expense"), entry("b", "cost", "bank", 1800)]
        register = dict(id="attachment_list:sample", date="2024-02-29", rows=[image, a, a])
        self.save(source + [register])
        self.restore()
        info = self.get("?ref=attachment_list:sample")
        self.assertEqual(info["related"], ["entry:a"])
        self.assertEqual(info["versions"][0]["record"], register)
        self.assertIn("attachment_list:sample", self.get("?ref=entry:a")["related"])
        self.assertNotIn("attachment_list:sample", self.get("?ref=entry:b")["related"])
        self.assertEqual(self.get()["report"]["totals"]["expense"], 3600)
        self.assertEqual(self.get("?type=attachment")["total"], 0)
        same = self.post(source + [register], "compare")
        self.assertFalse(same["agrees"])
        self.assertIn("unverified", same["warnings"][register["id"]][0])
        revised = dict(register, rows=[image, a, b])
        change = self.post(source + [revised], "compare")
        self.assertFalse(change["differences"])
        self.assertEqual(change["counts"], {"changed": 1, "unchanged": 4})
        self.assertEqual(next(i for i in change["items"] if i["state"] == "changed")["fields"], ["rows"])
        self.save([revised], changed=True)
        self.restore()
        latest = self.get("?ref=attachment_list:sample")
        self.assertEqual(latest["related"], ["entry:a", "entry:b"])
        self.assertEqual([v["record"] for v in latest["versions"]], [revised, register])
        self.assertEqual(self.get("?type=receipt")["total"], 0)

    def test_attachment_list_checks_observations_against_current_card_credit(self):
        credit = entry("refund", "card", "cost", 1800, kind="Credit Card Credit")
        self.save([account("card", "card"), account("cost", "expense"), credit])
        observed = dict(entry="entry:refund", date=DAY, cents=1800)
        row = dict(uploaded=DAY, file_type="PDF", size="18 KB", link_label="Credit Card Credit")
        register = dict(id="attachment_list:credits", date=DAY, rows=[row, dict(row, transaction=observed)])
        saved = self.save([register])
        self.assertEqual(len(saved["warnings"][register["id"]]), 1)
        self.save([entry("refund", "card", "cost", 1700, day="2024-02-01", kind=credit["kind"])], changed=True)
        self.restore()
        info = self.get("?ref=attachment_list:credits")
        self.assertTrue(any("row 2" in w and "date" in w for w in info["warnings"]))
        self.assertTrue(any("row 2" in w and "amount" in w for w in info["warnings"]))
        self.assertEqual(info["versions"][0]["record"], register)

    def test_attachment_list_rejects_incomplete_or_unrelated_transactions(self):
        self.save([account("bank", "bank"), account("cost", "expense"), entry("a", "cost", "bank", 1800),
                   entry("other", "cost", "bank", 1800, kind="Transfer")])
        image = dict(uploaded=DAY, file_type="Image", size="18 KB")
        good = dict(entry="entry:a", date=DAY, cents=1800)
        register = dict(id="attachment_list:sample", date=DAY, rows=[dict(image, transaction=good)])
        self.assertFalse(self.post([register])["ready"])
        for bad in (None, "entry:a", {}, dict(good, file="fake"), dict(good, date="invalid"),
                    dict(good, cents=True), dict(good, cents=-1800), dict(good, entry="account:bank"),
                    dict(good, entry="entry:missing"), dict(good, entry="entry:other")):
            row = dict(image, link_label="Purchase", transaction=bad)
            self.assertFalse(self.post([dict(register, rows=[row])])["ready"], bad)
        self.assertEqual(self.get("?type=attachment_list")["total"], 0)

    def attachment_references(self):
        self.save([account("cash", "bank"), account("tools", "expense"),
                   entry("elm", "tools", "cash", 2500, kind="Expense")])
        image = dict(file_type="Image", uploaded=DAY, size="18 KB", thumbnail_ref="leaf")
        tx = dict(entry="entry:elm", date=DAY, cents=2500, document_refs=["oak", "leaf", "oak"])
        linked = dict(image, name="Lunch", link_label="Purchase", transaction=tx)
        return dict(id="attachment_list:sample", date=DAY, row_count=2, rows=[image, linked])

    def test_attachment_references_preserve_order_and_repetitions_after_restore(self):
        register = self.attachment_references()
        before = self.get()["report"]
        saved = self.save([register])
        self.assertEqual(len(saved["warnings"][register["id"]]), 1)
        self.restore()
        self.assertEqual(self.save([register])["counts"], {"unchanged": 1})
        self.assertEqual(self.get()["report"], before)
        detail = self.get("?ref=" + register["id"])
        self.assertEqual(detail["versions"][0]["record"], register)
        self.assertEqual(detail["related"], ["entry:elm"])
        self.assertEqual(self.get("?type=attachment_list&q=oak")["total"], 1)
        for refs in (["leaf", "oak", "oak"], ["oak", "leaf"], ["oak", "leaf", "new"]):
            other = deepcopy(register)
            other["rows"][1]["transaction"]["document_refs"] = refs
            check = self.post([account("cash", "bank"), account("tools", "expense"),
                               entry("elm", "tools", "cash", 2500, kind="Expense"), other], "compare")
            self.assertEqual(check["counts"], {"unchanged": 3, "changed": 1})
            self.assertFalse(check["differences"])
            item = next(r for r in check["items"] if r["id"] == register["id"])
            self.assertEqual(item["fields"], ["rows"])
            self.assertEqual(item["state"], "changed")
        revised = deepcopy(register)
        revised["rows"][0]["thumbnail_ref"] = "other"
        self.save([revised], changed=True)
        self.restore()
        self.assertEqual([v["record"] for v in self.get("?ref=" + register["id"])["versions"]], [revised, register])

    def test_repeated_thumbnail_alone_never_links_or_creates_documents(self):
        row = dict(file_type="Image", uploaded=DAY, size="18 KB", thumbnail_ref="elm")
        reg = dict(id="attachment_list:images", date=DAY, rows=[row, row])
        self.save([reg])
        self.restore()
        view = self.get("?ref=" + reg["id"])
        self.assertEqual(view["related"], [])
        self.assertEqual(view["versions"][0]["record"]["rows"], [row, row])
        self.assertIn("unverified", view["warnings"][0])
        for entity in ("attachment", "receipt", "entry"):
            self.assertEqual(self.get("?type=" + entity)["total"], 0)

    def test_thumbnail_disagreement_distinguishes_unchecked_and_empty_documents(self):
        register = self.attachment_references()
        linked = register["rows"][1]
        del linked["transaction"]["document_refs"]
        self.assertEqual(len(self.save([register])["warnings"][register["id"]]), 1)
        for refs in ([], ["other"], ["Leaf"]):
            linked["transaction"]["document_refs"] = refs
            info = self.save([register], changed=True)
            self.assertIn("Attachment row 2", " ".join(info["warnings"][register["id"]]))
        self.restore()
        self.assertIn("thumbnail reference differs", " ".join(self.get("?ref=" + register["id"])["warnings"]))
        del linked["thumbnail_ref"]
        self.assertEqual(len(self.post([register])["warnings"][register["id"]]), 1)

    def test_thumbnail_display_checks_survive_restore_and_comparison(self):
        image = dict(uploaded=DAY, file_type="Image", size="7 KB")
        register = dict(id="attachment_list:sample", date=DAY, rows=[
            dict(image, thumbnail_shown=False), image, dict(image, thumbnail_shown=True),
            dict(image, thumbnail_shown=False, preview_ref="pine"),
            dict(image, thumbnail_shown=True, thumbnail_ref="elm"),
        ])
        cash = account("cash", "bank")
        self.save([cash])
        before = self.get()["report"]
        self.save([register])
        self.restore()
        self.assertEqual(self.save([register])["counts"], {"unchanged": 1})
        detail = self.get("?ref=" + register["id"])
        self.assertEqual(detail["versions"][0]["record"], register)
        self.assertEqual(detail["related"], [])
        self.assertEqual(self.get()["report"], before)
        for change in ("omit", "fill", "flip", "swap"):
            other = deepcopy(register)
            rows = other["rows"]
            if change == "omit":
                del rows[0]["thumbnail_shown"]
            elif change == "fill":
                rows[1]["thumbnail_shown"] = False
            elif change == "flip":
                rows[2]["thumbnail_shown"] = False
            else:
                rows[0], rows[1] = rows[1], rows[0]
            check = self.post([cash, other], "compare")
            self.assertEqual(check["counts"], {"unchanged": 1, "changed": 1})
            item = next(r for r in check["items"] if r["state"] == "changed")
            self.assertEqual(item["fields"], ["rows"])

    def test_thumbnail_display_rejects_non_booleans_and_contradictory_references(self):
        image = dict(uploaded=DAY, file_type="Image", size="7 KB")
        invalid = [dict(image, thumbnail_shown=v) for v in (None, 0, 1, "false", [], {})]
        invalid.append(dict(image, thumbnail_shown=False, thumbnail_ref="elm"))
        for row in invalid:
            register = dict(id="attachment_list:sample", date=DAY, rows=[image, row])
            check = self.post([register])
            self.assertFalse(check["ready"], row)
            self.assertIn("Attachment row 2.", check["items"][0]["problem"])
        self.assertEqual(self.get("?type=attachment_list")["total"], 0)

    def test_opened_attachment_previews_survive_restore_without_assigning_a_purchase(self):
        row = dict(uploaded=DAY, file_type="PDF", name="Cafe", size="15 KB", preview_ref="cedar")
        register = dict(id="attachment_list:cafe", date=DAY, rows=[row, dict(row, preview_ref="pine"), row])
        cash = account("cash", "bank")
        self.save([cash])
        before = self.get()["report"]
        self.save([register])
        self.restore()
        self.assertEqual(self.save([register])["counts"], {"unchanged": 1})
        self.assertEqual(self.get()["report"], before)
        detail = self.get("?ref=" + register["id"])
        self.assertEqual(detail["related"], [])
        self.assertEqual(detail["versions"][0]["record"], register)
        self.assertIn("unverified", detail["warnings"][0])
        self.assertEqual(self.get("?type=attachment_list&q=cedar")["total"], 1)
        for entity in ("attachment", "receipt", "entry"):
            self.assertEqual(self.get("?type=" + entity)["total"], 0)
        for change in ("replace", "omit", "swap"):
            other = deepcopy(register)
            a, b, _ = other["rows"]
            if change == "replace":
                b["preview_ref"] = "cedar"
            elif change == "omit":
                del b["preview_ref"]
            else:
                a["preview_ref"], b["preview_ref"] = b["preview_ref"], a["preview_ref"]
            check = self.post([cash, other], "compare")
            self.assertEqual(check["counts"], {"unchanged": 1, "changed": 1})
            item = next(item for item in check["items"] if item["id"] == register["id"])
            self.assertEqual(item["fields"], ["rows"])
            self.assertFalse(check["differences"])

    def test_opened_preview_and_thumbnail_are_checked_separately(self):
        register = self.attachment_references()
        linked = register["rows"][1]
        linked["preview_ref"] = "oak"
        original = deepcopy(register)
        self.assertEqual(len(self.save([register])["warnings"][register["id"]]), 1)
        del linked["transaction"]["document_refs"]
        self.assertEqual(len(self.post([register])["warnings"][register["id"]]), 1)
        for docs, missing in [([], {"thumbnail", "preview"}), (["Oak", "leaf"], {"preview"}),
                              (["oak"], {"thumbnail"}), (["oak", "leaf"], set())]:
            linked["transaction"]["document_refs"] = docs
            warnings = self.post([register])["warnings"][register["id"]]
            for field in ("thumbnail", "preview"):
                message = f"Attachment row 2. The {field} reference differs from the observed documents."
                self.assertEqual(message in warnings, field in missing)
        del linked["thumbnail_ref"]
        linked["transaction"]["document_refs"] = ["leaf"]
        self.save([register], changed=True)
        self.restore()
        detail = self.get("?ref=" + register["id"])
        self.assertIn("preview reference differs", " ".join(detail["warnings"]))
        self.assertEqual([v["record"] for v in detail["versions"]], [register, original])
        self.assertEqual(detail["related"], ["entry:elm"])

    def test_attachment_preview_counts_checked_by_transaction_after_restore(self):
        register = self.attachment_references()
        image, linked = register["rows"]
        other = dict(image, preview_ref="oak")
        register.update(row_count=4, rows=[other, dict(linked, preview_ref="leaf"),
                                           dict(linked, preview_ref="oak"), dict(linked, preview_ref="leaf")])
        key = register["id"]
        warning = "Attachment row 2. Preview counts by reference differ from the observed documents for this transaction."
        before = self.get()["report"]
        saved = self.save([register])
        self.assertEqual(saved["warnings"][key].count(warning), 1)
        self.restore()
        self.assertEqual(self.save([register])["counts"], {"unchanged": 1})
        self.assertEqual(self.get()["report"], before)
        detail = self.get("?ref=" + key)
        self.assertEqual(detail["related"], ["entry:elm"])
        self.assertEqual(detail["versions"][0]["record"], register)
        self.assertEqual(detail["warnings"].count(warning), 1)

        # The purchase shows oak, leaf, oak. Different order and repeated references are valid.
        register["rows"][-1]["preview_ref"] = "oak"
        corrected = self.save([register], changed=True)
        self.assertEqual(len(corrected["warnings"][key]), 1)
        self.restore()
        self.assertEqual(len(self.get("?ref=" + key)["warnings"]), 1)
        self.assertEqual(self.get()["report"], before)

    def test_attachment_preview_counts_require_consistent_observations(self):
        register = self.attachment_references()
        _, linked = register["rows"]
        register.update(row_count=3, rows=[dict(deepcopy(linked), preview_ref="oak") for _ in range(3)])
        key = register["id"]
        for change in ("unchecked", "no preview", "document order", "date", "amount", "fewer rows",
                       "unchecked extra row", "different preview"):
            with self.subTest(change=change):
                sample = deepcopy(register)
                rows = sample["rows"]
                last = rows[-1]
                tx = last["transaction"]
                if change == "unchecked":
                    del tx["document_refs"]
                elif change == "no preview":
                    del last["preview_ref"]
                elif change == "document order":
                    tx["document_refs"] = ["leaf", "oak", "oak"]
                elif change == "date":
                    tx["date"] = "2024-02-02"
                elif change == "amount":
                    tx["cents"] += 1
                elif change == "fewer rows":
                    rows.pop()
                elif change == "unchecked extra row":
                    rows.append(dict(linked))
                else:
                    last["preview_ref"] = "pine"
                warnings = self.post([sample])["warnings"][key]
                self.assertNotIn("Preview counts by reference", " ".join(warnings))
                self.assertEqual("preview reference differs" in " ".join(warnings), change == "different preview")

    def test_attachment_reference_fields_reject_urls_and_unrelated_data(self):
        register = self.attachment_references()
        for value in ("", " a", "https://example.org/download?key=abc", "abc?key=abc", "a/b",
                      "a#b", "attachment:elm", "a" * 181, 5, None, {}, []):
            with self.subTest(value=value):
                for field in ("thumbnail_ref", "preview_ref"):
                    wrong = deepcopy(register)
                    wrong["rows"][0][field] = value
                    self.assertFalse(self.post([wrong])["ready"])
                wrong = deepcopy(register)
                wrong["rows"][1]["transaction"]["document_refs"] = [value]
                self.assertFalse(self.post([wrong])["ready"])
        for refs in ("oak", None, {"ref": "oak"}):
            register["rows"][1]["transaction"]["document_refs"] = refs
            self.assertFalse(self.post([register])["ready"])

    def test_attachment_list_rejects_files_record_links_and_invalid_rows(self):
        image = dict(uploaded=DAY, file_type="Image", size="18 KB")
        register = dict(id="attachment_list:list", date=DAY, rows=[image])
        for fields in (dict(uploaded="invalid"), dict(file_type=" "), dict(size=None),
                       dict(name=""), dict(link_label=42), dict(file="fake"), dict(entry="entry:shop")):
            self.assertFalse(self.post([dict(register, rows=[image, dict(image, **fields)])])["ready"])
        for change in (dict(date=""), dict(rows=[]), dict(rows=[None]), dict(links=["vendor:x"]),
                       dict(file=document("one", b"PDF")["file"]), dict(postings=[])):
            self.assertFalse(self.post([dict(id="vendor:x", name="Shop"), dict(register, **change)])["ready"])
        self.assertFalse(self.post([register, register])["ready"])
        self.assertFalse(self.post([register, dict(id="attachment:x", date=DAY, filename="shop.pdf",
                                                   links=[register["id"]])])["ready"])
        self.assertEqual(self.get()["total"], 0)

    def test_documents_names_links_and_independent_comparison(self):
        vendor = dict(id="vendor:a", name="Lake")
        rows = [vendor, account("cash", "bank"), account("cost", "expense"),
                entry("kit", "cost", "cash", 1900, party="vendor:a"),
                entry("parts", "cost", "cash", 1900, party="vendor:a"),
                document("one", b"1", party="vendor:a", status="reviewed", entry="entry:kit", cents=1900),
                document("two", b"2", status="reviewed", entry="entry:parts"), document("pending", b"p")]
        self.save(rows)
        swapped = deepcopy(rows)
        swapped[5]["entry"], swapped[6]["entry"] = swapped[6]["entry"], swapped[5]["entry"]
        swapped.extend([entry("debit", "cost", "cash", 1200), entry("credit", "cash", "cost", 1200)])
        self.assertEqual(self.post(swapped, "compare")["counts"], dict(missing=2, changed=2, unchanged=6))
        self.save(swapped, changed=True)
        self.save(swapped)
        self.restore()
        self.assertTrue(self.post(swapped, "compare")["agrees"])
        self.save([dict(vendor, name="Meadow")], changed=True)
        self.assertEqual(self.get("?q=Lake&type=entry")["total"], 2)
        self.assertEqual(self.get()["report"]["totals"]["expense"], 3800)
        missing = dict(swapped[5])
        del missing["file"]
        self.assertFalse(self.post([missing])["ready"])
        with closing(sqlite3.connect(self.server.db_path)) as db:
            for key, content in [("one", b"1"), ("two", b"2")]:
                version = self.get("?ref=receipt:" + key)["versions"][0]["version"]
                self.assertEqual(history.download(db, version)[0], b"%PDF-" + content)

    def test_time_evidence_distinguishes_zero_missing_and_open(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:zero", customer="customer:c", date=DAY, status="open", cents=0)
        full = dict(work, description="Build", minutes=45, rate=8000, cents=6000)
        other = dict(full, status="unbilled")
        rows = [customer, work, dict(work, id="time:repeat"), dict(full, id="time:open"),
                dict(other, id="time:missing", cents=None), dict(other, id="time:blank", description=" "),
                dict(other, id="time:free", rate=0, cents=0), dict(other, id="time:short", minutes=0),
                dict(other, id="time:partial", minutes=None), dict(other, id="time:round", cents=6001)]
        self.save(rows)
        self.restore()
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.assertFalse(self.post(rows, "compare")["agrees"])
        listing = self.get("?type=time")
        amounts = {r["id"]: r["cents"] for r in listing["items"]}
        self.assertEqual(amounts["time:zero"], 0)
        self.assertIsNone(amounts["time:missing"])
        self.assertEqual(listing["counts"]["open"], 3)
        self.assertIn("Amount recorded as zero.", listing["warnings"]["time:zero"])
        self.assertIn("Amount unavailable.", listing["warnings"]["time:missing"])
        self.assertIn("Hourly rate unavailable.", listing["warnings"]["time:zero"])
        for row in rows[1:]:
            saved = self.get("?ref=" + row["id"])["versions"]
            self.assertEqual([v["record"] for v in saved], [row])
            self.api("POST", dict(ref=row["id"], version=saved[0]["version"]), path="/api/history/time", status=400)
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        self.assertFalse(self.api("GET", path="/api/books?start=" + DAY + "&end=" + DAY)["entries"])

        self.save([other], changed=True)
        latest, prior = self.get("?ref=time:zero")["versions"]
        self.assertEqual(prior["record"], work)
        for source, expected in [(prior, 400), (latest, 200), (latest, 400)]:
            self.api("POST", dict(ref=work["id"], version=source["version"]), path="/api/history/time", status=expected)
        self.assertEqual([w["cents"] for w in self.api("GET", path="/api/invoices")["unbilled"]], [6000])

    def test_incomplete_time_still_requires_identity_and_valid_values(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:a", customer="customer:c", date=DAY, status="open")
        for fields in [dict(id="time:"), dict(customer="customer:d"), dict(status="billed"), dict(status="active"),
                       dict(cents=False), dict(minutes=1441), dict(rate=-1), dict(cents=-1), dict(description=0),
                       dict(rate="0"), dict(date=None), dict(invoice="invoice:A")]:
            with self.subTest(fields=fields):
                self.assertFalse(self.post([customer, dict(work, **fields)])["ready"])
        self.assertFalse(self.post([customer, work, work])["ready"])

    def test_timesheet_report_preserves_indistinguishable_rows_without_billing(self):
        first = dict(type="timesheet", report="Week-4", row=7, date=DAY, minutes=35, description="Drawing")
        rows = [first, dict(first, row=8)]
        baseline = history.reports({}, DAY, DAY)
        check = self.save(rows)
        self.assertEqual(check["counts"], {"new": 2})
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": 2})
        self.restore()
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 2})
        self.assertFalse(self.post(rows, "compare")["agrees"])
        listing = self.get("?type=timesheet&q=Drawing")
        self.assertEqual(listing["total"], 2)
        self.assertEqual(listing["report"], baseline)
        self.assertEqual(self.get("?type=customer")["total"], 0)
        self.assertEqual(self.get("?type=time")["total"], 0)
        self.assertEqual(self.get("?type=invoice")["total"], 0)
        for row in rows:
            key = "timesheet:@Week-4:" + str(row["row"])
            detail = self.get("?ref=" + key)
            self.assertEqual([v["record"] for v in detail["versions"]], [dict(row, id=key)])
            self.assertIn("Customer unknown.", detail["warnings"])
            self.assertIn("Time charge link unknown.", detail["warnings"])
            self.assertEqual(detail["related"], [])
            self.api("POST", dict(ref=key, version=detail["versions"][0]["version"]),
                     path="/api/history/time", status=400)
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        self.assertFalse(self.post([first, first])["ready"])
        self.assertFalse(self.post([dict(first, id="timesheet:duplicate")])["ready"])
        self.assertEqual(self.post([dict(first, report="Other")])["counts"], {"new": 1})
        self.assertEqual(self.post([dict(first, minutes=45)])["items"][0]["fields"], ["minutes"])

    def test_timesheet_report_orders_the_whole_source_and_isolates_other_reports(self):
        base = dict(type="timesheet", report="Drawing", date=DAY, description="Studio work")
        rows = [dict(base, row=i, minutes=35 if i <= 2 else 5) for i in range(1, 103)]
        rows[9].update(id="timesheet:original", date="2024-01-01", customer_label="Studio")
        rows.append(dict(base, report="Drawing 2", row=1, minutes=60))
        self.save(rows[::-1])
        self.assertEqual(self.get("?q=unrelated")["timesheets"], ["Drawing", "Drawing 2"])
        self.assertEqual(self.get("?timesheet=Drawing+2")["total_minutes"], 60)
        before = self.get("?timesheet=Drawing")
        self.assertEqual(before["total_minutes"], 570)
        items = before["items"]
        self.assertEqual([r["row"] for r in items], [str(i) for i in range(1, 103)])
        self.assertEqual([r["running"] for r in items], [35] + list(range(70, 571, 5)))
        self.assertEqual([r["minutes"] for r in items], [35, 35] + [5] * 100)
        self.assertEqual((items[9]["id"], items[9]["customer"]), ("timesheet:original", "Studio"))
        self.assertFalse(any(r["gap"] for r in items))
        self.restore()
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 103})
        self.assertEqual(self.get("?timesheet=Drawing"), before)
        self.assertEqual(self.get("?type=time")["total"], 0)
        self.assertEqual(self.get("?type=invoice")["total"], 0)
        self.assertEqual(self.get()["report"], history.reports({}, "1000-01-01", DAY))
        self.api("GET", path="/api/history?timesheet=Draw", status=400)

    def test_timesheet_totals_stop_at_unknown_duration_or_missing_position(self):
        base = dict(type="timesheet", report="Week", date=DAY)
        self.save([dict(base, row=1, minutes=0), dict(base, row=2), dict(base, row=5, minutes=15)])
        report = self.get("?timesheet=Week")
        self.assertIsNone(report["total_minutes"])
        self.assertEqual([r["running"] for r in report["items"]], [0, None, None])
        self.assertEqual([r["minutes"] for r in report["items"]], [0, None, 15])
        self.assertEqual(report["items"][2]["gap"], "3–4")
        self.save([dict(base, row=2, minutes=1440), dict(base, row=3, minutes=5)], changed=True)
        partial = self.get("?timesheet=Week")
        self.assertEqual([r["running"] for r in partial["items"]], [0, 1440, 1445, None])
        self.assertEqual(partial["items"][-1]["gap"], "4")
        self.assertIsNone(partial["total_minutes"])
        self.save([dict(base, row=4, minutes=10)])
        self.restore()
        self.assertEqual(self.get("?timesheet=Week")["total_minutes"], 1470)

    def test_timesheet_leading_gap_keeps_large_source_positions_exact(self):
        self.save([dict(type="timesheet", report="Later", row=2**63 - 1, date=DAY, minutes=15)])
        report = self.get("?timesheet=Later")
        item, = report["items"]
        self.assertEqual(item["row"], "9223372036854775807")
        self.assertEqual(item["gap"], "1–9223372036854775806")
        self.assertIsNone(item["running"])
        self.assertIsNone(report["total_minutes"])

    def test_timesheet_charge_requires_a_documented_reference(self):
        party = dict(id="customer:c", name="Studio")
        charge = dict(id="time:t", date=DAY, customer=party["id"], description="Drawing",
                      minutes=35, status="open")
        row = dict(id="timesheet:original", report="Week-4", row=1, date=DAY,
                   minutes=35, description="Drawing", customer=party["id"])
        self.save([party, charge, row])
        self.assertEqual(self.get("?ref=timesheet:original")["related"], [party["id"]])
        linked = dict(row, charge=charge["id"], charge_evidence="Source export mapping 42")
        for patch in [dict(charge=charge["id"]), dict(charge_evidence="mapping"),
                      dict(links=[charge["id"]]), dict(invoice="invoice:x"), dict(time=charge["id"]),
                      dict(row=True), dict(row=0), dict(report=" "), dict(minutes=-1),
                      dict(minutes=1441), dict(customer="customer:missing"), dict(report="Moved")]:
            with self.subTest(patch=patch):
                self.assertFalse(self.post([dict(row, **patch)])["ready"])
        for patch in [dict(charge="time:missing"), dict(charge_evidence=" "), dict(minutes=40),
                      dict(date="2024-01-01"), dict(customer="customer:d")]:
            with self.subTest(patch=patch):
                self.assertFalse(self.post([dict(id="customer:d", name="Studio"), dict(linked, **patch)])["ready"])
        self.assertFalse(self.post([dict(charge, links=[row["id"]])])["ready"])
        self.save([linked], changed=True)
        self.restore()
        self.assertIn(row["id"], self.get("?ref=time:t")["related"])
        self.assertIn(charge["id"], self.get("?ref=timesheet:original")["related"])
        self.assertFalse(self.post([dict(linked, id="timesheet:other", row=2)])["ready"])
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])

    def test_project_work_billed_to_another_customer_survives_restore(self):
        studio = dict(id="customer:s", name="Studio")
        north = dict(id="customer:n", name="North")
        south = dict(id="customer:t", name="South")
        work = dict(id="time:task", date=DAY, status="converted", description="Drawing",
                    customer=north["id"], invoice="invoice:A", minutes=60, rate=5000, cents=5000)
        billing = dict(service_customer=north["id"], billed_customer=studio["id"], evidence="Ticket 75")
        line = dict(id="sketch", time=work["id"], cents=5000, date=DAY, service_billing=billing)
        other = dict(id="map", cents=1000, service_billing=dict(billing, service_customer=south["id"],
                                                              evidence="Ticket 82"))
        bill = invoice("A", "s", 6000, lines=[line, other])
        rows = [studio, north, south, work, bill]
        self.save(rows)
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": 5})
        self.restore()
        self.assertTrue(self.post(rows, "compare")["agrees"])
        self.assertEqual(self.get()["report"]["balances"], {"customer:s": 6000})
        self.assertEqual(set(self.get("?ref=invoice:A")["related"]), {r["id"] for r in rows[:-1]})
        for party in (studio, north, south):
            self.assertIn(bill["id"], self.get("?ref=" + party["id"])["related"])
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        self.assertFalse(self.post([payment("P", "n", "A", 6000)])["ready"])
        self.save([payment("P", "s", "A", 6000)])
        self.assertFalse(self.get()["report"]["aging"])

        # A corrected line can change the project without rewriting the earlier bill.
        corrected = dict(bill, lines=[line, dict(id="map", cents=1000)])
        self.save([corrected], changed=True)
        self.restore()
        self.assertNotIn(bill["id"], self.get("?ref=customer:t")["related"])
        self.assertEqual([v["record"] for v in self.get("?ref=invoice:A")["versions"]], [corrected, bill])

    def test_service_billing_requires_the_documented_pair_on_the_correct_line(self):
        parties = [dict(id="customer:" + key, name="Studio") for key in ("s", "n", "t")]
        work = dict(id="time:task", date=DAY, status="billed", description="Drawing",
                    customer="customer:n", invoice="invoice:A", cents=5000)
        billing = dict(service_customer="customer:n", billed_customer="customer:s", evidence="Ticket 75")
        line = dict(id="sketch", cents=5000, date=DAY, time=work["id"], service_billing=billing)
        bill = invoice("A", "s", 5000, lines=[line])
        self.save([*parties, work, bill])
        for bad in (None, [], {}, dict(billing, evidence=" "), dict(billing, evidence=4),
                    dict(billing, service_customer="customer:missing"), dict(billing, service_customer="time:task"),
                    dict(billing, service_customer="customer:t"), dict(billing, billed_customer="customer:t"),
                    dict(service_customer="customer:n", billed_customer="customer:s")):
            with self.subTest(bad=bad):
                self.assertFalse(self.post([dict(bill, lines=[dict(line, service_billing=bad)])])["ready"])
        for bad in (dict(work, customer="customer:t"), dict(work, invoice="invoice:B"),
                    dict(bill, customer="customer:t"), dict(bill, lines=[dict(line, date="2024-01-30")]),
                    dict(bill, lines=[dict(id="bare", cents=5000, time=work["id"], service_customer_label="North")]),
                    dict(bill, cents=10000, lines=[line, dict(line, id="again")])):
            self.assertFalse(self.post([bad])["ready"])
        self.assertEqual(self.get()["report"]["balances"], {"customer:s": 5000})

    def test_converted_charge_survives_without_an_invoice_and_never_becomes_work(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:t", customer=customer["id"], date=DAY, status="converted",
                    description="Drawing", minutes=35, rate=6000, cents=3500)
        rows = [customer, work]
        self.assertIn("invoice", self.save(rows)["warnings"]["time:t"][0])
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 2})
        self.restore()
        self.assertEqual(self.get("?type=time&status=converted")["total"], 1)
        self.assertEqual(self.get()["report"]["totals"]["income"], 0)
        self.assertFalse(self.get()["report"]["aging"])
        self.assertFalse(self.post(rows, "compare")["agrees"])
        detail = self.get("?ref=time:t")
        self.assertEqual(detail["related"], [customer["id"]])
        self.assertEqual([v["record"] for v in detail["versions"]], [work])
        self.api("POST", dict(ref=work["id"], version=detail["versions"][0]["version"]),
                 path="/api/history/time", status=400)
        # A later register showing only "open" cannot undo the original conversion.
        self.save([dict(work, status="open")], changed=True)
        self.assertFalse(self.post([dict(work, status="unbilled")])["ready"])
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        self.assertEqual(self.get("?type=invoice")["total"], 0)

    def test_converted_charge_requires_both_original_references_before_linking(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:t", customer=customer["id"], date=DAY, status="converted",
                    description="Drawing", minutes=35, rate=6000, cents=3500)
        bill = invoice("A", "c", 3500)
        self.save([customer, work, bill])
        self.assertNotIn(bill["id"], self.get("?ref=time:t")["related"])
        linked = dict(work, invoice=bill["id"])
        line = dict(id="first", time=work["id"], date=DAY, cents=3500)
        paired = dict(bill, lines=[line])
        for rows in [[linked], [paired], [dict(work, links=[bill["id"]])], [dict(bill, links=[work["id"]])],
                     [linked, dict(paired, lines=[dict(line, date="2024-01-25")])],
                     [linked, dict(id="customer:d", name="Studio"), dict(paired, customer="customer:d")],
                     [linked, dict(paired, cents=7000, lines=[line, dict(line, id="second")])]]:
            with self.subTest(rows=rows):
                self.assertFalse(self.post(rows)["ready"])
        self.save([linked, paired], changed=True)
        self.restore()
        detail = self.get("?ref=time:t")
        self.assertEqual([v["record"] for v in detail["versions"]], [linked, work])
        self.assertFalse(detail["warnings"])
        self.assertIn(bill["id"], detail["related"])
        self.assertIn(work["id"], self.get("?ref=invoice:A")["related"])
        self.assertTrue(self.post([customer, linked, paired], "compare")["agrees"])
        self.assertEqual(self.get()["report"]["balances"], {"customer:c": 3500})
        self.api("POST", dict(ref=work["id"], version=detail["versions"][0]["version"]),
                 path="/api/history/time", status=400)
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])

    def test_billed_time_and_price_have_independent_values(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:t", customer=customer["id"], date="2024-01-22", status="billed",
                    cents=8000, invoice="invoice:A", description="Design")
        line = dict(id="first", time=work["id"], date=work["date"], cents=6000)
        bill = invoice("A", "c", 6000, lines=[line])
        rows = [customer, work, bill]
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 3})
        self.restore()
        for row in (work, bill):
            detail = self.get("?ref=" + row["id"])
            self.assertEqual([v["record"] for v in detail["versions"]], [row])
            self.assertTrue(any("8000" in w and "6000" in w and "-2000" in w for w in detail["warnings"]))
        self.assertEqual(self.get()["report"]["balances"], {"customer:c": 6000})
        self.api("POST", dict(ref=work["id"], version=self.get("?ref=time:t")["versions"][0]["version"]),
                 path="/api/history/time", status=400)
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        for changed in ([customer, dict(work, cents=7900), bill],
                        [customer, work, dict(bill, cents=5900, lines=[dict(line, cents=5900)])]):
            self.assertEqual(self.post(changed, "compare")["counts"]["changed"], 1)
        for bad in [dict(bill, lines=[dict(line, date=DAY)]), dict(bill, lines=[dict(line, time="time:wrong")]),
                    dict(bill, cents=12000, lines=[line, dict(line, id="second")]), dict(work, invoice="invoice:B"),
                    dict(work, date="2024-02-03"), dict(work, customer="customer:d")]:
            self.assertFalse(self.post([dict(customer, id="customer:d"), bad])["ready"])

    def test_long_time_endings_survive_compare_search_and_restore(self):
        customer = dict(id="customer:c", name="Studio")
        prefix = "a" * 2000
        work = dict(id="time:a", date=DAY, customer=customer["id"], description=prefix + "X", status="open")
        other = dict(work, id="time:b", description=prefix + "Y", status="unbilled", minutes=60, rate=500, cents=500)
        rows = [customer, work, other]
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 3})
        self.restore()
        for row in rows[1:]:
            detail = self.get("?ref=" + row["id"])
            self.assertEqual(detail["versions"][0]["record"], row)
            self.assertTrue(detail["warnings"])
            self.assertEqual(self.get("?q=" + row["description"][-12:])["total"], 1)
            self.api("POST", dict(ref=row["id"], version=detail["versions"][0]["version"]),
                     path="/api/history/time", status=400)
        review = self.post([customer, dict(work, description=prefix + "Z"), other], "compare")
        self.assertEqual([i["fields"] for i in review["items"] if i["state"] == "changed"], [["description"]])
        self.assertFalse(self.post([dict(work, description="bad\x00data")])["ready"])
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])

    def test_restore_time_keeps_explicit_service_details_without_reassigning_the_customer(self):
        customer = dict(id="customer:c", name="Studio")
        work = dict(id="time:a", date=DAY, customer=customer["id"], description="Review",
                    status="unbilled", minutes=60, rate=500, cents=500,
                    service_customer_label="Studio:North", service="Design")
        rows = [customer, work, dict(work, id="time:b", service="X" * 501),
                dict(work, id="time:c", service_customer_label=["North"])]
        self.save(rows)
        for row in rows[1:]:
            item = self.get("?ref=" + row["id"])
            self.assertEqual(bool(item["warnings"]), row != work)
            args = dict(ref=row["id"], version=item["versions"][0]["version"], service="Override")
            self.api("POST", args, path="/api/history/time", status=200 if row == work else 400)
        self.restore()
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        entry, = self.api("GET", path="/api/invoices")["unbilled"]
        self.assertEqual((entry["customer"], entry["service_customer_label"], entry["service"]),
                         ("Studio [customer:c]", "Studio:North", "Design"))

    def test_eligible_long_time_restores_once_with_verbatim_text(self):
        customer = dict(id="customer:c", name="Studio")
        original = "  " + "x" * 495 + "\nEND"
        work = dict(id="time:a", date=DAY, customer=customer["id"], description=original,
                    status="unbilled", minutes=60, rate=500, cents=500)
        rows = [customer, work, dict(work, id="time:b", description=""),
                dict(work, id="time:c", status="converted"), dict(work, id="time:d", cents=600),
                dict(work, id="time:e", status="open"), dict(work, id="time:f", description=" ")]
        self.save(rows)
        self.restore()
        for row in rows[1:]:
            item = self.get("?ref=" + row["id"])
            args = dict(ref=row["id"], version=item["versions"][0]["version"])
            self.assertEqual(bool(item["warnings"]), row != work)
            self.api("POST", dict(args, blank_description=True), path="/api/history/time",
                     status=200 if row == work else 400)
            self.api("POST", args, path="/api/history/time", status=400)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        restored, = self.api("GET", path="/api/invoices")["unbilled"]
        self.assertEqual(restored["description"], original)
        self.assertEqual(self.get("?ref=time:a")["versions"][0]["record"], work)

    def test_identify_sends_among_same_minute_edits_in_both_history_views(self):
        sale = invoice("A", "one", 1200, invoice_activity=dict(sent_count=2))
        edit = dict(action="Indirect edit", date=DAY, time=DAY + "T10:01:00Z", links=[sale["id"]])
        events = [dict(edit, id="activity:" + name, source_order=i)
                  for i, name in enumerate(("z", "m", "a"), 1)]
        events[0]["sent_invoice"] = events[2]["sent_invoice"] = sale["id"]
        events[1]["changes"] = {"last_sent": edit["time"]}
        self.save([dict(id="customer:one", name="Example"), sale, *events])
        self.restore()
        item = self.get("?ref=invoice:A")
        links = [item["linked_activity"][k] for k in item["related"] if k.startswith("activity:")]
        for view in (links, self.get("?type=activity")["items"]):
            self.assertEqual([r["id"] for r in view], [e["id"] for e in events])
            self.assertEqual([r.get("sent_invoice") for r in view], [sale["id"], None, sale["id"]])
            self.assertTrue(all(r["action"] == edit["action"] and r["time"] == edit["time"] for r in view))
            self.assertNotIn("changes", view[1])

    def test_send_posting_swap_survives_restore_but_prevents_agreement_until_corrected(self):
        rows = [dict(id="customer:one", name="Fir Studio"), account("ar", "asset"), account("work", "income")]
        corrected, warnings = [], {}
        for key, other in (("A", "B"), ("B", "A")):
            journal = entry(key, "ar", "work", 2500, kind="Invoice", party="customer:one")
            sale = invoice(key, "one", 2500, entry=journal["id"], lines=[dict(id="a", income="account:work", cents=2500)],
                           invoice_activity=dict(sent_count=1, last_sent_date=DAY))
            event = dict(id="activity:send" + key, action="Emailed", date=DAY, actor="Example",
                         time=DAY + "T10:01:00Z", sent_invoice="invoice:" + other,
                         links=["invoice:" + other, journal["id"]])
            rows.extend([journal, sale, event])
            corrected.append(dict(event, sent_invoice=sale["id"], links=[sale["id"], journal["id"]]))
            note = (f"Check activity:send{key}. The send links to entry:{key}. "
                    f"The journal entry for invoice:{other} is entry:{other}.")
            warnings[event["id"]] = warnings[event["sent_invoice"]] = [note]

        self.assertEqual(self.save(rows)["warnings"], warnings)
        self.restore()
        for ref, notes in warnings.items():
            self.assertEqual(self.get("?ref=" + ref)["warnings"], notes)
        same = self.post(rows[::-1], "compare")
        self.assertEqual(same["warnings"], warnings)
        self.assertFalse(same["agrees"])
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": 9})
        self.assertFalse(self.save(corrected, changed=True)["warnings"])
        current = [r for r in rows if "sent_invoice" not in r] + corrected
        self.assertTrue(self.post(current, "compare")["agrees"])
        versions = self.get("?ref=activity:sendA")["versions"]
        self.assertEqual([v["record"]["sent_invoice"] for v in versions], ["invoice:A", "invoice:B"])

    def test_send_posting_check_requires_explicit_send_and_conflicting_invoice_entry(self):
        rows = [dict(id="customer:one", name="Example"), account("ar", "asset"), account("work", "income"),
                entry("sale", "ar", "work", 1200, kind="Invoice", party="customer:one"),
                entry("other", "ar", "work", 1200, kind="Invoice", party="customer:one"),
                entry("extra", "ar", "work", 1200, kind="Adjustment"),
                invoice("A", "one", 1200, entry="entry:sale"), invoice("B", "one", 1200, entry="entry:other"),
                invoice("C", "one", 1200)]

        def event(name, **fields):
            return dict(id="activity:" + name, date=DAY, time=DAY + "T11:30:00Z", actor="Example", **fields)

        rows.extend([event("edit", action="Edited", links=["invoice:A", "entry:other"]),
                     event("missing", action="Sent", sent_invoice="invoice:A"),
                     event("unknown", action="Sent", sent_invoice="invoice:C", links=["entry:sale"]),
                     event("extra", action="Sent", sent_invoice="invoice:A", links=["entry:extra"]),
                     event("related", action="Sent", sent_invoice="invoice:A", links=["entry:other", "entry:sale"])])
        self.assertFalse(self.save(rows)["warnings"])

    def test_send_count_uses_only_explicit_events_across_restore(self):
        sale = invoice("A", "one", 1200, invoice_activity=dict(sent_count=3))
        event = dict(id="activity:first", action="Emailed", actor="Example", date=DAY,
                     time=DAY + "T10:01:00Z", sent_invoice="invoice:A")
        edit = dict(id="activity:edit", action="Edited", actor="Example", date=DAY,
                    time=event["time"], links=["invoice:A"], changes={"last_sent": event["time"]})
        rows = [dict(id="customer:one", name="Example"), sale,
                invoice("B", "one", 2400, invoice_activity=dict(sent_count=1)),
                event, dict(event, id="activity:second", links=["invoice:A"]), edit,
                dict(event, id="activity:other", sent_invoice="invoice:B")]
        note = "Send events recorded: 3. Linked sends: 2. Check the original invoice activity."
        self.assertEqual(self.save(rows)["warnings"], {"invoice:A": [note]})
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 7})
        self.restore()
        self.assertEqual(self.get("?ref=invoice:A")["warnings"], [note])
        self.assertEqual(self.get("?ref=activity:first")["related"], ["invoice:A"])
        self.assertFalse(self.post(rows, "compare")["agrees"])
        for count in (0, 1, True, "2", -1):
            self.assertIn("invoice:A", self.post([dict(sale, invoice_activity=dict(sent_count=count))])["warnings"])
        for count in (2, None):
            self.assertNotIn("invoice:A", self.post([dict(sale, invoice_activity=dict(sent_count=count))])["warnings"])
        for patch in (dict(sent_invoice="invoice:missing"), dict(sent_invoice="customer:one"),
                      dict(status="unavailable"), dict(links=["invoice:B"])):
            self.assertFalse(self.post([dict(event, id="activity:bad", **patch)])["ready"])
        extra = dict(event, id="activity:third")
        self.assertFalse(self.save([extra])["warnings"])
        self.assertTrue(self.post(rows + [extra], "compare")["agrees"])

    def test_last_send_dates_detect_swapped_links_after_restore_with_equal_counts(self):
        early, late = "2024-02-01", "2024-02-03"
        rows = [dict(id="customer:one", name="Example"),
                invoice("A", "one", 2500, invoice_activity=dict(sent_count=1, last_sent_date=early)),
                invoice("B", "one", 2500, invoice_activity=dict(sent_count=1, last_sent_date=late)),
                dict(id="activity:early", action="Emailed", actor="Example", date=early,
                     time=early + "T14:30:00Z", sent_invoice="invoice:B"),
                dict(id="activity:late", action="Emailed", actor="Example", date=late,
                     time=late + "T14:30:00Z", sent_invoice="invoice:A")]
        notes = self.post(rows)["warnings"]
        self.assertEqual(set(notes), {"invoice:A", "invoice:B"})
        for key, recorded, linked in (("invoice:A", early, late), ("invoice:B", late, early)):
            self.assertEqual(notes[key], [f"Last send date recorded: {recorded}. Latest linked send: {linked}. "
                                          "Check the original invoice activity."])
        self.assertEqual(self.save(rows)["warnings"], notes)
        self.restore()
        self.assertEqual(self.get("?ref=invoice:A")["warnings"], notes["invoice:A"])
        compared = self.post(rows, "compare")
        self.assertEqual(compared["counts"], {"unchanged": 5})
        self.assertEqual(compared["warnings"], notes)
        self.assertFalse(compared["agrees"])
        rows[3]["sent_invoice"], rows[4]["sent_invoice"] = "invoice:A", "invoice:B"
        self.assertEqual(self.save(rows, changed=True)["counts"], {"changed": 2, "unchanged": 3})
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 5})
        self.assertTrue(self.post(rows, "compare")["agrees"])

    def test_last_send_uses_latest_explicit_calendar_date_and_tolerates_unknowns(self):
        day = "2024-02-03"
        sale = invoice("A", "one", 2500, invoice_activity=dict(last_sent_date=day))
        edit = dict(id="activity:edit", action="Edited", actor="Example", date="2024-02-04",
                    time="2024-02-04T11:00:00Z", links=["invoice:A"])
        rows = [dict(id="customer:one", name="Example"), sale, edit]
        self.assertIn("No linked send", self.post(rows)["warnings"]["invoice:A"][0])
        rows.extend([dict(edit, id="activity:late", date=day, time=day + "T23:59:00-08:00", sent_invoice="invoice:A"),
                     dict(edit, id="activity:early", date="2024-02-01", time="2024-02-01T12:00:00Z",
                          sent_invoice="invoice:A")])
        self.assertFalse(self.save(rows)["warnings"])
        for value in ("2024-02-30", "2/3/24", True, [], ""):
            changed = dict(sale, invoice_activity=dict(last_sent_date=value))
            self.assertIn("YYYY-MM-DD", self.post([changed])["warnings"]["invoice:A"][0])
        for summary in ({}, dict(last_sent_date=None), dict(sent_count=2, last_sent_date=day)):
            self.assertFalse(self.post([dict(sale, invoice_activity=summary)])["warnings"])

    def test_invoice_payment_details_detect_a_swap_after_restore_even_when_totals_agree(self):
        def paid(ref, day):
            activity = dict(payment_events=1, payment_details=[dict(date=day, cents=2700)])
            return invoice(ref, "one", 2700, status="paid", invoice_activity=activity)

        rows = [dict(id="customer:one", name="Example"),
                paid("Blue", "2024-02-02"), paid("Yellow", "2024-02-07"),
                payment("early", "one", "Yellow", 2700, day="2024-02-02"),
                payment("late", "one", "Blue", 2700, day="2024-02-07")]
        notes = self.post(rows)["warnings"]
        for key in ("invoice:Blue", "invoice:Yellow"):
            self.assertIn("Check the payment dates and amounts", notes[key][0])
        self.assertEqual(self.save(rows)["warnings"], notes)
        self.restore()
        self.assertEqual(self.get("?ref=invoice:Blue")["warnings"], notes["invoice:Blue"])
        compared = self.post(rows, "compare")
        self.assertEqual(compared["counts"], {"unchanged": 5})
        self.assertEqual(compared["warnings"], notes)
        self.assertFalse(compared["agrees"])
        def first_receipt():
            group, = self.get("?start=2024-02-02&end=2024-02-02")["received_payments"]
            return [(item["id"], item["cents"]) for item in group["items"]]

        self.assertEqual(first_receipt(), [("invoice:Yellow", 2700), ("payment:early", 2700)])
        rows[3]["allocations"], rows[4]["allocations"] = rows[4]["allocations"], rows[3]["allocations"]
        fixed = self.save(rows, changed=True)
        self.assertEqual(fixed["counts"], {"changed": 2, "unchanged": 3})
        self.assertEqual(first_receipt(), [("invoice:Blue", 2700), ("payment:early", 2700)])
        self.assertFalse(self.get("?ref=invoice:Blue")["warnings"])
        self.assertFalse(self.get("?ref=invoice:Yellow")["warnings"])
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 5})

    def test_invoice_lists_show_current_balances_without_changing_historical_aging(self):
        rows = [dict(id="customer:one", name="Pine"), dict(id="customer:two", name="Pine"),
                invoice("Z", "one", 7000, status="paid"),
                invoice("A", "one", 5000, status="partial", terms="Net 15", due="2024-02-15"),
                invoice("B", "two", 2500, status="overdue", terms=""),
                invoice("future", "one", 9000, date="2024-02-06", due=None),
                payment("full", "one", "Z", 7000, day="2024-02-02"),
                payment("part", "one", "A", 2000, day="2024-02-05")]
        self.save(rows)
        snapshot = self.get("?start=" + DAY + "&end=" + DAY)
        result = snapshot["invoice_lists"]
        self.assertFalse(result["review"])
        self.assertEqual([(i["number"], i["balance"]) for i in result["items"]],
                         [("A", 3000), ("B", 2500), ("Z", 0)])
        self.assertEqual((result["amount"], result["balance"], result["open_balance"]), (14500, 5500, 5500))
        one, two = result["open_groups"]
        self.assertEqual((one["customer"], one["balance"], one["items"][0]["terms"]), ("customer:one", 3000, "Net 15"))
        self.assertEqual((two["customer"], two["balance"], two["items"][0]["terms"]), ("customer:two", 2500, ""))
        self.assertIsNone(result["items"][2]["terms"])
        self.assertEqual({i["id"]: i["cents"] for i in snapshot["report"]["aging"]},
                         {"invoice:A": 5000, "invoice:B": 2500, "invoice:Z": 7000})
        before = self.get("?end=2024-01-30")["invoice_lists"]
        self.assertFalse(before["items"] or before["open_groups"] or before["open_balance"])
        payment_day = self.get("?start=2024-02-02&end=2024-02-02")["invoice_lists"]
        self.assertEqual(payment_day["items"], [])
        self.assertEqual(payment_day["open_groups"], result["open_groups"])
        self.restore()
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": len(rows)})
        restored = self.get("?start=" + DAY + "&end=" + DAY + "&type=entry&q=unrelated&offset=100")
        self.assertEqual(restored["invoice_lists"], result)
        self.assertEqual(restored["report"], snapshot["report"])

    def test_open_invoice_running_balances_restart_by_customer_and_keep_original_totals(self):
        rows = [dict(id="customer:a", name="Oak"), dict(id="customer:b", name="Oak"),
                invoice("A", "a", 5000, status="partial"),
                payment("part", "a", "A", 2000, day="2024-02-03"),
                invoice("B", "a", 1400, date="2024-02-01"),
                invoice("C", "b", 1600, date="2024-02-01"),
                invoice("D", "a", 1000, status="paid"), payment("settle", "a", "D", 1000),
                invoice("review", "b", 900, status="paid"),
                invoice("future", "a", 400, date="2024-02-02")]
        self.save(rows)
        query = "?start=2024-02-01&end=2024-02-01"
        original = self.get(query)
        result = original["invoice_lists"]
        self.assertEqual((result["amount"], result["balance"]), (3000, 3000))
        self.assertTrue(all("running" not in item for item in result["items"]))
        self.assertEqual((result["open_original"], result["open_balance"]), (8000, 6000))
        self.assertEqual([item["id"] for item in result["review"]], ["invoice:review"])
        first, second = result["open_groups"]
        self.assertEqual((first["customer"], first["original"], first["balance"]), ("customer:a", 6400, 4400))
        self.assertEqual([(i["id"], i["cents"], i["balance"], i["running"]) for i in first["items"]],
                         [("invoice:A", 5000, 3000, 3000), ("invoice:B", 1400, 1400, 4400)])
        self.assertEqual((second["customer"], second["original"], second["balance"]), ("customer:b", 1600, 1600))
        self.assertEqual(second["items"][0]["running"], 1600)
        self.assertEqual(original["report"]["balances"]["customer:a"], 6400)
        self.assertEqual(self.get("?end=2024-01-30")["invoice_lists"]["open_original"], 0)
        self.restore()
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": len(rows)})
        restored = self.get(query + "&q=unrelated&offset=100")
        self.assertEqual(restored["invoice_lists"], result)
        self.assertEqual(restored["report"], original["report"])

    def test_invoice_list_keeps_source_labels_and_paid_terms_separate_from_balances(self):
        source = {"Sent": "Yes", "Sales printed": "No", "A/R paid": "Paid"}
        rows = [dict(id="customer:one", name="Elm"), account("Due", "asset"), account("Sales", "income"),
                invoice("A", "one", 7000, status="paid", entry="entry:A", terms="Earlier agreement"),
                entry("A", "Due", "Sales", 7000, kind="Invoice", party="customer:one",
                      transaction_list={**source, "Memo": "Order", "Open balance": "0.00"}),
                payment("full", "one", "A", 7000, day="2024-02-02"),
                invoice("B", "one", 1200, terms="", entry="entry:B"),
                entry("B", "Due", "Sales", 1200, kind="Invoice", party="customer:one",
                      transaction_list={"Sent": "", "Sales printed": False, "A/R paid": "Unpaid"}),
                invoice("C", "one", 1800)]
        self.save(rows)
        query = "?start=" + DAY + "&end=" + DAY
        before = self.get(query)
        rows[3]["terms"] = "Net 30"
        self.assertEqual(self.save(rows, changed=True)["counts"]["changed"], 1)
        self.restore()
        self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": len(rows)})
        snapshot = self.get(query)
        result = snapshot["invoice_lists"]
        a, b, c = result["items"]
        self.assertEqual((a["terms"], a["memo"], a["balance"]), ("Net 30", "Order", 0))
        self.assertEqual(a["source_status"], source)
        self.assertEqual((b["terms"], b["source_status"]), ("", {"Sent": "", "A/R paid": "Unpaid"}))
        self.assertEqual((c["terms"], c["source_status"]), (None, {}))
        self.assertEqual((result["amount"], result["balance"]), (10000, 3000))
        self.assertEqual([r["number"] for r in result["open_groups"][0]["items"]], ["B", "C"])
        versions = self.get("?ref=invoice:A")["versions"]
        self.assertEqual([v["record"]["terms"] for v in versions], ["Net 30", "Earlier agreement"])
        self.assertEqual(snapshot["report"], before["report"])

    def test_aging_orders_invoices_by_date_reference_and_record_id(self):
        rows = [dict(id="customer:one", name="Elm"),
                invoice("B", "one", 1400, reference="Same"),
                invoice("A", "one", 1200, reference="Same"),
                invoice("Z", "one", 2000, date="2024-01-30"),
                invoice("C", "one", 800, reference="First")]

        def aging(items):
            return history.reports({r["id"]: r for r in items}, DAY, DAY)["aging"]

        ordered = aging(rows)
        self.assertEqual([r["id"] for r in ordered], ["invoice:Z", "invoice:C", "invoice:A", "invoice:B"])
        self.assertEqual(ordered, aging(reversed(rows)))

    def test_invoice_list_preserves_the_original_memo_and_checks_open_amounts_independently(self):
        rows = [dict(id="customer:a", name="Elm"), account("Due", "asset"), account("Sales", "income")]
        for ref, balance in [("A", "1,200.00"), ("B", "1200.01"), ("C", "1199.99"), ("D", None)]:
            rows.extend([invoice(ref, "a", 120000, entry="entry:" + ref),
                         entry(ref, "Due", "Sales", 120000, kind="Invoice", party="customer:a",
                               transaction_list={"Memo": "Original " + ref, "Open balance": balance})])
        self.save(rows)
        result = self.get()["invoice_lists"]
        item, = result["items"]
        self.assertEqual((item["id"], item["memo"], result["open_balance"]), ("invoice:A", "Original A", 120000))
        self.assertEqual([i["id"] for i in result["review"]], ["invoice:B", "invoice:C", "invoice:D"])
        self.assertEqual(self.get("?start=2024-02-01")["invoice_lists"]["review"], result["review"])

    def test_invoice_list_keeps_ambiguous_balances_out_of_both_totals(self):
        rows = [dict(id="customer:a", name="Elm"), invoice("ok", "a", 6500),
                invoice("advance", "a", 3200, status="paid"),
                payment("early", "a", "advance", 3200, day="2024-01-15"),
                invoice("fully", "a", 3300), payment("full", "a", "fully", 3300)]
        for status in ("paid", "partial", "deposited", "disputed", "void"):
            rows.append(invoice(status, "a", 2000, status=status))
        self.save(rows)
        result = self.get()["invoice_lists"]
        self.assertEqual((result["amount"], result["balance"], result["open_balance"]), (6500, 6500, 6500))
        self.assertEqual({i["id"] for i in result["review"]},
                         {r["id"] for r in rows[2:] if r["id"].startswith("invoice:")})

    def test_received_payments_select_whole_documents_by_receipt_date_even_for_advances(self):
        rows = [dict(id="customer:a", name="Pine"),
                invoice("A", "a", 4000, status="paid", received_order=2),
                invoice("B", "a", 5000, status="paid", received_order=3),
                invoice("C", "a", 3000),
                payment("split", "a", "A", 6000, day="2024-01-20", received_order=1, allocations=[
                    dict(invoice="invoice:A", cents=4000, applied_on=DAY),
                    dict(invoice="invoice:B", cents=2000, applied_on=DAY)]),
                payment("last", "a", "B", 3000, day="2024-02-05", received_order=4)]
        self.save(rows)

        def selected(start, end):
            result = self.get(f"?start={start}&end={end}&q=unrelated&type=customer&offset=100")
            self.assertFalse(result["items"])
            return [(item["id"], item["cents"]) for group in result["received_payments"] for item in group["items"]]

        first = [("payment:split", 6000), ("invoice:A", 4000), ("invoice:B", 5000)]
        final = ("payment:last", 3000)
        before = self.get()["report"]
        for restored in (False, True):
            if restored:
                self.restore()
                self.assertEqual(self.save(rows[::-1])["counts"], {"unchanged": len(rows)})
            self.assertEqual(selected("2024-01-20", "2024-01-20"), first)
            self.assertEqual(selected(DAY, DAY), [])  # Both applications occurred on this day.
            self.assertEqual(selected("2024-02-05", "2024-02-05"), [first[-1], final])
            self.assertEqual(selected("2024-01-20", "2024-02-05"), first + [final])
            self.assertEqual(self.get()["report"], before)
        rows[1]["received_order"], rows[2]["received_order"] = 3, 2
        preview = self.post(rows, "compare")
        self.assertEqual(preview["counts"], {"changed": 2, "unchanged": 4})
        self.assertEqual([item["fields"] for item in preview["items"] if item["state"] == "changed"],
                         [["received_order"], ["received_order"]])
        self.assertEqual(selected("2024-01-20", "2024-01-20"), first)

    def test_received_groups_use_explicit_parent_links_and_preserve_original_payment_fields(self):
        journal = entry("in", "Bank", "Due", 1700, kind="Payment", party="customer:b",
                        transaction_list={"Num": "004", "Memo": ""})
        rows = [account("Bank", "bank"), account("Due", "asset"),
                dict(id="customer:a", name="Pine"), dict(id="customer:other", name="Pine"),
                dict(id="customer:b", name="Pine:Elm", received_parent="customer:a"),
                invoice("A", "b", 1700, status="paid"), journal, payment("one", "b", "A", 1700, entry="entry:in"),
                invoice("B", "other", 900, status="paid"), payment("two", "other", "B", 900)]
        self.save(rows)
        parent, other = self.get()["received_payments"]
        self.assertEqual((parent["customer"], parent["items"]), ("customer:a", []))
        child, = parent["children"]
        self.assertEqual((child["customer"], child["name"]), ("customer:b", "Elm"))
        self.assertEqual(child["items"][0]["number"], "A")
        self.assertIsNone(child["items"][0]["memo"])
        self.assertEqual(child["items"][1], dict(id="payment:one", date=DAY, kind="Payment",
                                                number="004", memo="", cents=1700))
        self.assertEqual(other["customer"], "customer:other")
        self.assertEqual(self.get("?ref=customer:a")["related"], ["customer:b"])
        self.assertFalse(self.post([dict(rows[2], received_parent="customer:b")])["ready"])

    def test_received_report_rejects_ambiguous_positions_and_invalid_groups_but_reads_old_extras(self):
        import json
        customer = dict(id="customer:a", name="Pine")
        sale = invoice("A", "a", 900, status="paid")
        pay = payment("one", "a", "A", 900)
        self.save([customer, sale, pay])
        for value in [0, -2, True, "1", []]:
            self.assertFalse(self.post([dict(sale, received_order=value)])["ready"])
        for value in ["customer:a", "customer:unknown", "invoice:A", {}]:
            self.assertFalse(self.post([dict(customer, received_parent=value)])["ready"])
        duplicate = [dict(item, received_order=1) for item in (sale, pay)]
        self.assertFalse(self.post(duplicate)["ready"])
        legacy = [dict(customer, received_parent=[]), *duplicate]
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            for row in legacy:
                db.execute("UPDATE source_revisions SET payload=? WHERE ref=?", (json.dumps(row), row["id"]))
        self.restore()
        group, = self.get()["received_payments"]
        self.assertEqual([item["id"] for item in group["items"]], ["invoice:A", "payment:one"])
        self.assertIn("Repeated received payments report position.", self.get("?ref=invoice:A")["warnings"])

    def test_payment_details_check_each_portion_on_receipt_date_with_optional_reference(self):
        early = dict(date="2024-01-15", cents=400, payment="payment:early")
        same = dict(date=DAY, cents=300)
        sale = invoice("A", "one", 1000, status="paid", invoice_activity=dict(
            payment_details=[same, early, dict(same, payment="payment:second")]))
        rows = [dict(id="customer:one", name="Example"), sale,
                invoice("B", "one", 600, status="paid", invoice_activity=dict(
                    payment_details=[dict(date=early["date"], cents=600)])),
                payment("early", "one", "A", 1000, day=early["date"], allocations=[
                    dict(invoice="invoice:A", cents=400, applied_on=DAY),
                    dict(invoice="invoice:B", cents=600, applied_on=DAY)]),
                payment("second", "one", "A", 300), payment("third", "one", "A", 300)]
        warnings = self.save(rows)["warnings"]
        self.assertNotIn("invoice:A", warnings)
        self.assertNotIn("invoice:B", warnings)

        def check(details):
            return self.post([dict(sale, invoice_activity=dict(payment_details=details))])["warnings"]

        for details in (None, [early, same, same]):
            self.assertNotIn("invoice:A", check(details))
        for details in ([], [early, same], [early, dict(same, cents=250), dict(same, cents=350)],
                        [dict(early, payment="payment:third"), same, same],
                        [early, dict(same, payment="payment:second"), dict(same, payment="payment:second")]):
            self.assertIn("invoice:A", check(details))
        for bad in (False, {}, [None], [dict(same, date="2024-02-31")], [dict(same, cents=True)],
                    [dict(same, cents=0)], [dict(same, payment=[])], [dict(same, payment="invoice:B")]):
            self.assertIn("Check the recorded payment details", check(bad)["invoice:A"][0])

    def test_payment_event_count_checks_each_invoice_even_when_paid_in_full(self):
        sale = invoice("A", "one", 1200, status="paid", invoice_activity=dict(payment_events=2))
        rows = [dict(id="customer:one", name="Example"), sale,
                invoice("B", "one", 800, status="paid", invoice_activity=dict(payment_events=1)),
                payment("shared", "one", "A", 2000, allocations=[
                    dict(invoice="invoice:A", cents=1200), dict(invoice="invoice:B", cents=800)])]
        note = "Payment events recorded: 2. Linked payments: 1. Check the original invoice activity."
        result = self.save(rows)
        self.assertEqual(result["warnings"]["invoice:A"], [note])
        self.assertNotIn("invoice:B", result["warnings"])
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 4})
        self.restore()
        self.assertEqual(self.get("?ref=invoice:A")["warnings"], [note])
        self.assertEqual(self.post(rows, "compare")["warnings"]["invoice:A"], [note])

        def check(count):
            return self.post([dict(sale, invoice_activity=dict(payment_events=count))])["warnings"]

        for count in (1, None):
            self.assertNotIn("invoice:A", check(count))
        self.assertIn("recorded: 0", check(0)["invoice:A"][0])
        for count in (-1, True, "1", 1.5):
            self.assertIn("whole number", check(count)["invoice:A"][0])
        split = dict(rows[-1], cents=1500, allocations=[dict(invoice="invoice:A", cents=700),
                                                       dict(invoice="invoice:B", cents=800)])
        self.assertNotIn("invoice:A", self.post([split, payment("extra", "one", "A", 500)])["warnings"])

    def test_invoice_identity_time_and_later_payment(self):
        customer = dict(id="customer:one", name="Same")
        work = dict(id="time:1", status="billed", invoice="invoice:A", customer="customer:one", date=DAY,
                    minutes=30, rate=6000, cents=3000, description="Build")
        rows = [customer, dict(customer, id="customer:two"), work, dict(work, id="time:2", minutes=90, cents=9000),
                dict(id="time:3", customer="customer:one", status="unbilled", minutes=60, rate=6000, cents=6000,
                     date=DAY, description="Draft"),
                invoice("A", "one", 12000, status="paid", lines=[dict(id="a", time="time:1", cents=3000),
                                                                dict(id="b", time="time:2", cents=9000)]),
                payment("p", "one", "A", 12000), invoice("B", "one", 4500), invoice("C", "two", 4500),
                payment("q", "one", "B", 1500, "2024-02-01")]
        self.save(rows)
        self.save(rows)
        self.assertEqual(self.get("?type=time&status=unbilled")["items"][0]["cents"], 6000)
        self.assertEqual(self.get("?type=invoice&q=Same")["total"], 3)
        self.assertEqual(self.get("?end=" + DAY)["report"]["balances"], {"customer:one": 4500, "customer:two": 4500})
        self.assertEqual(self.get()["report"]["balances"], {"customer:one": 3000, "customer:two": 4500})
        self.assertFalse(self.post([dict(rows[-1], customer="customer:two")])["ready"])
        self.assertFalse(self.post([dict(work, status="unbilled")])["ready"])
        self.assertFalse(self.api("GET", path="/api/invoices")["unbilled"])
        self.assertIn("time:2", self.get("?ref=invoice:A")["related"])
        for ref, expected in [("time:1", 400), ("time:3", 200), ("time:3", 400)]:
            version = self.get("?ref=" + ref)["versions"][0]["version"]
            self.api("POST", dict(ref=ref, version=version), path="/api/history/time", status=expected)
        self.save(rows)
        self.assertEqual([w["cents"] for w in self.api("GET", path="/api/invoices")["unbilled"]], [6000])
        self.assertFalse(self.post([dict(rows[4], invoice="invoice:A", status="billed")])["ready"])

    def collection_history(self):
        rows = [account("cash", "bank"), account("work", "income"), account("clearing", "asset"),
                dict(id="customer:a", name="Studio"),
                invoice("A", "a", 4000, status="deposited", delivery="unknown", terms="Net 8"),
                payment("p", "a", "A", 4000, entry="entry:collect", deposit="deposit:d", method="unknown"),
                entry("collect", "clearing", "work", 4000, kind="payment", party="customer:a"),
                dict(id="deposit:d", date="2024-02-01", bank="bank:d", status="cleared", cents=4000),
                entry("settle", "cash", "clearing", 4000, "2024-02-01", kind="deposit"),
                dict(id="bank:d", date="2024-02-01", account="account:cash", status="matched",
                     entry="entry:settle", cents=4000),
                dict(id="activity:1", links=["deposit:d"], date="2024-02-01", time="2024-02-01T11:30:00Z",
                     actor="System", action="recorded deposit", changes={"status": "cleared"})]
        return rows

    def deleted_history(self):
        owner = dict(id="deleted_entry:old", kind="Expense", date=DAY, cents=2500,
                     deleted_on="2024-02-12", audit_event_count=3)
        events = [dict(id="activity:" + name, audit_entry=owner["id"], action=action, source_order=i,
                       actor="Reviewer", date=owner["deleted_on"], time="2024-02-12T11:00:00-08:00")
                  for i, (name, action) in enumerate([("a", "Deleted"), ("b", "Edited"), ("z", "Added")], 1)]
        return owner, events

    def test_deleted_transfer_history_compares_last_amount_after_void_and_restore(self):
        owner, events = self.deleted_history()
        owner["kind"] = "Transfer"
        events[0]["changes"] = {"deletion_only": True}
        events[1].update(action="Voided", changes={"effective_date": DAY, "amount_cents": [2500, 0]})
        events[2]["changes"] = {"effective_date": DAY, "amount_cents": [2500]}
        rows = [owner, *reversed(events)]
        expected = ["Transfer amount differs from the latest linked history."]
        self.save([account("bank", "bank")])
        before = self.get()["report"]
        self.assertEqual(self.save(rows)["warnings"], {owner["id"]: expected})
        self.restore()
        check = self.post([account("bank", "bank"), *rows], "compare")
        self.assertFalse(check["agrees"])
        self.assertFalse(check["differences"])
        self.assertEqual(self.get("?ref=" + owner["id"])["warnings"], expected)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": 4})
        self.save([dict(owner, cents=0)], changed=True)
        detail = self.get("?ref=" + owner["id"])
        self.assertFalse(detail["warnings"])
        self.assertEqual(detail["versions"][1]["record"], owner)
        self.assertEqual(self.get()["report"], before)

    def test_transfer_history_checks_effective_date_and_amount_across_batches(self):
        owner = entry("move", "B", "A", 2500, kind="Transfer", audit_event_count=1)
        self.save([account("A", "bank"), account("B", "bank"), owner])
        event = dict(id="activity:move", audit_entry=owner["id"], date="2024-02-01", actor="Owner",
                     action="Added", time="2024-02-01T09:00:00-08:00", source_order=1,
                     changes={"effective_date": "2024-01-30", "amount_cents": 2600})
        expected = ["Transfer date differs from the latest linked history.",
                    "Transfer amount differs from the latest linked history."]
        self.assertEqual(self.save([event])["warnings"], {owner["id"]: expected})
        self.assertEqual(self.get("?ref=" + owner["id"])["warnings"], expected)
        self.save([dict(event, changes={"effective_date": DAY, "amount_cents": [2500]})], changed=True)
        self.assertFalse(self.get("?ref=" + owner["id"])["warnings"])

    def test_transfer_history_reads_original_us_summary_without_changing_it(self):
        owner, events = self.deleted_history()
        owner.update(kind="Transfer", cents=123456)
        events[0]["changes"] = {"deletion_only": True}
        fields = {"Type:": "Transfer", "Date:": "01/31/2024", "Amount:": "1,234.56"}
        events[1]["changes"] = {"source_fields": fields}
        self.assertFalse(self.save([owner, *events])["warnings"])
        changed = dict(owner, date="2024-01-30", cents=123455)
        self.assertEqual(len(self.post([changed])["warnings"][owner["id"]]), 2)
        self.assertEqual(self.get("?ref=activity:b")["versions"][0]["record"], events[1])
        for text in ("1,23.45", "12,34", "1.234,56", "unknown", False):
            alternate = dict(events[1], changes={"source_fields": {**fields, "Amount:": text}})
            self.assertFalse(self.post([alternate])["warnings"])

    def test_transfer_history_uses_source_positions_and_skips_uncertain_details(self):
        owner, events = self.deleted_history()
        owner["kind"] = "Transfer"
        events[0].update(source_order=2, changes={"deletion_only": True})
        events[1].update(source_order=1, changes={"effective_date": DAY, "amount_cents": [2000, 2500]})
        events[2]["changes"] = {"effective_date": "2024-01-01", "amount_cents": 2000}
        self.assertFalse(self.post([owner, *events])["warnings"])
        for changes in (None, "unknown", {}, {"amount_cents": []}, {"amount_cents": True},
                        {"effective_date": "unknown", "amount_cents": [None, 0]}):
            latest = dict(events[1], changes=changes)
            self.assertFalse(self.post([owner, events[0], latest, events[2]])["warnings"])
        events[1]["changes"] = {"amount_cents": 2000}
        self.assertIn("Transfer amount", str(self.post([owner, *events])["warnings"]))
        events[1]["source_order"] = 2
        warnings = self.post([owner, *events])["warnings"][owner["id"]]
        self.assertEqual(len(warnings), 1)
        self.assertIn("positions", warnings[0])

    def test_deleted_entry_restores_its_history_without_recreating_postings(self):
        owner, events = self.deleted_history()
        live = [account("bank", "bank"), account("card", "card"),
                entry("paid", "card", "bank", 2500, kind="Credit Card Payment")]
        self.save(live)
        before = self.get()["report"]
        records = [owner, *reversed(events)]
        self.assertFalse(self.save(records)["warnings"])
        self.restore()
        self.assertEqual(self.save(records)["counts"], {"unchanged": 4})
        self.assertTrue(self.post(live + records, "compare")["agrees"])
        result = self.get("?type=deleted_entry&status=deleted")
        self.assertEqual(result["report"], before)
        self.assertEqual([item["id"] for item in result["items"]], [owner["id"]])
        detail = self.get("?ref=deleted_entry:old")
        self.assertEqual(detail["versions"][0]["record"], owner)
        self.assertEqual(detail["related"], [e["id"] for e in events])
        self.assertEqual(self.get("?ref=activity:a")["related"], [owner["id"]])
        altered = self.post(live + [owner, events[0], dict(events[1], changes={"date": DAY}), events[2]], "compare")
        self.assertFalse(altered["agrees"])
        self.assertFalse(altered["differences"])
        self.assertEqual(altered["counts"]["changed"], 1)
        with closing(sqlite3.connect(self.server.db_path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM journal").fetchone())

    def test_same_minute_edit_can_appear_above_the_deletion(self):
        owner, events = self.deleted_history()
        events[0]["source_order"] = 2
        events[1]["source_order"] = 1
        self.assertFalse(self.save([owner, *events])["warnings"])
        self.restore()
        self.assertEqual(self.get("?ref=deleted_entry:old")["related"], ["activity:b", "activity:a", "activity:z"])
        duplicate = self.post([dict(events[1], action="Deleted")])
        self.assertIn("deletion", " ".join(duplicate["warnings"][owner["id"]]))

    def test_deleted_history_checks_missing_events_and_the_visible_endpoints(self):
        owner, events = self.deleted_history()
        partial = [dict(owner, audit_event_count=2), *events[:2]]
        self.assertIn("addition", " ".join(self.save(partial)["warnings"][owner["id"]]))
        self.restore()
        self.assertFalse(self.post(partial, "compare")["agrees"])
        self.assertIn("addition", " ".join(self.get("?ref=deleted_entry:old")["warnings"]))
        for changes, message in [
            ([owner], "expects 3"),
            ([dict(owner, audit_event_count=None)], "count"),
            ([dict(events[1], source_order=1)], "positions"),
            ([dict(events[0], action="Edited")], "deletion"),
            ([dict(partial[0], deleted_on=DAY)], "deletion"),
        ]:
            with self.subTest(message=message):
                self.assertIn(message, " ".join(self.post(changes)["warnings"][owner["id"]]))
        self.assertFalse(self.save([owner, events[2]], changed=True)["warnings"])

    def test_deleted_history_rejects_postings_and_conflicting_entry_identities(self):
        owner, events = self.deleted_history()
        active = entry("old", "tools", "cash", 2500)
        self.save([account("tools", "expense"), account("cash", "bank")])
        for bad in (dict(owner, postings=[]), dict(owner, status="active"), dict(owner, deleted_on="bad"),
                    dict(owner, cents=True), dict(owner, kind=""), dict(active, status=" DELETED ")):
            with self.subTest(bad=bad):
                self.assertFalse(self.post([bad])["ready"])
        self.assertFalse(self.post([owner, active])["ready"])
        other = entry("other", "tools", "cash", 2500)
        self.assertFalse(self.post([owner, other, dict(events[0], links=["entry:other"])])["ready"])
        self.assertFalse(self.post([owner, dict(events[0], audit_payment="payment:x")])["ready"])
        self.save([owner, *events])
        self.assertFalse(self.post([active])["ready"])
        self.assertTrue(self.post([entry("new", "tools", "cash", 2500)])["ready"])

    def test_previously_saved_deleted_label_stays_readable_with_report_warning(self):
        import json
        item = entry("old", "tools", "cash", 2500)
        self.save([account("tools", "expense"), account("cash", "bank"), item])
        original = self.get()["report"]["accounts"]
        legacy = dict(item, status="Deleted")
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("UPDATE source_revisions SET payload=? WHERE ref=?", (json.dumps(legacy), item["id"]))
        self.restore()
        data = self.get()
        self.assertEqual(data["report"]["accounts"], original)
        self.assertIn("deleted", data["report"]["review"]["entry:old"].lower())
        self.assertIn("entry:old", data["warnings"])
        self.assertFalse(self.post([legacy])["ready"])
        self.assertEqual(self.get("?ref=entry:old")["versions"][0]["record"], legacy)
        self.save([account("other", "bank")])

    def test_entry_history_requires_its_own_events_even_when_copies_match(self):
        buy = entry("x", "tools", "cash", 900, audit_event_count=1)
        rows = [account("tools", "expense"), account("cash", "bank"), buy,
                entry("y", "tools", "cash", 900, audit_event_count=0),
                dict(id="activity:related", action="Other", links=["entry:x"], source_order=1,
                     actor="Example", date=DAY, time=DAY + "T09:00:00Z")]
        note = "Entry history expects 1 event and has 0. Check all original pages."
        self.assertEqual(self.save(rows)["warnings"], {"entry:x": [note]})
        self.restore()
        self.assertEqual(self.get("?ref=entry:x")["warnings"], [note])
        self.assertFalse(self.post(rows, "compare")["agrees"])
        added = dict(id="activity:add", action="Added", audit_entry="entry:x", source_order=1,
                     actor="Example", date=DAY, time=DAY + "T08:30:00Z")
        wrong = dict(added, audit_entry="entry:y")
        self.assertEqual(set(self.post([wrong])["warnings"]), {"entry:x", "entry:y"})
        for patch in (dict(audit_entry="entry:missing"), dict(audit_entry="account:cash"),
                      dict(links=["entry:y"]), dict(status="unavailable")):
            self.assertFalse(self.post([dict(added, **patch)])["ready"])
        gap = dict(id="activity:gap", status="unavailable", date=DAY, start=DAY, audit_entry="entry:x")
        self.assertFalse(self.post([gap])["ready"])
        duplicate = dict(added, id="activity:edit", action="Edited")
        repeated = self.post([dict(buy, audit_event_count=2), added, duplicate])
        self.assertIn("positions", repeated["warnings"]["entry:x"][0])
        self.assertFalse(self.save([added])["warnings"])
        self.restore()
        self.assertIn("entry:x", self.get("?ref=activity:add")["related"])
        self.assertIn("activity:add", self.get("?ref=entry:x")["related"])
        self.assertTrue(self.post(rows + [added], "compare")["agrees"])

    def test_payment_history_compares_positions_against_independent_count(self):
        rows = self.collection_history()
        receipt = next(row for row in rows if row["id"] == "payment:p")
        receipt["audit_event_count"] = 3
        event = dict(actor="Example", action="Edited", date=DAY, time=DAY + "T12:00:00Z")
        rows.append(dict(event, id="activity:other", links=["payment:p"]))
        events = [dict(event, id="activity:" + k, source_order=i, audit_payment="payment:p")
                  for i, k in enumerate(("z", "m", "a"), 1)]
        rows.extend(events[:2])
        note = "Payment history expects 3 events and has 2. Check all original pages."
        self.assertEqual(self.save(rows)["warnings"], {"payment:p": [note]})
        self.assertFalse(self.post(rows, "compare")["agrees"])
        self.restore()
        self.assertEqual(self.get("?ref=payment:p")["warnings"], [note])
        self.assertIn("payment:p", self.get("?ref=activity:z")["related"])

        for position in (2, 4, None):
            last = dict(events[-1], source_order=position)
            if position is None:
                del last["source_order"]
            self.assertIn("positions", self.post([last])["warnings"]["payment:p"][0])
        for count in (-1, True, "3", 1.5):
            plan = self.post([dict(receipt, audit_event_count=count)])
            self.assertIn("whole number", plan["warnings"]["payment:p"][0])
        for count in (2, None):
            self.assertFalse(self.post([dict(receipt, audit_event_count=count)])["warnings"])
        self.assertIn("payment:p", self.post([dict(receipt, audit_event_count=0)])["warnings"])
        for patch in (dict(audit_payment="invoice:A"), dict(audit_payment="payment:missing"),
                      dict(links=["payment:other"]), dict(status="unavailable"), dict(audit_entry="entry:collect")):
            self.assertFalse(self.post([dict(events[-1], **patch)])["ready"])
        self.assertFalse(self.save(events[2:])["warnings"])
        complete = rows + events[2:]
        self.assertEqual(self.save(complete)["counts"], {"unchanged": len(complete)})
        self.assertTrue(self.post(complete, "compare")["agrees"])

    def test_identical_copies_disagree_when_original_payment_reference_differs(self):
        rows = self.collection_history()
        detail = dict(date=DAY, cents=4000, payment="payment:other")
        rows[4]["invoice_activity"] = dict(payment_events=1, payment_details=[detail])
        self.save(rows)
        mismatch = self.post(rows, "compare")
        self.assertEqual(set(mismatch["warnings"]), {"invoice:A"})
        self.assertFalse(mismatch["differences"])
        self.assertFalse(mismatch["agrees"])
        self.assertNotIn("payment:other", self.get("?ref=invoice:A")["related"])
        detail["payment"] = "payment:p"
        self.save(rows, changed=True)
        self.restore()
        self.assertTrue(self.post(rows, "compare")["agrees"])

    def test_invoice_collection_deposit_and_activity_chain(self):
        rows = self.collection_history()
        self.save(rows)
        self.assertTrue(self.post(rows, "compare")["agrees"])
        self.assertIn("payment:p", self.get("?ref=invoice:A")["related"])
        self.assertIn("deposit:d", self.get("?ref=payment:p")["related"])
        self.assertEqual(self.get("?start=2024-02-01")["report"]["totals"]["income"], 0)
        self.assertEqual(self.get("?end=" + DAY)["report"]["totals"]["income"], 4000)
        self.assertFalse(self.post([dict(rows[7], cents=3900)])["ready"])

    def test_same_total_wrong_customer_and_missing_file(self):
        rows = [dict(id="customer:a", name="A"), dict(id="customer:b", name="B"),
                invoice("1", "a", 7500), invoice("2", "b", 2500)]
        self.save(rows)
        swapped = rows[:2] + [dict(rows[2], customer="customer:b"), dict(rows[3], customer="customer:a")]
        result = self.post(swapped, "compare")
        self.assertFalse(result["agrees"])
        self.assertEqual(len([d for d in result["differences"] if d["field"].startswith("customer:")]), 2)
        pending = dict(id="receipt:lost", date=DAY, status="pending", filename="missing.pdf")
        self.assertIn("Original file unavailable.", self.save([pending])["warnings"]["receipt:lost"])
        self.assertFalse(self.post(rows + [pending], "compare")["agrees"])
