# Contributing to OpenBooks

You can help by checking a total, improving a confusing step or submitting a small fix. Start with the [fictional expense walkthrough](README.md#try-correcting-a-25-purchase). You don't need a bank account or an accounting subscription to try it.

## Pick a place to start

| If you… | Try this |
| --- | --- |
| Keep the books | Walk through a month with invented purchases. Describe what you'd double-check before trusting the total. |
| Like finding bugs | Add a payment on December 31 and another on January 1. Switch months, reload the page and check that each amount belongs to just one month. |
| Write documentation | Follow the setup steps on your computer. Suggest the exact wording that would have saved you a search. |
| Write code | Read the tests, reproduce a reported problem with fictional data and add a regression test with the fix. |

[Search existing issues](https://github.com/glitchwizard/OpenBooks/issues) before opening a new one. For a **new feature**, describe the problem and wait for the maintainer to agree on the behavior and scope before implementing it. A suggestion is an invitation to discuss the work.

## Share a bookkeeping example

You can help without running the app. Think of a transaction you would want to double-check. Make up the names, dates and amounts. [Open a GitHub issue](https://github.com/glitchwizard/OpenBooks/issues/new) with a short title and three details.

| What to include | A fictional example |
| --- | --- |
| What happened | I paid $12 for lunch on Monday and bought the same lunch on Tuesday. |
| What appeared in the records | My bank lists both $12 charges on Tuesday. I already recorded Monday’s lunch from a receipt. |
| What you expect | I spent $24. I want to keep both lunches and avoid counting Monday’s twice. |

In Bank review, try the exact date first and then **Search within 7 days**. Check which of the two purchases remains unmatched. If you’ve tried your example, include what the app showed. Leave out bank files, receipts, screenshots of live accounts and customer information.

## Give us a reproducible example

[Open an issue](https://github.com/glitchwizard/OpenBooks/issues/new) with one problem, the steps to reproduce it, the result you expected and what happened instead. Include your operating system, browser and Python version for setup problems.

For example, a useful test case for a month boundary would read like this.

> I entered a fictional $10 payment on December 31 and a $4 payment on January 1. I expect December to increase by $10 and January by $4. Changing the January category should leave both monthly totals alone.

This describes expected behavior. If you see something else, include the actual totals from your fictional example.

**GitHub is public.** Keep financial records, customer and vendor details, receipts, bank exports, database files and login information out of issues and pull requests. Recreate the problem with made-up data. Keep screenshots, recordings and test output out of commits.

## Run it locally

Fork the repository, clone your fork and open the project directory. Use Python 3.10 or newer with SQLite and a recent browser. The server and tests use the Python standard library.

```sh
python3 -m unittest discover -s tests -v
python3 openbooks.py --demo --port 8766
```

Open [the demo](http://127.0.0.1:8766) and check for **Sample data**. The tests use temporary databases and a local server on an available port. The interactive demo keeps changes. For a clean run, [start a fresh demo](README.md#start-a-fresh-demo).

## Find the right file

| File | Responsibility |
| --- | --- |
| [openbooks.py](openbooks.py) and [expenses.py](expenses.py) | Local server, expense validation, SQLite storage and monthly totals in integer cents |
| [chart.py](chart.py), [opening.py](opening.py) and [ledger.py](ledger.py) | Account identity, opening checks, balanced entries, reversals and cash-basis reports |
| [history.py](history.py) and [source_checks.py](source_checks.py) | Non-posting import, source identity, relationship checks and independent comparison |
| [automation.py](automation.py), [activity.py](activity.py) and [feed.py](feed.py) | Bank decisions, change history and simulated updates |
| [tests/test_documents.py](tests/test_documents.py) | Receipt corrections, stale decisions, document preservation and pending vendor bills |
| [tests/test_parity.py](tests/test_parity.py) and [tests/test_history.py](tests/test_history.py) | Restore checks, stale imports, automatic posting safeguards and historical statements |
| [archive_check.py](archive_check.py) | Offline inventory and independent copy checks |
| [static/books.js](static/books.js) | Mapping, journal, opening, aging, financial statements and CSV export |
| [tests/test_books.py](tests/test_books.py) and [tests/test_archive.py](tests/test_archive.py) | Period boundaries, file overlap, balanced reports and restore checks |
| [bank.py](bank.py) | Bank file validation, match candidates and reversible review decisions |
| [receipts.py](receipts.py) | Receipt files, purchase links and category rules |
| [statements.py](statements.py) | Reconciliation and spending by date range |
| [billing.py](billing.py) | Billable time, invoicing, payments and deposit links |
| [fields.py](fields.py) | Shared validation for account names, record numbers and selections |
| [sample.py](sample.py) | Fictional expenses, bank entries, receipt, rule and billable time |
| [static/index.html](static/index.html) and [static/styles.css](static/styles.css) | Page structure, forms and layout |
| [static/app.js](static/app.js) | Month selection, category totals, charts, shared browser requests and formatting |
| [static/bank.html](static/bank.html), [static/bank.css](static/bank.css) and [static/bank.js](static/bank.js) | Import and bank review screens |
| [static/work.html](static/work.html), [static/work.css](static/work.css) and [static/work.js](static/work.js) | Receipt review, rules, statements, reports and invoice screens |
| [tests/test_openbooks.py](tests/test_openbooks.py) | Storage, validation, bank review and local server tests |
| [tests/test_workflows.py](tests/test_workflows.py) | Cross-workflow totals, corrections, reconciliation locks and concurrent payments |

## Send a pull request

Keep the change focused. Link the related issue, explain what changed for someone using the app and give reviewers steps with expected results. Say which checks you ran and where you still need help testing. For a money calculation, give the exact expected amount in cents. For a documentation change, follow the revised instructions once before submitting.

A human maintainer reviews and merges changes. OpenBooks uses the [MIT license](LICENSE.md).
