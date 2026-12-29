from copy import deepcopy

from test_history import DAY, HistoryCase, account, entry, invoice, payment


def sale(day=DAY, status="open"):
    return [account("bank", "bank"), account("ar", "asset"), account("work", "income"),
            account("held", "income"), dict(id="customer:a", name="Example"),
            invoice("A", "a", 4000, entry="entry:bill", date=day, due="2024-03-31", status=status),
            entry("bill", "ar", "work", 4000, day, kind="Invoice", party="customer:a")]


def receipt(ref, day, cents, credit="ar", **fields):
    return [payment(ref, "a", "A", cents, day, entry="entry:" + ref, **fields),
            entry(ref, "bank", credit, cents, day, party="customer:a", kind="Payment")]


def accounts(report):
    return {row["id"].split(":")[1]: row for row in report["accounts"]}


class CashHistoryTests(HistoryCase):
    def report(self, start="2023-01-01", end="2025-01-31"):
        result = self.get("?start=" + start + "&end=" + end)["report"]
        self.assertEqual(result["totals"]["debits"], result["totals"]["credits"])
        for a in result["accounts"]:
            self.assertEqual(a["opening"] + a["debit"] - a["credit"] + a["carry"], a["ending"])
        return result

    def test_cash_activity_shows_both_dates_for_one_payment_after_restore(self):
        part = dict(invoice="invoice:A", cents=4000, applied_on="2024-03-12", unapplied="account:held")
        rows = sale("2024-03-12", "paid") + receipt("p", "2024-03-03", 4000, allocations=[part])
        self.save(rows)
        self.restore()
        credit = dict(date="2024-03-03", entry="entry:p", cents=-4000, balance=-4000, carry=False)
        debit = dict(date="2024-03-12", entry="entry:p", cents=4000, balance=0, carry=False)
        held = accounts(self.report("2024-03-01", "2024-03-31"))["held"]
        self.assertEqual(held["activity"], [credit, debit])
        self.assertEqual((held["debit"], held["credit"], held["ending"]), (4000, 4000, 0))
        self.assertEqual(accounts(self.report(end="2024-03-11"))["held"]["activity"], [credit])
        later = accounts(self.report("2024-03-12", "2024-03-12"))["held"]
        self.assertEqual(later["opening"], -4000)
        self.assertEqual(later["activity"], [debit])
        self.assertEqual(self.get("?ref=entry:p")["versions"][0]["record"], rows[-1])

    def test_cash_activity_keeps_repeated_account_lines_in_posting_order(self):
        split = entry("buy", "cost", "bank", 2100)
        split["postings"][:1] = [dict(account="account:cost", cents=c) for c in (1000, 1100)]
        self.save([account("bank", "bank"), account("cost", "expense"), split])
        lines = accounts(self.report())["cost"]["activity"]
        self.assertEqual([(r["entry"], r["cents"], r["balance"]) for r in lines],
                         [("entry:buy", 1000, 1000), ("entry:buy", 1100, 2100)])

    def test_zero_transfer_keeps_the_reference_and_balance_in_each_account(self):
        self.save([account("bank", "bank"), account("reserve", "bank"), account("work", "income"),
                   entry("sale", "bank", "work", 1700, "2024-01-30"),
                   entry("zero", "bank", "reserve", 0, kind="Transfer")])
        result = accounts(self.report(DAY, DAY))
        for name, balance in (("bank", 1700), ("reserve", 0)):
            self.assertEqual(result[name]["activity"], [
                dict(date=DAY, entry="entry:zero", cents=0, balance=balance, carry=False)])
            self.assertEqual((result[name]["debit"], result[name]["credit"]), (0, 0))

    def test_receipt_date_and_outstanding_aging_are_independent(self):
        rows = sale("2024-01-30", "paid") + receipt("p", "2024-02-04", 4000)
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        jan = self.report(end=DAY)
        self.assertEqual(jan["balances"], {"customer:a": 4000})
        self.assertEqual((jan["totals"]["assets"], jan["totals"]["income"]), (0, 0))
        feb = self.report(start="2024-02-01")
        self.assertEqual((feb["totals"]["income"], feb["totals"]["assets"]), (4000, 4000))
        self.assertFalse(feb["aging"] or feb["review"])
        self.assertEqual(accounts(feb)["work"]["entries"], ["entry:p"])
        for row in (rows[6], rows[-1]):
            self.assertEqual(self.get("?ref=" + row["id"])["versions"][0]["record"], row)
        self.assertIn("invoice:A", self.get("?ref=entry:bill")["related"])

    def test_outstanding_then_partial_over_year_with_existing_cash_posting(self):
        rows = sale("2023-12-15", "partial")
        self.save(rows)
        self.assertEqual(self.report()["totals"]["profit"], 0)
        self.save(receipt("p", "2023-12-29", 1000))
        self.save(receipt("q", DAY, 2000, credit="work"))
        prior = self.report(end="2023-12-31")
        self.assertEqual(prior["totals"]["profit"], 1000)
        self.assertEqual(prior["aging"][0]["cents"], 3000)
        current = self.report(start="2024-01-01")
        self.assertEqual(current["totals"]["income"], 2000)
        self.assertEqual(current["aging"][0]["cents"], 1000)
        self.assertEqual(accounts(current)["work"]["ending"], -3000)

    def test_unsupported_links_cannot_create_cash(self):
        rows = sale() + receipt("p", DAY, 4000)
        for i, change in [(5, dict(entry="entry:missing")), (6, dict(party=None)), (6, dict(date="2024-02-01")),
                          (6, dict(kind="Payment")), (8, dict(kind="Invoice")),
                          (7, dict(entry="entry:bill")), (8, dict(party=None))]:
            bad = deepcopy(rows)
            bad[i].update(change)
            self.assertFalse(self.post(bad)["ready"])
        self.assertFalse(self.post(rows + [dict(rows[5], id="invoice:other")])["ready"])
        del rows[5]["entry"]
        self.save(rows)
        report = self.report()
        self.assertEqual(set(report["review"]), {"entry:bill", "payment:p"})
        self.assertEqual(report["totals"]["income"], 0)
        self.assertFalse(self.post(rows, "compare")["agrees"])

    def test_aging_preserves_originals_when_partial_balances_match(self):
        def example(extra):
            rows = sale("2024-03-09" if extra else "2024-03-10", "partial")
            rows[5].update(reference="INV-90" if extra else "INV-42", cents=4000 + extra)
            rows[5]["lines"][0]["cents"] += extra
            rows[6] = entry("bill", "ar", "work", 4000 + extra, rows[5]["date"], kind="Invoice", party="customer:a")
            part = dict(invoice="invoice:A", cents=1500 + extra, applied_on="2024-03-12", unapplied="account:held")
            return rows + receipt("early", "2024-03-03", 2500 + extra, allocations=[part], reference="CHK-3",
                                  unallocated=dict(income="account:held", cents=1000))

        rows = example(0)
        self.save(rows)
        self.restore()
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        report = self.report("2024-03-13", "2024-03-13")
        self.assertEqual(report["balances"], {"customer:a": 1500})
        self.assertEqual(report["aging"], [
            dict(id="invoice:A", customer="customer:a", customer_name="Example", date="2024-03-10",
                 reference="INV-42", due="2024-03-31", group="Current", cents=2500, original_cents=4000),
            dict(id="payment:early", customer="customer:a", customer_name="Example", date="2024-03-03",
                 reference="CHK-3", due="2024-03-03", group="1–30", cents=-1000, original_cents=-2500)])
        comparison = self.post(example(1500), "compare?start=2024-03-13&end=2024-03-13")
        changes = {d["field"].split(" · ")[-1]: (d["stored"], d["expected"])
                   for d in comparison["differences"] if d["field"].startswith("invoice:A · ")}
        self.assertEqual(changes, {"transaction date": ("2024-03-10", "2024-03-09"),
                                   "reference": ("INV-42", "INV-90"), "original cents": (4000, 5500)})
        self.assertEqual(self.report("2024-03-13", "2024-03-13"), report)

    def test_customer_receipt_before_partial_application_and_unchanged_profit(self):
        part = dict(invoice="invoice:A", cents=1500, applied_on="2024-03-12", unapplied="account:held")
        rows = sale("2024-03-10", "partial") + receipt("p", "2024-03-03", 2500, allocations=[part],
                                                     unallocated=dict(income="account:held", cents=1000))
        self.save(rows)
        self.restore()
        early = self.report(end="2024-03-08")
        self.assertEqual(early["totals"]["profit"], 2500)
        self.assertEqual(early["aging"], [dict(id="payment:p", customer="customer:a", due="2024-03-03",
                                                group="1–30", cents=-2500, original_cents=-2500,
                                                customer_name="Example", date="2024-03-03", reference=None)])
        self.assertEqual(early["balances"], {"customer:a": -2500})
        self.assertEqual(accounts(early)["held"]["ending"], -2500)
        self.assertEqual(self.report(end="2024-03-10")["aging"][0]["cents"], 4000)
        later = self.report(start="2024-03-12")
        self.assertEqual(later["totals"]["profit"], 0)
        self.assertEqual([(a["id"], a["cents"]) for a in later["aging"]],
                         [("invoice:A", 2500), ("payment:p", -1000)])
        self.assertEqual(later["balances"], {"customer:a": 1500})
        self.assertEqual(accounts(later)["held"]["ending"], -1000)
        self.assertEqual(accounts(later)["work"]["ending"], -1500)
        self.assertEqual(later["allocations"][0]["received"], "2024-03-03")
        self.assertEqual(self.report()["totals"]["income"], 2500)
        part["applied_on"] = "2024-03-11"
        changes = self.post(rows, "compare?end=2024-03-31")["differences"]
        self.assertTrue(any(d["field"].endswith("applied") for d in changes))
        part["applied_on"] = "2024-03-09"
        self.assertFalse(self.post(rows)["ready"])
        part.pop("applied_on")
        self.assertIn("payment:p", self.post(rows)["warnings"])
        self.assertTrue(any("held" in w for w in self.post(rows)["warnings"]["payment:p"]))

    def test_credit_ages_from_receipt_until_verified_application_across_months(self):
        part = dict(invoice="invoice:A", cents=4000, applied_on="2024-03-04", unapplied="account:held")
        rows = sale("2024-03-01", "paid") + receipt("advance", DAY, 4000, allocations=[part])
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        self.restore()
        self.assertFalse(self.report(end="2024-01-30")["aging"])
        for start, end, group in [(DAY, DAY, "Current"), ("2024-02-01", "2024-02-29", "1–30"),
                                  ("2024-03-01", "2024-03-03", "31–60")]:
            result = self.report(start, end)
            credits = [r for r in result["aging"] if r["id"] == "payment:advance"]
            self.assertEqual(credits, [dict(id="payment:advance", customer="customer:a", due=DAY,
                                                  group=group, cents=-4000, original_cents=-4000,
                                                  customer_name="Example", date=DAY, reference=None)])
            self.assertEqual(result["balances"], {"customer:a": 0 if end >= "2024-03-01" else -4000})
            self.assertEqual(result["totals"]["profit"], 4000 if start == DAY else 0)
        settled = self.report(start="2024-03-04")
        self.assertFalse(settled["aging"] or settled["balances"] or settled["totals"]["profit"])
        self.assertIn("invoice:A", self.get("?ref=payment:advance")["related"])
        rows[7]["allocations"][0]["applied_on"] = "2024-03-03"
        differences = self.post(rows, "compare?end=2024-03-03")["differences"]
        self.assertTrue(any(d["field"].startswith("payment:advance · customer:a") for d in differences))

    def test_age_only_the_pending_portion_and_keep_customers_separate(self):
        rows = sale(DAY, "paid")
        rows += [dict(rows[5], id="invoice:B", reference="B", entry="entry:B",
                      status="partial", date="2024-02-12"),
                 dict(rows[6], id="entry:B", date="2024-02-12")]
        rows += receipt("split", DAY, 5500, allocations=[
            dict(invoice="invoice:A", cents=4000),
            dict(invoice="invoice:B", cents=1500, applied_on="2024-02-12", unapplied="account:held")])
        rows += [dict(id="customer:b", name="Example"),
                 invoice("C", "b", 1500, due="2024-02-10")]
        self.save(rows)
        self.restore()
        early = self.report(end="2024-02-04")
        self.assertEqual(early["balances"], {"customer:a": -1500, "customer:b": 1500})
        self.assertEqual({r["id"]: r["cents"] for r in early["aging"]},
                         {"invoice:C": 1500, "payment:split": -1500})
        self.assertEqual(self.report(end="2024-02-12")["balances"], {"customer:a": 2500, "customer:b": 1500})

    def test_missing_credit_evidence_is_flagged_without_guessing(self):
        part = dict(invoice="invoice:A", cents=2500, unapplied="account:held")
        rows = sale("2024-03-10", "partial") + receipt("p", DAY, 2500, allocations=[part])
        self.save(rows)
        for missing in ("application date", "posting", "unapplied category"):
            with self.subTest(missing=missing):
                changed = deepcopy(rows)
                if missing != "application date":
                    changed[7]["allocations"][0]["applied_on"] = "2024-03-15"
                if missing == "posting":
                    del changed[7]["entry"]
                if missing == "unapplied category":
                    del changed[7]["allocations"][0]["unapplied"]
                self.save(changed, changed=missing != "application date")
                result = self.report(end="2024-02-28")
                self.assertFalse(result["aging"] or result["balances"])
                self.assertIn("credit", result["review"]["payment:p"].lower())

    def income_detail(self):
        rows = sale("2024-01-30", "paid") + receipt("p", "2024-02-04", 4000)
        rows[5]["cash_adjustments"] = [dict(id="shift", date="2024-01-30", income="account:work",
                                             unapplied="account:held", cents=750, reversed_by="payment:p")]
        first = dict(date="2024-01-30", document="invoice:A", entry="entry:bill", cents=-750, balance=-750)
        repeats = [dict(date="2024-02-04", document="invoice:A", entry="entry:p", split="account:work",
                        cents=250, balance=n, description="Repeat", number="A", name="Example")
                   for n in (-500, -250, 0)]
        return rows, dict(id="cash_detail:held", account="account:held", start="2024-01-01", date="2024-02-29",
                          row_count=4, total=0, rows=[first] + repeats)

    def test_cash_detail_keeps_repeated_lines_and_links_without_posting_twice(self):
        rows, detail = self.income_detail()
        self.save(rows)
        before = self.report()
        self.assertNotIn(detail["id"], self.save([detail])["warnings"])
        self.restore()
        self.assertEqual(self.save([detail] + rows[::-1])["counts"], {"unchanged": 10})
        item = self.get("?ref=cash_detail:held")
        self.assertEqual(item["versions"][0]["record"], detail)
        self.assertCountEqual(item["related"], ["account:held", "account:work", "invoice:A", "entry:bill", "entry:p"])
        self.assertIn(detail["id"], self.get("?ref=invoice:A")["related"])
        after = self.report()
        held = accounts(after)["held"]
        self.assertEqual(held.pop("cash_details"), [dict(id=detail["id"], start=detail["start"],
                                                         date=detail["date"], row_count=4)])
        self.assertEqual(before, after)
        self.assertNotIn("cash_details", accounts(self.report(start="2024-03-01"))["held"])
        self.assertEqual(self.get("?type=cash_detail")["counts"], {"observed": 1})

    def test_cash_detail_warns_when_net_is_unchanged_but_movements_differ(self):
        rows, detail = self.income_detail()
        self.save(rows + [detail])
        changed = deepcopy(detail)
        changed["rows"][0].update(cents=-800, balance=-800)
        changed["rows"][1]["cents"] = 300
        result = self.post(rows + [changed], "compare")
        self.assertFalse(result["agrees"])
        self.assertFalse(result["differences"])
        self.assertIn("dated amounts", result["warnings"][detail["id"]][0])
        self.assertEqual(self.get("?ref=cash_detail:held")["versions"][0]["record"], detail)
        missing = dict(detail, rows=detail["rows"][:1], total=-750, row_count=1)
        self.assertIn(detail["id"], self.post([missing])["warnings"])
        self.assertNotIn(detail["id"], self.post([dict(missing, date=DAY)])["warnings"])

    def test_cash_detail_checks_window_count_running_balance_and_document_ownership(self):
        rows, detail = self.income_detail()
        self.save(rows)
        for change in (dict(row_count=3), dict(total=1), dict(total=False), dict(start=DAY),
                       dict(date="2023-12-31"), dict(account="account:ar"), dict(rows=[])):
            self.assertFalse(self.post([dict(detail, **change)])["ready"])
        for patch in (dict(date=DAY), dict(cents=True), dict(balance=-501), dict(split="invoice:A"),
                      dict(entry="entry:absent"), dict(document="customer:a"), dict(description=[])):
            bad = deepcopy(detail)
            bad["rows"][1].update(patch)
            self.assertFalse(self.post([bad])["ready"])
        other = invoice("other", "a", 4000)
        bad = deepcopy(detail)
        bad["rows"][1]["document"] = other["id"]
        self.assertFalse(self.post([other, bad])["ready"])

    def test_invoice_adjustment_and_verified_reversal_survive_restore(self):
        rows = sale("2024-01-30", "paid") + receipt("p", "2024-02-04", 4000)
        adjustment = dict(id="cash-row", date=rows[5]["date"], income="account:work",
                          unapplied="account:held", cents=750)
        rows[5]["cash_adjustments"] = [adjustment]
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        jan = self.report(end=DAY)
        self.assertEqual(jan["balances"]["customer:a"], 4000)
        self.assertEqual((jan["totals"]["profit"], jan["totals"]["assets"]), (0, 0))
        self.assertEqual(accounts(jan)["work"]["credit"], 750)
        self.assertEqual(accounts(jan)["held"]["debit"], 750)
        self.assertEqual(accounts(jan)["work"]["entries"], ["entry:bill"])
        after = self.report()
        self.assertEqual((accounts(after)["work"]["ending"], accounts(after)["held"]["ending"]), (-4750, 750))
        self.assertEqual(after["totals"]["profit"], 4000)
        adjustment["reversed_by"] = "payment:p"
        changes = self.post(rows, "compare")["differences"]
        self.assertTrue(any(d["field"].endswith("reversed_on") for d in changes))
        self.save(rows, changed=True)
        self.restore()
        self.assertIsNone(self.report(end=DAY)["adjustments"][0]["reversed_on"])
        feb = self.report(start="2024-02-01")
        self.assertEqual(feb["adjustments"][0]["reversed_on"], "2024-02-04")
        self.assertEqual(accounts(feb)["work"]["credit"], 3250)
        self.assertEqual(accounts(feb)["work"]["debit"], 0)
        self.assertEqual(accounts(feb)["held"]["credit"], 750)
        self.assertEqual(accounts(feb)["held"]["ending"], 0)
        self.assertEqual(feb["totals"]["profit"], 4000)
        self.assertFalse(feb["aging"])
        for row in (rows[6], rows[-1]):
            self.assertEqual(self.get("?ref=" + row["id"])["versions"][0]["record"], row)

    def test_reject_duplicate_or_unsubstantiated_income_adjustments(self):
        rows = sale(status="partial") + receipt("p", "2024-02-04", 500)
        change = dict(id="cash-row", date=DAY, income="account:work", unapplied="account:held", cents=750)
        rows[5]["cash_adjustments"] = [change]
        for wrong in [dict(date="2024-02-01"), dict(cents=True), dict(cents=0), dict(cents=4001),
                      dict(unapplied="account:bank"), dict(unapplied="account:work"), dict(income="account:held"),
                      dict(reversed_by="payment:other"), dict(reversed_by="payment:p")]:
            bad = deepcopy(rows)
            bad[5]["cash_adjustments"][0].update(wrong)
            self.assertFalse(self.post(bad)["ready"])
        self.assertFalse(self.post(rows + [dict(rows[5], id="invoice:duplicate")])["ready"])
        rows[5]["cash_adjustments"].append(dict(change, id="copy"))
        self.assertFalse(self.post(rows)["ready"])
        rows[5]["cash_adjustments"].pop()
        delayed = deepcopy(rows)
        delayed[5]["cash_adjustments"][0].update(reversed_by="payment:p", cents=500)
        delayed[7]["allocations"][0].update(applied_on="2024-02-06")
        self.assertFalse(self.post(delayed)["ready"])
        rows[7]["allocations"][0].update(unapplied="account:held", applied_on="2024-02-06")
        self.assertFalse(self.post(rows)["ready"])

    def test_partial_split_needs_source_categories(self):
        rows = sale(status="partial") + receipt("p", DAY, 1000) + [account("goods", "income")]
        rows[6]["postings"][1]["cents"] = -3000
        rows[6]["postings"].append(dict(account="account:goods", cents=-1000))
        self.save(rows)
        self.assertIn("payment:p", self.report()["review"])
        self.assertEqual(self.report()["totals"]["profit"], 0)
        part = rows[7]["allocations"][0]
        part["categories"] = [dict(income="account:goods", cents=1000)]
        self.save(rows, changed=True)
        self.assertEqual(accounts(self.report())["goods"]["credit"], 1000)
        self.assertFalse(self.post(receipt("q", DAY, 1000, allocations=[part]))["ready"])
        part["categories"][0]["income"] = "account:work"
        changes = self.post(rows, "compare")["differences"]
        self.assertTrue(any(r["field"] == "account:goods · ending" for r in changes))
        self.assertFalse(any(r["field"] == "profit" for r in changes))

    def test_retained_earnings_loss_and_non_calendar_start(self):
        starts = ["2023-07-01", "2024-07-01"]
        rows = [account("retained", "equity", year_starts=starts), account("cash", "bank"),
                account("fees", "expense"), account("work", "income"),
                entry("a", "cash", "work", 4000, "2023-06-30"),
                entry("b", "fees", "cash", 5000, "2023-07-01"),
                entry("c", "cash", "work", 600, "2024-07-01")]
        self.save(rows)
        self.restore()
        middle = accounts(self.report("2023-07-01", "2024-06-30"))
        self.assertEqual(middle["retained"]["opening"], -4000)
        self.assertEqual(middle["retained"]["activity"], [])
        self.assertEqual(accounts(self.report())["retained"]["activity"], [
            dict(date=starts[0], entry=None, cents=-4000, balance=-4000, carry=True),
            dict(date=starts[1], entry=None, cents=5000, balance=1000, carry=True)])
        self.assertEqual(middle["work"]["opening"], 0)
        last = self.report("2024-07-01")
        self.assertEqual(accounts(last)["retained"]["opening"], 1000)
        self.assertEqual(accounts(last)["fees"]["opening"], 0)
        self.assertEqual(last["totals"]["profit"], 600)
        self.assertEqual(self.report()["totals"]["profit"], -400)
        self.assertEqual(self.report()["boundaries"][1]["cents"], 5000)
        for bad in [account("second", "equity", year_starts=starts),
                    account("retained", "equity", year_starts=starts * 2),
                    account("retained", "bank", year_starts=starts)]:
            self.assertFalse(self.post([bad])["ready"])

    def test_unmarked_close_cannot_repeat_a_year_boundary(self):
        starts = ["2025-01-01"]
        close = entry("close", "work", "retained", 4000, starts[0], kind="Closing Entry")
        rows = sale(status="paid") + receipt("p", DAY, 4000) + [account("retained", "equity", year_starts=starts), close]
        self.save(rows)
        report = self.report(starts[0])
        self.assertIn("entry:close", report["review"])
        self.assertEqual(accounts(report)["retained"]["ending"], -4000)
        self.assertEqual(report["totals"]["profit"], 0)
        self.save([dict(close, closes_on=starts[0])], changed=True)
        self.assertFalse(self.report(starts[0])["review"])

    def test_unapplied_without_a_sale_and_receipt_without_category_evidence(self):
        rows = sale("2024-03-10") + receipt("p", DAY, 2500, allocations=[],
                                           unallocated=dict(cents=2500, income="account:held"))
        self.save(rows)
        self.assertEqual(accounts(self.report())["held"]["credit"], 2500)
        self.assertEqual(self.report()["aging"][0]["cents"], 4000)
        self.assertEqual(self.report()["balances"], {"customer:a": 1500})
        self.assertEqual(self.report()["aging"][1]["group"], "Over 90")
        self.save(receipt("q", DAY, 500))
        self.assertIn("payment:q", self.report()["review"])
        self.assertEqual(self.report()["totals"]["income"], 2500)
        self.assertEqual(self.report()["aging"][0]["cents"], 4000)

    def test_explicit_closing_entry_is_used_only_once(self):
        start = "2025-01-01"
        close = entry("close", "work", "retained", 4000, "2024-12-31", kind="Closing Entry", closes_on=start)
        rows = sale(status="paid") + receipt("p", DAY, 4000) + [account("retained", "equity", year_starts=[start]), close]
        self.save(rows)
        self.assertEqual(self.save(rows)["counts"], {"unchanged": len(rows)})
        self.restore()
        self.assertEqual(self.report(end="2024-12-31")["totals"]["profit"], 4000)
        current = self.report(start)
        self.assertEqual(current["totals"]["profit"], 0)
        self.assertEqual(accounts(current)["retained"]["opening"], -4000)
        self.assertEqual(accounts(current)["work"]["opening"], 0)
        self.assertEqual(current["boundaries"][0]["entry"], "entry:close")
        self.assertEqual(accounts(self.report())["retained"]["activity"], [
            dict(date=start, entry="entry:close", cents=-4000, balance=-4000, carry=True)])
        self.assertFalse(self.post([dict(close, id="entry:other")])["ready"])
        changed = entry("close", "work", "retained", 3900, close["date"], closes_on=start)
        self.assertFalse(self.post([changed])["ready"])
        self.assertEqual(self.get("?ref=entry:close")["versions"][0]["record"], close)
