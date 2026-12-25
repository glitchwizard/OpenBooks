"""Make a private file inventory and verify an offline copy. Never posts entries."""

import argparse
import hashlib
import json
import os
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


def verify(folder, manifest):
    expected = json.loads(Path(manifest).read_text(encoding="utf-8"))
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
        rows.append({"file": name, "status": state, "source": source, "purchase": ref})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inventory", "verify"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    if os.name == "posix":
        os.umask(0o077)
    try:
        if args.action == "inventory":
            count = inventory(args.folder, args.manifest)
            print(f"Recorded {count} files. Check coverage and enter verified document references privately.")
            return 0
        rows = verify(args.folder, args.manifest)
        for row in rows:
            print(json.dumps(row))
        issues = sum(r["status"] not in (["verified copy"], ["linked"]) for r in rows)
        print(f"{len(rows)} files checked, {issues} requiring review. Verify source coverage separately.")
        return int(bool(issues))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
