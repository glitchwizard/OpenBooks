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

import bank
from expenses import CATEGORIES, record, valid_category

STATIC = Path(__file__).resolve().parent / "static"
FILES = {
    "/": ("index.html", "text/html"),
    "/bank": ("bank.html", "text/html"),
    "/bank.js": ("bank.js", "text/javascript"),
    "/bank.css": ("bank.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
    "/book.svg": ("book.svg", "image/svg+xml"),
}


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
        # Older databases use plain SQLite row IDs. Reserve removed numbers without
        # rebuilding their existing expenses table.
        db.execute("CREATE TABLE IF NOT EXISTS retired_expense_ids (id INTEGER PRIMARY KEY)")
        bank.initialize(db)
        if demo and not db.execute("SELECT 1 FROM expenses LIMIT 1").fetchone():
            from sample import sample_expenses
            db.executemany(
                "INSERT INTO expenses (paid_on, payee, category, description, cents) VALUES (?, ?, ?, ?, ?)",
                sample_expenses(date.today()),
            )
        if demo and not db.execute("SELECT 1 FROM bank_lines LIMIT 1").fetchone():
            from sample import sample_bank_files
            for account, content in sample_bank_files(date.today()).items():
                bank.import_csv(db, account, content)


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
    def read_fields(self, limit=8192):
        size = int(self.headers.get("Content-Length", 0))
        if self.headers.get_content_type() != "application/json" or not 0 < size <= limit:
            raise ValueError("Expected a JSON request within the size limit.")
        fields = json.loads(self.rfile.read(size))
        if not isinstance(fields, dict):
            raise ValueError("Invalid request.")
        return fields

    def bank_request(self, url):
        if self.command == "GET" and url.path == "/api/bank":
            key = parse_qs(url.query).get("id")
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.execute("BEGIN")
                if key:
                    result = bank.candidates(db, int(key[0]))
                else:
                    result = {"lines": bank.queue(db), "demo": self.server.demo, "categories": CATEGORIES}
            return self.send_data(200, result)

        actions = ("/api/bank/import", "/api/bank/decide", "/api/bank/undo")
        if self.command != "POST" or url.path not in actions:
            return self.send_data(404, {"error": "Page not found."})
        fields = self.read_fields(bank.MAX_FILE * 6 + 1024 if url.path == "/api/bank/import" else 8192)
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            result = {"saved": True}
            if url.path == "/api/bank/import":
                result = bank.import_csv(db, fields.get("account"), fields.get("csv"))
            elif url.path == "/api/bank/decide":
                bank.decide(db, fields)
            else:
                bank.undo(db, fields.get("decision_id"))
        self.send_data(200, result)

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
            if url.path == "/api/bank" or url.path.startswith("/api/bank/"):
                return self.bank_request(url)
            if url.path != "/api/expenses":
                return self.send_data(404, {"error": "Page not found."})
            if self.command == "GET":
                month = parse_qs(url.query).get("month", [""])[0]
                with closing(sqlite3.connect(self.server.db_path)) as db, db:
                    db.execute("BEGIN")
                    data = report(db, month)
                return self.send_data(200, {**data, "demo": self.server.demo, "bank_review": True})

            fields = self.read_fields()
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
