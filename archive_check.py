"""Make a private file inventory and verify an offline copy. Never posts entries."""

import argparse
import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
import sys

from receipts import FORMATS, MAX_BYTES


def paths(folder):
    # Fail on unreadable subfolders. A recursive glob can silently skip them.
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Check for links or special files in the archive.")
        if path.is_dir():
            yield from paths(path)
        else:
            yield path


def scan(folder):
    root = Path(folder)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Choose an existing folder without links.")
    result = {}
    for path in paths(root):
        relative = path.relative_to(root).as_posix()
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            head = stream.read(16)
            digest.update(head)
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        size = path.stat().st_size
        item = {"sha256": digest.hexdigest(), "bytes": size, "source": ""}
        if relative.startswith("attachments/"):
            item["receipt"] = ""
            item["purchase"] = ""
            item["supported"] = size <= MAX_BYTES and any(head.startswith(sig) for sig in FORMATS)
        result[relative] = item
    if not result:
        raise ValueError("No files found. Extract a copy of the export first.")
    return result


def inventory(folder, manifest):
    if Path(manifest).resolve().is_relative_to(Path(folder).resolve()):
        raise ValueError("Keep the inventory outside the archive folder.")
    files = scan(folder)
    with Path(manifest).open("x", encoding="utf-8") as dest:
        json.dump(files, dest, indent=2, ensure_ascii=False)
    return len(files)


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate inventory path or field. Preserve both originals for review.")
    return result


def read_register(path):
    """Retain every occurrence, including repeated page boundaries and incomplete rows."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != ["receipt", "attachment", "purchase", "sha256"]:
            raise ValueError("Expected receipt,attachment,purchase,sha256 in the first row.")
        for number, fields in enumerate(reader, 2):
            if len(fields) != 4 or any(s != s.strip() or not s.isprintable() for s in fields):
                raise ValueError(f"Check the four fields on register row {number}.")
            receipt, attachment, purchase, digest = fields
            if digest and not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                raise ValueError(f"Invalid SHA-256 on register row {number}.")
            yield dict(register_row=number, receipt=receipt, source=attachment, purchase=purchase,
                       sha256=digest.lower())


def compare_receipts(rows, actual, register):
    # A purchase may have several documents. Never assign by filename, amount or identical bytes.
    originals, copies, purchases = defaultdict(list), defaultdict(list), defaultdict(set)
    for item in read_register(register):
        originals[item["source"]].append(item)
        if item["receipt"] and item["purchase"]:
            purchases[item["receipt"]].add(item["purchase"])
    if not originals:
        raise ValueError("Supply at least one independent receipt record.")
    for row in rows:
        if row["file"].startswith("attachments/"):
            copies[row["source"]].append(row)

    for key in sorted(originals.keys() | copies.keys()):
        expected, found = originals[key], copies[key]
        if not key or len(expected) != 1 or len(found) != 1:
            if not key:
                problem = "unknown attachment ID"
            elif len(expected) > 1 or len(found) > 1:
                problem = "repeated attachment ID"
            elif not found:
                problem = "missing from archive"
            else:
                problem = "absent from register"
            for row in found:
                row["status"] = [s for s in row["status"] if s != "linked"] + [problem]
            for item in expected:
                rows.append(dict(item, file=None, status=[problem]))
            continue

        item, row = expected[0], found[0]
        row["register_row"] = item["register_row"]
        state = [s for s in row["status"] if s != "linked"]
        if len(purchases[item["receipt"]]) > 1:
            state.append("conflicting purchases in register")
        for field in ("receipt", "purchase", "sha256"):
            value = actual.get(row["file"], {}).get(field) if field == "sha256" else row[field]
            if not item[field] or not value:
                state.append("unverified " + field)
            elif value != item[field]:
                state.append(field + " mismatch")
        row["status"] = state or ["matched receipt"]


def verify(folder, manifest, receipts=None):
    expected = json.loads(Path(manifest).read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(expected, dict) or not expected:
        raise ValueError("Use an original, nonempty inventory.")
    actual = scan(folder)
    rows, seen = [], {}
    for name in sorted(expected.keys() | actual.keys()):
        item = expected.get(name, {})
        if not isinstance(item, dict):
            raise ValueError("Invalid inventory entry.")
        file = actual.get(name)
        ref = item.get("purchase", "")
        source = item.get("source", "")
        if not isinstance(ref, str) or not isinstance(source, str):
            raise ValueError("Use text references for each file.")
        state = []
        if not file:
            state.append("missing")
        elif name not in expected:
            state.append("unexpected")
        elif file["sha256"] != item.get("sha256") or file["bytes"] != item.get("bytes"):
            state.append("changed")
        elif not file["bytes"]:
            state.append("empty")
        elif "supported" in file:
            if not file["supported"]:
                state.append("unsupported")
            if file["sha256"] in seen:
                state.append("duplicate")
            state.append("linked" if ref.strip() and source.strip() else "pending review")
            seen.setdefault(file["sha256"], name)
        else:
            state.append("verified copy")
        row = dict(file=name, status=state, source=source, purchase=ref)
        if receipts is not None and name.startswith("attachments/"):
            row["receipt"] = item.get("receipt", "")
            if not isinstance(row["receipt"], str):
                raise ValueError("Use text receipt identifiers.")
        rows.append(row)
    if receipts is not None:
        compare_receipts(rows, actual, receipts)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inventory", "verify"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--receipts", type=Path, help="Independent reviewed receipt register (CSV), for verify only")
    args = parser.parse_args()
    if args.receipts and args.action != "verify":
        parser.error("Use --receipts only when verifying an existing inventory.")
    if os.name == "posix":
        os.umask(0o077)
    try:
        if args.action == "inventory":
            count = inventory(args.folder, args.manifest)
            print(f"Recorded {count} files. Check coverage and enter verified document references privately.")
            return 0
        rows = verify(args.folder, args.manifest, args.receipts)
        for row in rows:
            print(json.dumps(row))
        issues = sum(r["status"] not in (["verified copy"], ["linked"], ["matched receipt"]) for r in rows)
        unit = "results" if args.receipts else "files"
        print(f"{len(rows)} {unit} checked, {issues} requiring review. Verify source coverage separately.")
        return int(bool(issues))
    except (OSError, ValueError, csv.Error) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
