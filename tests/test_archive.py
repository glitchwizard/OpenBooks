import csv
import hashlib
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

    def receipt_register(self, count=2, omit=()):
        self.register = self.root / "reviewed.csv"
        self.docs = self.files / "attachments"
        self.docs.mkdir()
        self.records = []
        for n in range(1, count + 1):
            data = f"%PDF-fictional document {n}".encode()
            self.records.append([f"r{n}", f"a{n}", f"p{n}", hashlib.sha256(data).hexdigest()])
            if n not in omit:
                (self.docs / f"{n}.pdf").write_bytes(data)
        inventory(self.files, self.manifest)
        self.items = json.loads(self.manifest.read_text())
        for key, item in self.items.items():
            n = Path(key).stem
            item.update(receipt=f"r{n}", source=f"a{n}", purchase=f"p{n}")
        shutil.copytree(self.files, self.copy)

    def save_inputs(self):
        self.manifest.write_text(json.dumps(self.items))
        with self.register.open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.writer(out)
            writer.writerow(["receipt", "attachment", "purchase", "sha256"])
            writer.writerows(self.records)

    def test_independent_register_detects_shared_omission_and_swapped_links(self):
        self.receipt_register(13, omit=[7])
        self.items["attachments/1.pdf"]["purchase"] = "p2"
        self.items["attachments/2.pdf"]["purchase"] = "p1"
        self.save_inputs()
        before = self.manifest.read_bytes(), self.register.read_bytes()
        self.assertEqual([r["status"] for r in verify(self.copy, self.manifest)], [["linked"]] * 12)
        script = Path(__file__).resolve().parents[1] / "archive_check.py"
        result = subprocess.run([sys.executable, "-B", script, "verify", self.copy, self.manifest,
                                 "--receipts", self.register], text=True, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()[:-1]]
        self.assertEqual(len(rows), 13)
        self.assertEqual({r["source"]: r["status"] for r in rows if r["status"] != ["matched receipt"]},
                         {"a7": ["missing from archive"], "a1": ["purchase mismatch"], "a2": ["purchase mismatch"]})
        self.assertEqual(before, (self.manifest.read_bytes(), self.register.read_bytes()))

    def test_multiple_documents_and_ambiguous_page_boundary(self):
        self.receipt_register()
        first, second = self.records
        first[0] = second[0] = "recéipt,01"
        first[2] = second[2] = "0007"
        for item in self.items.values():
            item.update(receipt=first[0], purchase="0007")
        self.save_inputs()
        rows = verify(self.copy, self.manifest, self.register)
        self.assertEqual([r["status"] for r in rows], [["matched receipt"]] * 2)
        second[2] = "7"
        self.save_inputs()
        rows = verify(self.copy, self.manifest, self.register)
        self.assertTrue(all("conflicting purchases in register" in r["status"] for r in rows))
        second[2] = "0007"
        self.records.append(first)
        self.save_inputs()
        group = [r for r in verify(self.copy, self.manifest, self.register) if r["source"] == "a1"]
        self.assertEqual([r.get("register_row") for r in group], [None, 2, 4])
        self.assertTrue(all("repeated attachment ID" in r["status"] for r in group))
        self.records.pop()
        self.items["attachments/2.pdf"]["source"] = "a1"
        self.save_inputs()
        rows = verify(self.copy, self.manifest, self.register)
        self.assertTrue(all(r["status"] != ["matched receipt"] for r in rows))

    def test_no_inference_from_identical_files_or_incomplete_ids(self):
        self.receipt_register(5)
        self.records[0][0] = "different"
        self.records[1][1] = ""
        self.records[2][2] = ""
        self.records[3][3] = ""
        del self.items["attachments/5.pdf"]["receipt"]
        self.save_inputs()
        rows = verify(self.copy, self.manifest, self.register)
        states = {r["source"]: r["status"] for r in rows}
        self.assertEqual(states, {"a1": ["receipt mismatch"], "a2": ["absent from register"],
                                  "": ["unknown attachment ID"], "a3": ["unverified purchase"],
                                  "a4": ["unverified sha256"], "a5": ["unverified receipt"]})
        shutil.copyfile(self.copy / "attachments/1.pdf", self.copy / "attachments/2.pdf")
        self.records[1][1] = "a2"
        self.save_inputs()
        rows = verify(self.copy, self.manifest, self.register)
        self.assertEqual(rows[1]["status"], ["changed", "sha256 mismatch"])
        self.items["attachments/2.pdf"]["sha256"] = self.records[0][3]
        self.save_inputs()
        self.assertEqual(verify(self.copy, self.manifest, self.register)[1]["status"], ["duplicate", "sha256 mismatch"])

    def test_ambiguous_or_malformed_input_cannot_pass(self):
        self.receipt_register()
        for bad in [[], [["extra"] * 5], [["r", " a", "p", ""]], [["r", "a", "p", "wrong"]]]:
            self.records = bad
            self.save_inputs()
            with self.assertRaises(ValueError):
                verify(self.copy, self.manifest, self.register)
        self.register.write_text("receipt,attachment,purchase\nr1,a1,p1\n")
        with self.assertRaises(ValueError):
            verify(self.copy, self.manifest, self.register)
        self.manifest.write_text('{"same": {}, "same": {}}')
        with self.assertRaises(ValueError):
            verify(self.copy, self.manifest)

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
