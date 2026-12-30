# <img src="static/book.svg" width="36" height="36" alt=""> OpenBooks

**Keep your books on your own computer, without a subscription.** Track spending, match receipts and bank entries, reconcile statements and turn billable time into invoices. OpenBooks runs in your browser and keeps the records in a local SQLite file.

[Try the demo](#try-the-demo) · [Bank review](#bank-review) · [Explore history](docs/history.md) · [Walk through a month](docs/walkthrough.md) · [Rehearse a switch](docs/switching.md) · [Your data](#your-data) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE.md)

![Example of correcting a $25 purchase. Office supplies falls by $25, Software rises by $25 and the monthly total stays at $4,138.14.](docs/expense-example.svg)

## Try the demo

You need a recent browser and Python 3.10 or newer with SQLite. No Python packages or accounts are required. [Receipt suggestions](docs/history.md#correct-a-pending-receipt) can use optional tools on your computer.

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

Choose **Leave pending** if you aren't sure. Suggestions start with the exact date and amount. **Search within 7 days** widens the dates for purchases, transfers and individual payments. Compare the references and dates before choosing one. A transfer also needs the opposite sign in the other account. Confirming a match associates an existing expense with the selected bank account. A new demo waits for your decisions. If you enable automatic posting in Rules, qualifying new imports with stable bank IDs can post immediately.

If two transfers look alike, compare the **Imported ID** and original bank text on each choice with your statement. **Bank #** identifies the row in OpenBooks and remains available when the file has no `id` column. Reviewed transfers and the undo prompt show both bank references. Leave the rows pending if you cannot tell which ones belong together.

If only one bank has reported a transfer, choose **Record transfer** and confirm the other bank account. OpenBooks updates both balances on the first entry’s date. **Reviewed** shows **Awaiting bank match**. When the opposite entry arrives, choose **Match recorded transfer** to link it without posting again. Use **Unmatch** on that later entry to correct the link. The transfer stays in the books. If the opposite entry is already available within seven days, use the matching options instead.

**Reviewed → Undo** releases an existing expense without changing it. Undoing two entries reviewed together returns both to review. To reverse a transfer recorded from one entry, unmatch any later entry first. Undoing a newly created expense asks for confirmation and removes that expense, including later category changes. Unlink any attached receipt first. Reopen the relevant statement before changing a cleared entry.

### Import a file

Choose **Import CSV**, select an active bank or card account, then choose a file or paste its contents. Try the following fictional example in the demo.

```csv
date,description,amount,id
2026-05-01,Studio rent,-1200.00,example-1
2026-05-02,"Paper, ink and pens",-19.95,example-2
```

- Expense descriptions, item descriptions and bank transaction descriptions accept up to 2,000 characters each. Longer descriptions produce an error. Original bank text has a separate 500-character limit.
- For standalone income or a transfer from a bank account to a card, enter a **Recorded name** if known (up to 100 characters). Leave it blank if unknown. The repayment shares one name across both sides. This creates no customer or invoice.
- With **Create a new expense**, enter an optional **Expense line description** to record one item for the full purchase amount. For example, a $15.50 debit can have a blank memo, “Counter sale” as the bank text and “Paper order” as its item. Leave the field empty to skip the item. The memo and bank text stay unchanged.
- For standalone income, enter an optional **Income line description** of up to 2,000 characters during review. It describes what the deposit paid for and leaves the original memo untouched.
- In **Books → Financials → Export reports**, the journal includes separate columns for the expense description, bank description, original bank text, income line description and recorded name on current entries. Reversed entries retain their posted memo without later matching details.
- Use the column names above. The `id` and `bank_text` columns are optional. Keep original bank text distinct from the displayed description. Dates use `YYYY-MM-DD`. Money out is negative and money in is positive. Use plain dollar amounts with at most two decimal places. Files must be UTF-8, up to 1,000 transactions and 256 KB.
- A blank description requires a stable `id`. For a debit, including a card charge, also supply the original `bank_text`. **No description** is a display label. The original field stays empty and the row waits for manual review even if a rule matches the bank text. Matching an existing expense keeps its description separate.
- Use a stable, unique bank transaction ID when available. OpenBooks skips known IDs for the same account. Conflicting details or a malformed row stop the entire import.
- Without IDs, reimporting the same batch in a different order still adds nothing. Different batches can overlap. OpenBooks keeps repeated rows for review because two identical purchases can be real. Check flagged rows before creating expenses.
- Check the account code before importing. Imported rows persist locally and there is no batch removal. Card charges are negative. Repayments on the card and merchant refunds are positive. Review credits individually before recording income, owner funding or a refund.
- For a second bank or a card, open **Books → Accounts** and [map a stable code](docs/switching.md#map-the-accounts). To start with existing balances, use empty books and verify the prior close **before** importing bank activity.

### Try a rule safely

Use **Rules → Test bank rules** to try a description without posting. You can also [compare the results with rules saved in History](docs/rules.md) and check unavailable activity periods.

In **Rules → + Bank rule**, give a Checking rule priority 10, select money in, and test whether the description contains `interest earned`. Choose income and the Interest account. Leave automatic posting unchecked. Import a fictional $6 credit with that description and a stable ID. Check the suggestion in **Bank review** before recording anything.

Lower numbers run first. Exact and contains conditions ignore case. A bank text condition needs the original `bank_text` field. Choose the destination separately. A description that mentions a transfer might describe a movement in owner equity. By default an automatic transfer waits for the opposite entry in the other account. For transfers between two bank accounts, you can [record the first entry automatically](docs/rules.md#record-the-first-bank-entry-automatically) and match the other one later.

Automatic posting requires a separate opt-in for each rule. Edits leave old imports alone. Overlapping rules, possible matches, duplicate candidates, missing bank IDs and dates covered by a completed statement stay in review. A unique transfer counterpart can arrive later. Find the rule on the reviewed entry and inspect **Activity** for changes. Undoing a decision keeps its history. Category suggestions still require confirmation.

**Developers** can [simulate a local connection](docs/switching.md#simulate-a-bank-update) without a provider or credentials.

## What works today

OpenBooks is an early, single-user bookkeeping app for small businesses. The goal is an open-source alternative to the everyday parts of QuickBooks.

| You can | Current limits |
| --- | --- |
| Record a payment date, amount and category with an optional payee and description | Leave the payee blank in Expenses or Bank review if unknown. **Unknown payee** is a display label. The stored name stays blank. Each purchase uses US dollars and one expense account. |
| Correct the category directly in the transaction list | Only the category is editable. Manual expenses cannot be deleted. |
| Match imported rows and link transfers | One bank row per side. Search up to seven days from the posting date. Invoice and purchase matches need confirmation. A transfer rule can pair a unique counterpart. |
| [Review and correct a receipt](docs/history.md#correct-a-pending-receipt) | Check local suggestions for the vendor, date and total against the original. Find expenses up to seven days either way. Confirm one purchase and keep both dates. |
| [Find pending vendor bills](docs/history.md#inspect-a-pending-bill) | Inspect documents from a prepared package. They stay separate from paid expenses. No payment or scheduling. |
| Suggest a category for repeating purchases | Rules match an exact debit description in one account. You confirm each new expense. |
| Inspect earlier records and compare a restored copy | [History](docs/history.md) accepts prepared JSON. Its register stays separate from the journal. Open, incomplete or zero-value time stays out of billing. |
| Trace local changes | Activity begins when tracking is installed. Manual identifies an action in this single-user app. It cannot identify the person at the keyboard. |
| Reconcile a statement | Verify the dates, row count and gross totals independently. Only the latest statement in each account can be reopened. Its [original rows](docs/walkthrough.md#trace-an-entry-after-reopening) show the next close and current status. |
| Keep several items in one category | In **Add expense**, enter the purchase total and choose **Add items**. Give each item a description and a positive amount. The amounts must add up to the total. The spending report shows each item, including repeats, under one payment. Match the full purchase once in Bank review and once in Receipts. |
| Record a purchase refund | In **Bank review**, select **Record a refund**, choose the original expense category and enter the payee if known. Reports shows the payee, description and original bank text separately. Earlier refunds keep a blank payee. |
| Explain expenses paid personally by an owner | Run **Reports**, then [compare spending in History](docs/history.md#compare-spending-funded-through-equity). Inspect each original entry and the remaining difference without creating a bank payment. |
| Compare months and trace spending by category | Expenses shows gross purchases. Reports subtracts recorded refunds. Neither counts transfers or customer payments. |
| [Invoice time and record full or partial payments](docs/walkthrough.md#3-bill-two-hours-once) | Split one payment across open invoices or [keep the remainder as customer credit](docs/switching.md#keep-credit-for-a-later-invoice). [Match one deposit to several payments](docs/walkthrough.md#4-match-the-deposit-without-applying-a-second-payment) when the amounts add up exactly. |
| Bring forward open invoices and view aging | Enter prior payments and due dates separately. Review missing due dates and disputes. |
| Map accounts and enter verified opening balances | Start in empty books. Prepare the account and balance files manually. Keep the original records. |
| Inspect a balanced journal and export cash-basis reports | [History](docs/history.md#cash-reports-from-a-journal) uses linked collections, unapplied receipts and verified fiscal openings. Review exclusions, aging and each account against independent records. Working books use calendar years and USD. |

**Considering a switch?** [Preserve a readable archive](docs/archive.md), [compare reviewed receipts](docs/archive.md#compare-reviewed-receipts-with-a-separate-register) and [try a fictional month](docs/switching.md). The example follows a prior check, a card refund, a transfer and a customer payment through three statements and a restored copy. Compare your own books privately before relying on the results.

OpenBooks runs independently of QuickBooks. It has no live bank feed or company sync. It cannot send invoices, process payments, match payouts with withheld fees, file taxes or produce accrual reports.

## Your data

To start with a separate, empty expense list, run the following and open [127.0.0.1:8765](http://127.0.0.1:8765).

```sh
python3 openbooks.py
```

| Mode | Default file |
| --- | --- |
| Personal | `~/.local/share/openbooks/expenses.sqlite3` |
| Demo | `~/.local/share/openbooks/demo.sqlite3` |

`~` means your home folder. Set `OPENBOOKS_DATA_DIR` before starting the app to choose a different folder. Receipt attachments are stored inside the database. Stop the server and copy the file somewhere private before upgrading. On first start the app upgrades the database and creates journal entries for existing activity. Review **Books → Accounts → Review funding** for purchases with no funding account. A statement opening alone does not create a ledger balance. Refresh open tabs after upgrading.

**Keep the server on a trusted computer.** It listens on the local loopback address. There is no sign-in or application-level database encryption. Keep the port private and use fictional records when sharing examples.

## Help shape OpenBooks

**What would make you question the total?** If you keep books, [share a made-up transaction](CONTRIBUTING.md#share-a-bookkeeping-example) and the result you expect. You can contribute without installing OpenBooks or writing code. Keep your real records private.

[Browse issues](https://github.com/glitchwizard/OpenBooks/issues) · [Report a problem or suggest a workflow](https://github.com/glitchwizard/OpenBooks/issues/new) · [Read the contributor guide](CONTRIBUTING.md)

Developers can run the tests with `python3 -m unittest discover -s tests -v`. The [contributor guide](CONTRIBUTING.md) maps the code and explains how to reproduce a problem without sharing financial records.

OpenBooks is an independent project released under the [MIT license](LICENSE.md). It is unaffiliated with Intuit.
