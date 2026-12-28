"""Conservative US receipt suggestions. No network calls or saved OCR text."""

import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from threading import BoundedSemaphore

from expenses import amount_in_cents


# Recognition can be slow. Leave manual review usable while a reader is busy.
_READERS = BoundedSemaphore(2)
_LIMIT = 65536


def _run(command, content, timeout=15):
    result = subprocess.run(command, input=content, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=timeout, check=True)
    return result.stdout


def _read(content, extension, page):
    """Read only the selected page. Look ahead one page to offer navigation."""
    pdf = extension == "pdf"
    text, more = None, False
    if pdf and shutil.which("pdftotext"):
        raw = _run(["pdftotext", "-f", str(page), "-l", str(page + 1),
                    "-layout", "-enc", "UTF-8", "-", "-"], content)
        # Poppler terminates even blank pages with a form feed.
        text, _, following = raw.partition(b"\f")
        more = bool(following)
        if text.strip():
            return text, more
    if sys.platform == "darwin" and Path("/usr/bin/swift").is_file():
        try:
            if _run(["/usr/bin/xcode-select", "-p"], b"").strip():
                helper = str(Path(__file__).with_suffix(".swift"))
                result = json.loads(_run(["/usr/bin/swift", helper, str(page)], content, timeout=45))
                return result["text"].encode("utf-8"), more or result["more"]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass  # A Mac without developer tools may still have Tesseract.
    if not shutil.which("tesseract") or (pdf and (text is None or not shutil.which("pdftoppm"))):
        return None, more
    try:
        if pdf:
            content = _run(["pdftoppm", "-f", str(page), "-l", str(page), "-png",
                            "-singlefile", "-scale-to", "2200", "-"], content)
        return _run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6"], content), more
    except (OSError, subprocess.SubprocessError):
        # A failed scan must not hide a readable next page.
        return b"", more


_MONTHS = "January February March April May June July August September October November December".split()
_NAMES = {name[:3].lower(): n for n, name in enumerate(_MONTHS, 1)}
_MONTH = "|".join(_MONTHS + [name[:3] for name in _MONTHS])
_DATE = re.compile(
    rf"\b(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|(?P<us>\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}})"
    rf"|(?P<month>{_MONTH})\.? (?P<day>\d{{1,2}}),? (?P<year>\d{{4}}))\b", re.I)
_TOTAL = re.compile(r"^(?:grand total|total(?: paid| amount| due)?|amount paid|amount charged)\b"
                    r"[\s:]*([^\n]*)$", re.I)
_PRICE = re.compile(r"(?:USD *)?\$? *(\d{1,3}(?:,\d{3})+|\d{1,9})(\.\d{2})?(?: USD)?", re.I)
_MERCHANT = re.compile(r"^(?:merchant|vendor|payee|sold by|store)\s*:\s*(.*)$", re.I)
_HEADER = re.compile(
    r"^(?:receipt|sales receipt|invoice|order|transaction|thank you|welcome|cashier|customer|"
    r"bill to|ship to|due|expires?|expiration|delivery|refund|date|time|tax|subtotal|sub total|total|balance|amount|payment|purchase|"
    r"credit|debit|change|visa|mastercard|payment method|tel|phone|address|www|https?)\b", re.I)


def _day(match):
    if match["iso"]:
        return date.fromisoformat(match["iso"]).isoformat()
    if match["us"]:
        month, day, year = re.split(r"[/-]", match["us"])
        if len(year) != 4:
            return None
        return date(int(year), int(month), int(day)).isoformat()
    return date(int(match["year"]), _NAMES[match["month"][:3].lower()], int(match["day"])).isoformat()


def _vendor(value):
    if (not value or len(value) > 100 or not value.isprintable() or not value[0].isalpha()
            or _HEADER.match(value) or _DATE.search(value) or _TOTAL.match(value)
            or re.search(r"[@$:/<>]|\d{4}|\d+\.\d{2}", value)):
        return None
    return value


def parse(text):
    """Leave missing, contradictory or invalid candidates empty for review."""
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    vendors, days, totals = set(), set(), set()
    for i, line in enumerate(lines):
        if merchant := _MERCHANT.match(line):
            vendors.add(_vendor(merchant[1]))
        for match in _DATE.finditer(line):
            try:
                days.add(None if re.search(r"\b(?:due|expiration|expires|delivery|ship)\b", line, re.I)
                         else _day(match))
            except ValueError:
                days.add(None)
        # An explicitly inapplicable refund is not another purchase total.
        if re.fullmatch(r"total refund\s*:?\s+n/a", line, re.I):
            continue
        if total := _TOTAL.match(line):
            # Image readers may return the label and price on adjacent lines.
            value = total[1] or (lines[i + 1] if i + 1 < len(lines) else "")
            price = _PRICE.fullmatch(value)
            try:
                totals.add(amount_in_cents(price[1].replace(",", "") + (price[2] or "")) if price else None)
            except ValueError:
                totals.add(None)
    if lines and not vendors:
        vendors.add(_vendor(lines[0]))
    candidates = {"vendor": vendors, "paid_on": days, "cents": totals}
    return {key: next(iter(values)) for key, values in candidates.items() if len(values) == 1 and None not in values}


def suggest(content, extension, page=1):
    more = False
    if not _READERS.acquire(blocking=False):
        return {}, more, "The local reader is busy. Enter the details or reopen this receipt later."
    try:
        raw, more = _read(content, extension, page)
        if raw is None:
            return {}, more, "No local reader is available for this file. Enter the details manually."
        if raw.strip() and len(raw) <= _LIMIT:
            return parse(raw.decode("utf-8")), more, ""
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    finally:
        _READERS.release()
    return {}, more, "Could not read this receipt locally. Enter the details manually."
