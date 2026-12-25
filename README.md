# <img src="static/book.svg" width="36" height="36" alt=""> OpenBooks

**Keep your books on your own computer, without a subscription.** Track spending, match receipts and bank entries, reconcile statements and turn billable time into invoices. OpenBooks runs in your browser and keeps the records in a local SQLite file.

[Try the demo](#try-the-demo) · [Bank review](#bank-review) · [Walk through a month](docs/walkthrough.md) · [Your data](#your-data) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE.md)

![Example of correcting a $25 purchase. Office supplies falls by $25, Software rises by $25 and the monthly total stays at $4,138.14.](docs/expense-example.svg)

## Try the demo

You need a recent browser and Python 3.10 or newer with SQLite. There are no packages to install or accounts to create.

1. Choose **Code → Download ZIP** at the top of this branch or clone it. Extract the archive if needed and open a terminal in the folder containing `openbooks.py`.
2. Start the demo and keep the terminal open.

   ```sh
   python3 openbooks.py --demo --port 8766
   ```

3. Visit [127.0.0.1:8766](http://127.0.0.1:8766). Look for **Sample data**. Press **Ctrl+C** in the terminal when you're done.

On Windows, use `py` in place of `python3` if you use the Python launcher.

**Pick one example to start.** [Correct a $25 purchase](#try-correcting-a-25-purchase) or [walk through a month of bookkeeping](docs/walkthrough.md). Both start with 12 purchases totaling $4,113.14. OpenBooks saves your changes. If you already tried one example, [start a fresh demo](#start-a-fresh-demo) for the other.

### Start a fresh demo

Run one of these commands from the folder containing `openbooks.py`. Each run uses a new temporary folder. Your saved demo and personal records stay where they are.

**macOS or Linux**

```sh
OPENBOOKS_DATA_DIR="$(mktemp -d)" python3 openbooks.py --demo --port 8780
```

**Windows with the Python launcher**

```powershell
py -c "import os, tempfile, openbooks; os.environ['OPENBOOKS_DATA_DIR'] = tempfile.mkdtemp(); openbooks.main()" --demo --port 8780
```

Open [127.0.0.1:8780](http://127.0.0.1:8780) and check for **Sample data** and **$4,113.14**. Stop this copy with **Ctrl+C** before running the command again. Use fictional records only. Your operating system may clear the temporary folder.

### Try correcting a $25 purchase

Imagine you filed a design app under **Office supplies**. How do you fix it without recording the same purchase twice?

1. In the current month, select **Add expense**. Enter `Pixel Mill` as the payee and `25.00` as the amount. Leave today's date, choose **Office supplies** and select **Save expense**.
2. Find Pixel Mill in **Transactions**. Click its category and choose **Software**.
3. Check the category totals. Office supplies drops by $25 and Software goes up by $25. The monthly total stays the same. Click another month's bar and return to see the correction again.

A fresh demo starts with 12 purchases totaling $4,113.14 this month. After the example, you should see **13 expenses totaling $4,138.14**. The demo also includes the five preceding months. It saves your changes between runs, so repeat visits will reflect your earlier entries.

## Bank review

Open **Bank review** in the demo. Four fictional bank entries are waiting. Watch what happens to your current month's spending as you review them.

| Bank entry | What to do | Change in spending |
| --- | --- | ---: |
| $45 Figma charge | Select **Review**, choose the existing Figma expense and confirm the match. | $0 |
| $500 out of Checking and $500 into Savings | Review either side and confirm the transfer. Both entries move to **Reviewed** together. | $0 |
| $18.75 at Oak Street Cafe | Choose **Create a new expense**, select **Meals** and confirm. | +$18.75 |

Choose **Leave pending** if you aren't sure. Suggestions use the exact date and amount. A transfer also needs the opposite sign in the other account. Confirming a match associates an existing expense with the selected bank account. No decisions happen automatically.

**Reviewed → Undo** releases an existing expense without changing it. Undoing a transfer returns both entries to review. Undoing a newly created expense asks for confirmation and removes that expense, including later category changes. Unlink any attached receipt first. Reopen the relevant statement before changing a cleared entry.

### Import a file

Choose **Import CSV**, select Checking or Savings, then choose a file or paste its contents. Try the following fictional example in the demo.

```csv
date,description,amount,id
2026-05-01,Studio rent,-1200.00,example-1
2026-05-02,"Paper, ink and pens",-19.95,example-2
```

- Use the column names above. The `id` column is optional. Dates use `YYYY-MM-DD`. Money out is negative and money in is positive. Use plain dollar amounts with at most two decimal places. Files must be UTF-8, up to 1,000 transactions and 256 KB.
- Use a stable, unique bank transaction ID when available. OpenBooks skips known IDs for the same account. Conflicting details or a malformed row stop the entire import.
- Without IDs, reimporting the same batch in a different order still adds nothing. Different batches can overlap. OpenBooks keeps repeated rows for review because two identical purchases can be real. Check flagged rows before creating expenses.
- Each account label represents one account. Check the label before importing. Imported rows persist locally and there is no batch removal. Credits can match a transfer or a recorded invoice payment. Other credits stay pending.

## What works today

OpenBooks is an early, single-user bookkeeping app for small businesses. The goal is an open-source alternative to the everyday parts of QuickBooks.

| You can | Current limits |
| --- | --- |
| Record a payee, payment date, amount, category and optional description | Each payment uses US dollars and one of 12 fixed categories. |
| Correct the category directly in the transaction list | Only the category is editable. Manual expenses cannot be deleted. |
| Match imported rows and link transfers | One checking account and one savings account. A posting date that differs from the payment date prevents a match. |
| Link a receipt to a purchase | Enter the details manually. One receipt per expense. Optional PDF, JPEG or PNG up to 5 MB. |
| Suggest a category for repeating purchases | Rules match an exact debit description in one account. You confirm each new expense. |
| Reconcile a statement | Select reviewed entries and finish at zero difference. Only the latest statement for each account can be reopened. |
| Compare months and trace spending by category | Reports include paid expenses in a selected date range. They exclude transfers and customer payments. |
| Invoice time and record partial payments | Each invoice groups unbilled minutes for one customer. A deposit matches one payment of the same date and amount. |

OpenBooks has no live bank connection. It does not send invoices, process payments, file taxes or produce full financial statements. It runs independently of QuickBooks and never connects to your company file.

## Your data

To start with a separate, empty expense list, run the following and open [127.0.0.1:8765](http://127.0.0.1:8765).

```sh
python3 openbooks.py
```

| Mode | Default file |
| --- | --- |
| Personal | `~/.local/share/openbooks/expenses.sqlite3` |
| Demo | `~/.local/share/openbooks/demo.sqlite3` |

`~` means your home folder. Set `OPENBOOKS_DATA_DIR` before starting the app to choose a different folder. Receipt attachments are stored inside the database. Stop the server and copy the file somewhere private before upgrading. When you start the new version it adds missing tables and columns and keeps existing records. Refresh any open tabs after upgrading.

**Keep the server on a trusted computer.** It listens on the local loopback address. There is no sign-in or application-level database encryption. Keep the port private and use fictional records when sharing examples.

## Help shape OpenBooks

**What would make you question the total?** If you keep books, [share a made-up transaction](CONTRIBUTING.md#share-a-bookkeeping-example) and the result you expect. You can contribute without installing OpenBooks or writing code. Keep your real records private.

[Browse issues](https://github.com/glitchwizard/OpenBooks/issues) · [Report a problem or suggest a workflow](https://github.com/glitchwizard/OpenBooks/issues/new) · [Read the contributor guide](CONTRIBUTING.md)

Developers can run the tests with `python3 -m unittest discover -s tests -v`. The [contributor guide](CONTRIBUTING.md) maps the code and explains how to reproduce a problem without sharing financial records.

OpenBooks is an independent project released under the [MIT license](LICENSE.md). It is unaffiliated with Intuit.
