import csv
import json
import subprocess
import sys
import shutil
import tempfile
import unittest
from pathlib import Path

from archive_check import inventory, verify
from receipts import MAX_BYTES


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = self.root / "original"
        self.files.mkdir()
        self.manifest = self.root / "index.json"
        self.copy = self.root / "restored"

    def test_cli_blocks_missing_document_and_protects_the_original_index(self):
        script = Path(__file__).resolve().parents[1] / "archive_check.py"
        (self.files / "reports").write_bytes(b"fictional report")
        (self.files / "receipt").write_bytes(b"support")
        with self.assertRaises(ValueError):
            inventory(self.files, self.files / "index.json")

        def run(command, folder, code):
            result = subprocess.run([sys.executable, "-B", script, command, folder, self.manifest],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, code, result.stderr)
            return result.stdout

        run("inventory", self.files, 0)
        run("inventory", self.files, 2)
        shutil.copytree(self.files, self.copy)
        run("verify", self.copy, 0)
        (self.copy / "receipt").unlink()
        self.assertIn("missing", run("verify", self.copy, 1))

    def test_two_year_archive_and_missing_month(self):
        balance = 0
        for year in (2023, 2024):
            for month in range(1, 13):
                amount = year - 2000
                ref = f"{year}-{month:02}"
                (self.files / f"{ref}.csv").write_text(f"invoice,amount\ninv-{ref},{amount}\n")
                balance += amount
            (self.files / f"close-{year}").write_text(str(balance))
        (self.files / "invoices.csv").write_text("id,amount\ninv-2023-01,23\n")
        inventory(self.files, self.manifest)
        with self.assertRaises(FileExistsError):
            inventory(self.files, self.manifest)
        shutil.copytree(self.files, self.copy)
        self.assertTrue(all(r["status"] == ["verified copy"] for r in verify(self.copy, self.manifest)))
        previous = 0
        for year, expected in [(2023, 276), (2024, 564)]:
            months = sorted(self.copy.glob(f"{year}-*.csv"))
            self.assertEqual(len(months), 12)
            for month in months:
                with month.open() as source:
                    previous += sum(int(r["amount"]) for r in csv.DictReader(source))
            self.assertEqual(previous, expected)
            self.assertEqual(int((self.copy / f"close-{year}").read_text()), previous)
        self.assertEqual((self.copy / "invoices.csv").read_text().splitlines()[1],
                         (self.copy / "2023-01.csv").read_text().splitlines()[1])
        (self.copy / "2023-05.csv").unlink()
        (self.copy / "2024-01.csv").write_text("incomplete")
        problems = {r["file"]: r["status"] for r in verify(self.copy, self.manifest)
                    if r["status"] != ["verified copy"]}
        self.assertEqual(problems, {"2023-05.csv": ["missing"], "2024-01.csv": ["changed"]})

    def test_distinct_purchases_and_duplicate_evidence(self):
        docs = self.files / "attachments"
        docs.mkdir()
        for name, content in (("a", b"19 shop A"), ("b", b"19 shop B"), ("c", b"19 shop A"),
                              ("d", b"supporting document"), ("large", b"x" * MAX_BYTES)):
            (docs / name).write_bytes(b"%PDF-" + content)
        inventory(self.files, self.manifest)
        items = json.loads(self.manifest.read_text())
        for name in ("a", "d"):
            items["attachments/" + name].update(source="document-" + name, purchase="purchase-a")
        self.manifest.write_text(json.dumps(items))
        shutil.copytree(self.files, self.copy)
        rows = verify(self.copy, self.manifest)
        self.assertEqual([r["status"] for r in rows], [["linked"], ["pending review"],
                         ["duplicate", "pending review"], ["linked"], ["unsupported", "pending review"]])
        self.assertEqual(rows[0]["purchase"], rows[3]["purchase"])
        (self.copy / "attachments/a").unlink()
        self.assertEqual(verify(self.copy, self.manifest)[0]["status"], ["missing"])
