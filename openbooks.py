"""Single-user expense tracker, served only on the local computer."""

import argparse
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

STATIC = Path(__file__).resolve().parent / "static"
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
    "/book.svg": ("book.svg", "image/svg+xml"),
}
CATEGORIES = (
    "Advertising", "Equipment", "Insurance", "Meals", "Office supplies",
    "Professional services", "Rent", "Software", "Transport", "Travel",
    "Utilities", "Other",
)


def initialize(path, demo=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY,
                paid_on TEXT NOT NULL,
                payee TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                cents INTEGER NOT NULL CHECK (typeof(cents) = 'integer' AND cents > 0)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS payment_date ON expenses(paid_on)")
        if demo and not db.execute("SELECT 1 FROM expenses LIMIT 1").fetchone():
            from sample import sample_expenses
            db.executemany(
                "INSERT INTO expenses (paid_on, payee, category, description, cents) VALUES (?, ?, ?, ?, ?)",
                sample_expenses(date.today()),
            )


def amount_in_cents(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Enter a dollar amount with up to nine digits and two decimal places.")
    dollars, _, fraction = value.partition(".")
    cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
    if cents == 0:
        raise ValueError("The amount must be greater than zero.")
    return cents


def valid_category(category):
    if category not in CATEGORIES:
        raise ValueError("Choose a category.")
    return category


def record(db, fields):
    paid_on = fields.get("paid_on")
    if not isinstance(paid_on, str) or not re.fullmatch(r"[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}", paid_on):
        raise ValueError("Choose a payment date.")
    try:
        date.fromisoformat(paid_on)
    except ValueError:
        raise ValueError("Choose a valid payment date.") from None
    payee = fields.get("payee")
    if not isinstance(payee, str) or not 1 <= len(payee.strip()) <= 100:
        raise ValueError("Enter a payee of up to 100 characters.")
    description = fields.get("description", "")
    if not isinstance(description, str) or len(description) > 200:
        raise ValueError("Use up to 200 characters for the description.")
    category = valid_category(fields.get("category"))
    cents = amount_in_cents(fields.get("amount"))
    db.execute(
        "INSERT INTO expenses (paid_on, payee, category, description, cents) VALUES (?, ?, ?, ?, ?)",
        (paid_on, payee.strip(), category, description.strip(), cents),
    )


def report(db, month):
    if not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", month):
        raise ValueError("Select a valid month.")
    # Both views describe the same database snapshot, even if another tab saves.
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT * FROM expenses WHERE paid_on BETWEEN ? AND ? ORDER BY paid_on DESC, id DESC",
        (month + "-01", month + "-31"),
    )
    expenses = [dict(row) for row in rows]
    totals = dict(db.execute(
        "SELECT substr(paid_on, 1, 7), sum(cents) FROM expenses GROUP BY substr(paid_on, 1, 7)"
    ))
    return {"month": month, "expenses": expenses, "totals": totals, "categories": CATEGORIES}


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (
            self.headers.get("Origin", f"http://{host}") != f"http://{host}"
        ):
            return self.send_data(403, {"error": "Use the local OpenBooks address."})
        try:
            url = urlsplit(self.path)
            if self.command == "GET" and url.path in FILES:
                filename, mime = FILES[url.path]
                return self.send_data(200, (STATIC / filename).read_bytes(), mime)
            if url.path != "/api/expenses":
                return self.send_data(404, {"error": "Page not found."})
            if self.command == "GET":
                month = parse_qs(url.query).get("month", [""])[0]
                with closing(sqlite3.connect(self.server.db_path)) as db, db:
                    db.execute("BEGIN")
                    data = report(db, month)
                return self.send_data(200, {**data, "demo": self.server.demo})

            size = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 8192:
                return self.send_data(400, {"error": "Expected an expense in JSON format."})
            fields = json.loads(self.rfile.read(size))
            if not isinstance(fields, dict):
                raise ValueError("Invalid expense.")
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                if self.command == "POST":
                    record(db, fields)
                else:
                    key = fields.get("id")
                    if type(key) is not int or not 1 <= key < 2**63:
                        raise ValueError("Invalid expense number.")
                    result = db.execute(
                        "UPDATE expenses SET category = ? WHERE id = ?",
                        (valid_category(fields.get("category")), key),
                    )
                    if not result.rowcount:
                        raise ValueError("Expense not found.")
            self.send_data(201 if self.command == "POST" else 200, {"saved": True})
        except (ValueError, RecursionError) as exc:
            self.send_data(400, {"error": str(exc)})
        except (OSError, sqlite3.Error):
            self.send_data(500, {"error": "OpenBooks could not access local storage."})

    do_GET = do_POST = do_PATCH = route


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Use a separate database with fictional expenses")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    if os.name == "posix":
        os.umask(0o077)
    folder = Path(os.environ.get("OPENBOOKS_DATA_DIR", Path.home() / ".local" / "share" / "openbooks"))
    path = folder / ("demo.sqlite3" if options.demo else "expenses.sqlite3")
    with ThreadingHTTPServer(("127.0.0.1", options.port), Handler) as server:
        initialize(path, options.demo)
        server.db_path, server.demo = path, options.demo
        print(f"OpenBooks at http://127.0.0.1:{server.server_port}  •  {path.resolve()}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
