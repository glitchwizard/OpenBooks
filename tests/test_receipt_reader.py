import subprocess
import unittest
from unittest.mock import patch

import receipt_reader as reader


class ReceiptReaderTests(unittest.TestCase):
    def test_total_is_not_subtotal_tax_cash_or_change(self):
        text = "Willow Stationery\nMarch 12, 2025\nSubtotal $30.00\nTax $2.00\nTOTAL $32.00\nCash $50\nChange $18"
        self.assertEqual(reader.parse(text), {"vendor": "Willow Stationery", "paid_on": "2025-03-12", "cents": 3200})
        self.assertEqual(reader.parse(text + "\n03/13/2025"), {"vendor": "Willow Stationery", "cents": 3200})

    def test_inapplicable_refund_does_not_hide_the_labeled_total(self):
        self.assertEqual(reader.parse("Total refund N/A\nTOTAL $32.00"), {"cents": 3200})
        for refund in ("$5", "pending", "??", ""):
            with self.subTest(refund=refund):
                self.assertEqual(reader.parse("Total refund " + refund + "\nTOTAL $32.00"), {})

    def test_labels_split_lines_and_repeated_identical_values(self):
        text = "Receipt\nMerchant: María’s Café\nDate: 1/9/2025\n2025-01-09\nGrand Total\n$1,020.03\nAmount paid 1020.03 USD"
        self.assertEqual(reader.parse(text), {"vendor": "María’s Café", "cents": 102003, "paid_on": "2025-01-09"})

    def test_missing_invalid_and_conflicting_values_stay_empty(self):
        for text in ("", "Sales Receipt\nSubtotal 34.00\nTax 3.00\nChange 2.00",
                     "12 Main Street\nDue 04/05/2024\nTotal -$34.00", "Invoice\n2/30/2025\nTotal 3.125",
                     "3/2/24\nAmount paid 0", "Date: 2024-02-31\nTotal 1,23.45",
                     "Vendor: Pine\nVendor: Oak\nGrand total 3\nTotal $4",
                     "Thank you\nTotal 1.01\nTotal ??", "123-555-1234\nTotal 1000000000"):
            with self.subTest(text=text):
                self.assertEqual(reader.parse(text), {})

    @patch("receipt_reader.subprocess.run")
    def test_single_page_read_stays_local_and_bounded(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout=b"Studio\nTotal $12.01\n\f")
        with patch("receipt_reader.shutil.which", return_value="/example"):
            self.assertEqual(reader.suggest(b"document", "pdf"), ({"vendor": "Studio", "cents": 1201}, False, ""))
        self.assertFalse(run.call_args.kwargs.get("shell"))
        self.assertEqual(run.call_args.kwargs["input"], b"document")
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    @patch("receipt_reader._read")
    def test_bad_or_unavailable_reader_leaves_a_manual_path(self, read):
        for result in (None, b"", b"\xff", b"x" * 65537, OSError(), subprocess.TimeoutExpired("tool", 1),
                       subprocess.CalledProcessError(1, "tool")):
            read.side_effect = [result if isinstance(result, Exception) else (result, False)]
            fields, _, message = reader.suggest(b"example", "pdf")
            self.assertFalse(fields)
            self.assertIn("manually", message)

    @patch("receipt_reader.sys.platform", "darwin")
    @patch("receipt_reader.Path.is_file", return_value=True)
    @patch("receipt_reader.shutil.which", return_value="/example")
    @patch("receipt_reader._run")
    def test_mac_without_developer_tools_can_still_use_tesseract(self, run, which, installed):
        run.side_effect = [subprocess.CalledProcessError(1, "xcode-select"), b"Total $12.34"]
        self.assertEqual(reader.suggest(b"image", "png"), ({"cents": 1234}, False, ""))
        self.assertEqual(run.call_args.args[0][0], "tesseract")

    @patch("receipt_reader.sys.platform", "linux")
    @patch("receipt_reader.shutil.which", return_value="/example")
    @patch("receipt_reader._run")
    def test_lookahead_never_supplies_fields_and_scans_use_the_requested_page(self, run, _):
        run.side_effect = [b"Paper Gallery\nTotal\n\f$32\nTotal $21\f",
                           b"$32\nTotal $21\f", b"\fThird\f", b"image", b"Total $9.00"]
        self.assertEqual(reader.suggest(b"document", "pdf"), ({"vendor": "Paper Gallery"}, True, ""))
        self.assertEqual(reader.suggest(b"document", "pdf", 2), ({"cents": 2100}, False, ""))
        self.assertEqual(reader.suggest(b"scan", "pdf", 2), ({"cents": 900}, True, ""))
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0][:5], ["pdftotext", "-f", "1", "-l", "2"])
        self.assertEqual(commands[1][:5], ["pdftotext", "-f", "2", "-l", "3"])
        self.assertEqual(commands[3][:5], ["pdftoppm", "-f", "2", "-l", "2"])
        self.assertEqual([call.args[1] for call in run.call_args_list],
                         [b"document", b"document", b"scan", b"scan", b"image"])

    @patch("receipt_reader.sys.platform", "linux")
    @patch("receipt_reader.shutil.which", return_value="/example")
    @patch("receipt_reader._run")
    def test_unreadable_page_does_not_hide_the_next_one(self, run, _):
        run.side_effect = [b"\fSecond\f", subprocess.TimeoutExpired("scan", 1),
                           b"\xff\fSecond\f", b"x" * 65537 + b"\fSecond\f"]
        for _ in range(3):
            fields, more, message = reader.suggest(b"example", "pdf")
            self.assertEqual(fields, {})
            self.assertTrue(more)
            self.assertIn("manually", message)

    @patch("receipt_reader.sys.platform", "darwin")
    @patch("receipt_reader.Path.is_file", return_value=True)
    @patch("receipt_reader.shutil.which", return_value=None)
    @patch("receipt_reader._run")
    def test_mac_reader_selects_one_page_and_reports_more(self, run, which, installed):
        run.side_effect = [b"tools", b'{"text":"Total $19.30","more":true}']
        self.assertEqual(reader.suggest(b"example", "pdf", 2), ({"cents": 1930}, True, ""))
        self.assertEqual(run.call_args.args[0][-1], "2")
