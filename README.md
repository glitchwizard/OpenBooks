# <img src="static/book.svg" width="36" height="36" alt=""> OpenBooks

**Track business expenses on your own computer, without a subscription.** Record a payment, put it in a category and see where your money went each month. OpenBooks runs in your browser and keeps the records in a local SQLite file.

[Try the demo](#try-the-demo) · [What works today](#what-works-today) · [Your data](#your-data) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE.md)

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

### Try correcting a $25 purchase

Imagine you filed a design app under **Office supplies**. How do you fix it without recording the same purchase twice?

1. In the current month, select **Add expense**. Enter `Pixel Mill` as the payee and `25.00` as the amount. Leave today's date, choose **Office supplies** and select **Save expense**.
2. Find Pixel Mill in **Transactions**. Click its category and choose **Software**.
3. Check the category totals. Office supplies drops by $25 and Software goes up by $25. The monthly total stays the same. Click another month's bar and return to see the correction again.

A fresh demo starts with 12 purchases totaling $4,113.14 this month. After the example, you should see **13 expenses totaling $4,138.14**. The demo also includes the five preceding months. It saves your changes between runs, so repeat visits will reflect your earlier entries.

## What works today

OpenBooks is an early, single-user expense tracker. The longer-term goal is to give small businesses an open-source alternative to the parts of QuickBooks they rely on. **This version covers paid expenses only.**

| You can | Current limits |
| --- | --- |
| Record a payee, payment date, amount, category and optional description | Each payment uses US dollars and one of 12 fixed categories. |
| Correct the category directly in the transaction list | Check the other fields before saving. Only the category is editable and there's no delete action. |
| Compare months and see spending by category | Totals use the payment date and calendar month. The report covers spending only. |

There are no bank feeds, imports, reconciliation, invoices or financial statements. OpenBooks runs independently of QuickBooks and never connects to your company file.

## Your data

To start with a separate, empty expense list, run the following and open [127.0.0.1:8765](http://127.0.0.1:8765).

```sh
python3 openbooks.py
```

| Mode | Default file |
| --- | --- |
| Personal | `~/.local/share/openbooks/expenses.sqlite3` |
| Demo | `~/.local/share/openbooks/demo.sqlite3` |

`~` means your home folder. Set `OPENBOOKS_DATA_DIR` before starting the app to choose a different folder. To back up a file, stop the server first and copy the database somewhere private.

**Keep the server on a trusted computer.** It listens on the local loopback address. There is no sign-in or application-level database encryption. Keep the port private and use fictional records when sharing examples.

## Help shape OpenBooks

**Run the example and tell us where you got stuck.** If you keep books, describe one step you still need before you could rely on that monthly total. A fictional transaction and the result you expect are enough.

[Browse issues](https://github.com/glitchwizard/OpenBooks/issues) · [Report a problem or suggest a workflow](https://github.com/glitchwizard/OpenBooks/issues/new) · [Read the contributor guide](CONTRIBUTING.md)

Developers can run the tests with `python3 -m unittest discover -s tests -v`. The [contributor guide](CONTRIBUTING.md) maps the code and explains how to reproduce a problem without sharing financial records.

OpenBooks is an independent project released under the [MIT license](LICENSE.md). It is unaffiliated with Intuit.
