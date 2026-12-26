import subprocess
import unittest
from unittest.mock import patch

import receipt_reader as reader


class ReceiptReaderTests(unittest.TestCase):
    def test_total_is_not_subtotal_tax_cash_or_change(self):
        text = "Willow Stationery\nMarch 12, 2025\nSubtotal $30.00\nTax $2.00\nTOTAL $32.00\nCash $50\nChange $18"
        self.assertEqual(reader.parse(text), {"vendor": "Willow Stationery", "paid_on": "2025-03-12", "cents": 3200})
        self.assertEqual(reader.parse(text + "\n03/13/2025"), {"vendor": "Willow Stationery", "cents": 3200})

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

    @patch("receipt_reader._read")
    def test_bad_or_unavailable_reader_leaves_a_manual_path(self, read):
        for result in (None, b"", b"\xff", b"x" * 65537, OSError(), subprocess.TimeoutExpired("tool", 1),
                       subprocess.CalledProcessError(1, "tool")):
            read.side_effect = [result]
            fields, message = reader.suggest(b"example", "pdf")
            self.assertFalse(fields)
            self.assertIn("manually", message)

    @patch("receipt_reader.sys.platform", "darwin")
    @patch("receipt_reader.Path.is_file", return_value=True)
    @patch("receipt_reader.shutil.which", return_value="/example")
    @patch("receipt_reader._run")
    def test_mac_without_developer_tools_can_still_use_tesseract(self, run, which, installed):
        run.side_effect = [subprocess.CalledProcessError(1, "xcode-select"), b"Total $12.34"]
        self.assertEqual(reader.suggest(b"image", "png"), ({"cents": 1234}, ""))
        self.assertEqual(run.call_args.args[0][0], "tesseract")

    @patch("receipt_reader.sys.platform", "linux")
    @patch("receipt_reader.shutil.which", return_value="/example")
    @patch("receipt_reader.subprocess.run")
    def test_local_tools_receive_bytes_and_skip_ambiguous_pages(self, run, _):
        def read(value):
            return subprocess.CompletedProcess([], 0, stdout=value)
        run.side_effect = [read(b"Studio\nTotal $12.01\n\f"), read(b"First\fSecond\f"),
                           read(b"\f"), read(b"image"), read(b"Studio\nTotal $9.00")]
        self.assertEqual(reader.suggest(b"document", "pdf")[0], {"vendor": "Studio", "cents": 1201})
        self.assertEqual(reader.suggest(b"two pages", "pdf")[0], {})
        self.assertEqual(reader.suggest(b"scan", "pdf")[0]["cents"], 900)
        self.assertEqual([args.args[0][0] for args in run.call_args_list],
                         ["pdftotext", "pdftotext", "pdftotext", "pdftoppm", "tesseract"])
        self.assertEqual([args.kwargs["input"] for args in run.call_args_list],
                         [b"document", b"two pages", b"scan", b"scan", b"image"])
        for call in run.call_args_list:
            self.assertFalse(call.kwargs.get("shell"))
            self.assertGreater(call.kwargs["timeout"], 0)
