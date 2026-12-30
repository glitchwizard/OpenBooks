"""Single-user expense tracker, served only on the local computer."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import activity
import automation
import bank
import billing
import chart
import feed
import history
import ledger
import opening
import receipts
import statements
from expenses import record, valid_category, with_items
from fields import ACCOUNTS, identifier

STATIC = Path(__file__).resolve().parent / "static"
FILES = {
    "/": ("index.html", "text/html"),
    "/bank": ("bank.html", "text/html"),
    "/bank.js": ("bank.js", "text/javascript"),
    "/bank.css": ("bank.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
    "/book.svg": ("book.svg", "image/svg+xml"),
    "/work.css": ("work.css", "text/css"),
    "/history.js": ("history.js", "text/javascript"),
    "/books.js": ("books.js", "text/javascript"),
    "/work.js": ("work.js", "text/javascript"),
}
PAGES = {"/receipts": "Receipts", "/rules": "Rules", "/reconcile": "Reconcile",
         "/reports": "Reports", "/invoices": "Invoices", "/books": "Books", "/activity": "Activity",
         "/history": "History"}
WRITES = {
    "/history/time": history.restore_time,
    "/books/invoice": billing.bring_forward,
    "/books/credit": billing.bring_credit,
    "/books/reclassify": ledger.reclassify,
    "/books/open": opening.apply,
    "/books/chart": chart.apply, "/books/fund": ledger.assign,
    "/receipts/correct": receipts.correct, "/history/receipt": receipts.copy_pending,
    "/receipts/add": receipts.add, "/receipts/link": receipts.link, "/receipts/unlink": receipts.unlink,
    "/rules/configure": automation.configure,
    "/rules/save": receipts.save_rule, "/rules/remove": receipts.remove_rule,
    "/invoices/time": billing.save_time, "/invoices/issue": billing.issue, "/invoices/void": billing.void,
    "/invoices/pay": billing.pay, "/invoices/remove-payment": billing.remove_payment,
    "/invoices/apply-credit": billing.apply_credit, "/invoices/unapply-credit": billing.unapply_credit,
    "/invoices/remove-credit": billing.remove_credit,
    "/reconcile/mark": statements.mark,
    "/reconcile/finish": statements.finish, "/reconcile/reopen": statements.reopen,
}


def page(path):
    filename = "work.html" if path in PAGES else FILES[path][0]
    html = (STATIC / filename).read_text(encoding="utf-8")
    if path in ("/books", "/history"):
        html = html.replace("/work.js", path + ".js")
    links = []
    for url, title in PAGES.items():
        current = ' aria-current="page"' if path == url else ""
        links.append(f'<a href="{url}"{current}>{title}</a>')
    return html.replace("<!-- pages -->", "".join(links)).replace("<!-- title -->", PAGES.get(path, "")).encode()


def initialize(path, demo=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        # Rebuild older referenced tables atomically, then check every link before commit.
        db.execute("PRAGMA foreign_keys=OFF")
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
        db.execute("""
            CREATE TABLE IF NOT EXISTS expense_items (
                expense INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                description TEXT NOT NULL,
                cents INTEGER NOT NULL CHECK (cents > 0),
                PRIMARY KEY (expense, position)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS payment_date ON expenses(paid_on)")
        # Older databases use plain SQLite row IDs. Reserve removed numbers without
        # rebuilding their existing expenses table.
        db.execute("CREATE TABLE IF NOT EXISTS retired_expense_ids (id INTEGER PRIMARY KEY)")
        db.row_factory = sqlite3.Row
        # On upgrades the existing activity triggers record any new built-in accounts.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='activity_context'").fetchone():
            with activity.actor(db, "OpenBooks upgrade"):
                chart.initialize(db)
        else:
            chart.initialize(db)
        bank.initialize(db)
        automation.initialize(db)
        feed.initialize(db)
        history.initialize(db)
        ledger.initialize(db)
        opening.initialize(db)
        receipts.initialize(db)
        billing.initialize(db)
        statements.initialize(db)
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
        if demo:
            db.execute("CREATE TABLE IF NOT EXISTS demo_samples (name TEXT PRIMARY KEY)")
            if db.execute("INSERT OR IGNORE INTO demo_samples VALUES ('workflows')").rowcount:
                from sample import sample_workflows
                sample_workflows(db, date.today())
        ledger.sync(db, "Opening the existing local books")
        activity.initialize(db, ("bank_rules", "rule_decisions", "restored_work"))
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Check the database links before upgrading.")


def report(db, month):
    if not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", month):
        raise ValueError("Select a valid month.")
    # Both views describe the same database snapshot, even if another tab saves.
    db.row_factory = sqlite3.Row
    rows = db.execute(
        """SELECT e.*, s.id AS statement_id, s.ended_on, s.account AS statement_account
           FROM expenses e LEFT JOIN bank_decisions d ON d.expense_id=e.id
           LEFT JOIN bank_lines b ON b.decision_id=d.id
           LEFT JOIN cleared c ON c.line_id=b.id LEFT JOIN statements s ON s.id=c.statement_id
           WHERE e.paid_on BETWEEN ? AND ? ORDER BY e.paid_on DESC, e.id DESC""",
        (month + "-01", month + "-31"),
    )
    expenses = with_items(db, rows)
    totals = dict(db.execute(
        "SELECT substr(paid_on, 1, 7), sum(cents) FROM expenses GROUP BY substr(paid_on, 1, 7)"
    ))
    return {"month": month, "expenses": expenses, "totals": totals, **chart.options(db)}


class Handler(BaseHTTPRequestHandler):
    def workflow_request(self, url):
        path = url.path.removeprefix("/api")
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        if self.command == "POST" and path == "/rules/preview":
            fields = self.read_fields(128 * 1024)
            with closing(sqlite3.connect(self.server.db_path)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                return self.send_data(200, automation.preview(db, fields))
        if self.command == "GET" and path == "/history/file":
            version = identifier(int(query.get("version", "0")))
            with closing(sqlite3.connect(self.server.db_path)) as db:
                content, filename = history.download(db, version)
            return self.send_data(200, content, "application/octet-stream", filename)
        if self.command == "POST" and path in ("/history/preview", "/history/compare", "/history/save"):
            compare = path == "/history/compare"
            fields = self.read_fields(history.COMPARE_LIMIT if compare else history.LIMIT)
            save = path == "/history/save"
            if "token" in fields or "accept_changes" in fields:
                raise ValueError("Keep review choices outside the source file.")
            fields.update(token=query.get("token"), accept_changes=query.get("accept") == "1")
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE" if save else "BEGIN")
                result = history.plan(db, fields, compare=compare, save=save, period=query)
            return self.send_data(200, result)
        if self.command == "POST" and path == "/receipts/suggest":
            fields = self.read_fields()
            with closing(sqlite3.connect(self.server.db_path)) as db:
                db.row_factory = sqlite3.Row
                receipt = receipts.suggestion_source(db, fields)
            # Recognition runs outside the database transaction and never writes details.
            return self.send_data(200, receipts.suggestions(receipt, fields.get("page", 1)))
        if self.command == "GET" and path in ("/receipts/file", "/receipts/preview"):
            key = identifier(int(query.get("id", "0")))
            with closing(sqlite3.connect(self.server.db_path)) as db:
                row = db.execute("SELECT attachment, extension, file_hash FROM receipts WHERE id=?", (key,)).fetchone()
            if not row or not row[0]:
                return self.send_data(404, {"error": "Receipt file unavailable."})
            if hashlib.sha256(row[0]).digest() != row[2]:
                raise ValueError("Receipt file verification failed.")
            if path == "/receipts/preview":
                mime = {"png": "image/png", "jpg": "image/jpeg", "pdf": "application/pdf"}[row[1]]
                return self.send_data(200, row[0], mime, inline=True)
            return self.send_data(200, row[0], "application/octet-stream", f"receipt-{key}.{row[1]}")
        if self.command == "POST" and path in ("/books/preview", "/books/start"):
            fields = self.read_fields(128 * 1024)
            with closing(sqlite3.connect(self.server.db_path)) as db:
                db.row_factory = sqlite3.Row
                preview = chart.preview if path == "/books/preview" else opening.preview
                return self.send_data(200, preview(db, fields))
        if self.command == "POST" and path in WRITES:
            fields = self.read_fields(receipts.MAX_BYTES * 2 if path == "/receipts/add" else 128 * 1024)
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("BEGIN IMMEDIATE")
                result = WRITES[path](db, fields)
                if path == "/books/chart" and history.identity(db):
                    issues = {}
                    history.validate(history.current(db), db, issues)
                    if issues:
                        raise ValueError("Account mapping conflicts with source history. Check IDs and report sections.")
                opening.check_dates(db)
                reason = path.strip("/").replace("/", " · ")
                if path == "/books/reclassify":
                    reason = f"Correct expense category · Statement #{fields['statement_id']}"
                ledger.sync(db, reason)
            if path == "/reconcile/mark":
                return self.send_data(200, result)
            if path == "/receipts/add":
                return self.send_data(200, {"saved": True, "id": result})
            return self.send_data(200, {"saved": True})
        if self.command != "GET" or path not in PAGES:
            return self.send_data(404, {"error": "Page not found."})
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if path == "/history":
                result = history.listing(db, query)
            elif path == "/receipts" and (query.get("near") == "1" or query.get("different") == "1"):
                receipt = receipts.pending(db, identifier(int(query.get("id", "0"))),
                                           identifier(int(query.get("revision", "0"))))
                if query.get("different") == "1":
                    result = {"purchases": receipts.different_amounts(db, receipt)}
                else:
                    result = receipts.review_choices(receipts.candidates(db, receipt, near=True, include_linked=True))
                    result["refund_choices"] = receipts.refund_choices(db, receipt, near=True)
                    result["withdrawal_choices"] = receipts.card_choices(db, receipt, near=True, withdrawal=True)
            elif path == "/activity":
                result = activity.listing(db, query)
            elif path == "/books":
                close = db.execute("SELECT day FROM cutover").fetchone()
                result = {"cutoff": close[0] if close else None, "carry": opening.available(db),
                          "chart": list(chart.records(db).values()), "unassigned": ledger.unassigned(db),
                          "assigned": ledger.assigned(db),
                          "financials": ledger.balances(db, query.get("start"), query.get("end")),
                          "aging": billing.aging(db, query.get("end")),
                          "entries": ledger.history(db, query.get("start"), query.get("end"))}
            elif path == "/reconcile":
                result = statements.reconcile_data(db, query.get("account", ACCOUNTS[0]))
            elif path == "/reports":
                result = statements.spending(db, query.get("start"), query.get("end"))
                result["has_history"] = history.identity(db) is not None
            else:
                result = {"/receipts": receipts.listing, "/rules": receipts.rule_list,
                          "/invoices": billing.listing}[path](db)
            if path == "/rules":
                result["ordered"] = automation.rules(db)
                result["source_rules"] = automation.mapped(db)
            result.update(chart.options(db))
        self.send_data(200, {**result, "demo": self.server.demo})

    def read_fields(self, limit=8192):
        size = int(self.headers.get("Content-Length", 0))
        if self.headers.get_content_type() != "application/json" or not 0 < size <= limit:
            raise ValueError("Expected a JSON request within the size limit.")
        def unique(pairs):
            data = dict(pairs)
            if len(pairs) != len(data):
                raise ValueError("Repeated field in request.")
            return data

        def invalid(value):
            raise ValueError("Use finite numbers.")

        fields = json.loads(self.rfile.read(size), object_pairs_hook=unique, parse_constant=invalid)
        if not isinstance(fields, dict):
            raise ValueError("Invalid request.")
        return fields

    def bank_request(self, url):
        if self.command == "GET" and url.path == "/api/bank":
            key = parse_qs(url.query).get("id")
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.execute("BEGIN")
                if key:
                    result = bank.candidates(db, int(key[0]), parse_qs(url.query).get("near") == ["1"])
                    result.update(bank.recording_options(db, int(key[0])))
                else:
                    result = {"lines": bank.queue(db), "feeds": feed.status(db), "watching": getattr(self.server, "watching", []), "demo": self.server.demo, **chart.options(db)}
                    for line in result["lines"]:
                        line.pop("source_key")  # Local automation uses this key. Review uses imported_id.
            return self.send_data(200, result)

        actions = ("/api/bank/import", "/api/bank/decide", "/api/bank/undo")
        if self.command != "POST" or url.path not in actions:
            return self.send_data(404, {"error": "Page not found."})
        # A JSON-escaped character can use two six-byte surrogate escapes.
        limits = {"/api/bank/import": bank.MAX_FILE * 6 + 1024,
                  "/api/bank/decide": 8192 + 12 * bank.TRANSACTION_DESCRIPTION_LIMIT}
        fields = self.read_fields(limits.get(url.path, 8192))
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            result = {"saved": True}
            if url.path == "/api/bank/import":
                result = bank.import_csv(db, fields.get("account"), fields.get("csv"))
            elif url.path == "/api/bank/decide":
                bank.decide(db, fields)
            elif "deposit_id" in fields:
                bank.undo_deposit(db, fields["deposit_id"])
            else:
                bank.undo(db, fields.get("decision_id"))
            opening.check_dates(db)
            ledger.sync(db, url.path.split("/")[-1].capitalize() + " bank review")
        self.send_data(200, result)

    def send_data(self, status, body, mime="application/json", attachment=None, inline=False):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime if attachment or inline else mime + "; charset=utf-8")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if inline:
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; object-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        else:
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
            if self.command == "GET" and (url.path in PAGES or url.path in ("/", "/bank")):
                return self.send_data(200, page(url.path), "text/html")
            if self.command == "GET" and url.path in FILES:
                filename, mime = FILES[url.path]
                return self.send_data(200, (STATIC / filename).read_bytes(), mime)
            if url.path == "/api/bank" or url.path.startswith("/api/bank/"):
                return self.bank_request(url)
            if url.path != "/api/expenses":
                if url.path.startswith("/api/"):
                    return self.workflow_request(url)
                return self.send_data(404, {"error": "Page not found."})
            if self.command == "GET":
                month = parse_qs(url.query).get("month", [""])[0]
                with closing(sqlite3.connect(self.server.db_path)) as db, db:
                    db.execute("BEGIN")
                    data = report(db, month)
                return self.send_data(200, {**data, "demo": self.server.demo, "bank_review": True})

            fields = self.read_fields(128 * 1024)
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("BEGIN IMMEDIATE")
                if self.command == "POST":
                    record(db, fields)
                else:
                    key = fields.get("id")
                    if type(key) is not int or not 1 <= key < 2**63:
                        raise ValueError("Invalid expense number.")
                    if db.execute("""SELECT 1 FROM bank_decisions d JOIN bank_lines b ON b.decision_id=d.id
                                      JOIN cleared c ON c.line_id=b.id WHERE d.expense_id=?""", (key,)).fetchone():
                        raise ValueError("Reopen the statement before changing a cleared purchase.")
                    result = db.execute(
                        "UPDATE expenses SET category = ? WHERE id = ?",
                        (valid_category(fields.get("category"), db), key),
                    )
                    if not result.rowcount:
                        raise ValueError("Expense not found.")
                opening.check_dates(db)
                ledger.sync(db, "Change expense category" if self.command == "PATCH" else "Record purchase")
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
    parser.add_argument("--simulate-feed", action="append", nargs=2, default=[], metavar=("ACCOUNT", "FILE"),
                        help="Poll a fictional local JSON snapshot every 30 seconds in demo mode")
    options = parser.parse_args()
    if options.simulate_feed and not options.demo:
        parser.error("Use --demo for simulated connections.")
    if os.name == "posix":
        os.umask(0o077)
    folder = Path(os.environ.get("OPENBOOKS_DATA_DIR", Path.home() / ".local" / "share" / "openbooks"))
    path = folder / ("demo.sqlite3" if options.demo else "expenses.sqlite3")
    with ThreadingHTTPServer(("127.0.0.1", options.port), Handler) as server:
        initialize(path, options.demo)
        server.db_path, server.demo = path, options.demo
        server.watching = [account for account, _ in options.simulate_feed]
        for account, file in options.simulate_feed:
            if not Path(file).is_file():
                parser.error("Choose a regular simulated snapshot file.")
            feed.monitor(path, account, Path(file))
        print(f"OpenBooks at http://127.0.0.1:{server.server_port}  •  {path.resolve()}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
