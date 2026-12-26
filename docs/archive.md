# Preserve the records and check the services

Use this checklist privately before a [switching rehearsal](switching.md). Keep the original downloads unchanged, outside the repository, on storage you control. Work on copies. Keep the source books available throughout the comparison.

## Build an inventory from the source

1. List every fiscal year, bank and card account, including retired accounts that had activity. Build a row for every expected statement period before downloading. For each export record its source, dates, cash or accrual basis when applicable, row or page count, identifiers, totals, file location and reviewer. Mark genuine gaps separately from periods with no activity.
2. Save the general ledger, journal, trial balance, balance sheet and profit and loss for each year and the closing period. Include the chart of accounts with types and parents, customers, vendors, transaction lists and the individual open invoices, credits and payment histories. Preserve tax, audit, time, non-posting and merchant records you still need. Ask your bookkeeper which records and retention periods apply.
3. Check [Intuit’s export options](https://quickbooks.intuit.com/learn-support/en-us/help-article/list-management/export-reports-lists-data-quickbooks-online/L1xleDrLp_US_en_US) for separate lists, non-posting items and attachments. Save [completed reconciliation reports](https://quickbooks.intuit.com/learn-support/en-us/help-article/export-reports/view-print-export-reconciliation-report/L1yNaVaOG_US_en_US) separately and retain the original statements from the financial institutions. Compare dates, counts, gross amounts, closing figures and outstanding items with the source. Check all pages and any filters.
4. Extract a copy, including an `attachments/` subfolder with the original documents in their original relative folders. Keep a second independent offline copy. Protect all copies and the inventory, which can reveal filenames and references. Use an empty destination for each new inventory.

## Compare two copies

From the OpenBooks source folder, substitute your own private paths. Keep the index **outside** both folders.

```sh
python3 archive_check.py inventory /private/path/original /private/path/index.json
python3 archive_check.py verify /private/path/restored /private/path/index.json
```

The first command records paths, byte counts and SHA-256 file fingerprints. It refuses to overwrite the index. The second compares a separate folder against that index. It reports missing, changed, unexpected and empty files. Symbolic links and unreadable folders stop the scan. A match verifies the copy only. The tool cannot read spreadsheet contents, prove the first export covered all dates or confirm that a PDF opens.

For files under `attachments/`, enter a verified source reference in `source` and the original purchase reference in `purchase` in the private JSON index. Keep the paths, byte counts and fingerprints intact. Use quoted text for references. Leave uncertain references empty. Check which IDs survive export against a known purchase before using them. If an ID is unavailable, record a verified source location or leave it pending. Verify again.

| Result | Action |
| --- | --- |
| Linked | Both references are present. Retrieve and open the original, then check it against the purchase. |
| Pending review | Check the vendor, reference, date, amount and underlying transaction. A receipt can be unreviewed in the source. |
| Duplicate | Identical bytes were seen earlier. Preserve both paths until you know what each supports. |
| Unsupported | Keep the original externally. The app accepts one PDF, JPEG or PNG up to 5 MB per expense. The inventory checks the file header and size only. |
| Missing, changed, unexpected or empty | Resolve the difference against an independent source and verify again. Never rebuild the index to hide a mismatch. |

Exit code 0 means the copy check found no flags, 1 means review is needed and 2 means the check could not finish. Keep a written disposition for every flag, including documents retained externally. The tool never writes to the books. Two $19 purchases on one date must keep separate references. A second document supporting the first purchase can use that same purchase reference in the index. Neither file is a reason to create another expense.

Open the second copy offline. Follow an older payment from the statement to its invoice and the year's ledger. Recompute each year-end balance and compare it with the original report. For a fictional exercise, use twelve monthly payments of $23 in year one and twelve of $24 in year two, starting at zero with no other activity. Expect $276 and $564. Remove one month **only from a disposable copy**. The inventory should name the missing file. If the month was absent from the very first export, only the independent period list and totals can catch it.

## Compare reviewed receipts with a separate register

A copy can match every downloaded file and still omit receipt 7 if the first download skipped it. Check the reviewed receipts for a known period against a register collected independently. Use a separate working folder for the reviewed attachments in scope. Keep the complete archive intact, including pending receipts and unrelated files.

1. Inventory the working folder as above. In the private index, enter each original attachment ID in `source`, the receipt ID in `receipt` and the linked purchase ID in `purchase`. Add `receipt` to older indexes. Leave the recorded fingerprints untouched.
2. Prepare a separate comma-separated file named `reviewed.csv` in UTF-8. Use one row per attachment. Keep leading zeros, repeated rows and the IDs exactly as issued. Use a SHA-256 fingerprint calculated from an independently retrieved original. Leave an unknown field empty. Copying the index into this file defeats the check.
3. Keep both files outside the working folders. Run the verification against the original download, then against the restored copy. Keep the output private.

For example, this fictional register has an attachment with a known purchase and an unknown fingerprint. The empty last field should produce `unverified sha256`.

```csv
receipt,attachment,purchase,sha256
r7,a7,p7,
```

```sh
python3 archive_check.py verify /private/path/original /private/path/index.json --receipts /private/path/reviewed.csv
python3 archive_check.py verify /private/path/restored /private/path/index.json --receipts /private/path/reviewed.csv
```

The check pairs records by unique attachment ID. Several documents may support the same purchase. If the same attachment ID appears twice in either source, review every occurrence against the register row numbers and file paths. A missing file, an extra document, a different purchase, conflicting evidence or an unknown ID keeps the result open. A matched receipt means the supplied identifiers and bytes agree. Verify the register’s dates, first and last pages, and coverage independently before relying on it.

## Review subscriptions and payment services separately

Use one row per service in a private register. Include the bookkeeping plan, payment processor, bank connections, integrations, recurring links, time tools and any other billed products. Check the billing owner, renewal date, actual last day of access, customer dependencies, uncompleted work, export location and responsible person. Give every row a decision of **keep**, **replace**, **retire** or **investigate**. An active listing alone does not establish current activity or cost.

For payments, check the merchant account, processor statements, active links and recurring instructions. Locate pending settlements, holds, fees, refunds, disputes, statements and tax forms. Decide who will access them after the switch. Read the separate Intuit guidance for [bookkeeping](https://quickbooks.intuit.com/learn-support/en-us/help-article/cancel-products-services/cancel-quickbooks-online-subscription-trial/L0MFTXlbw_US_en_US), [access to records](https://quickbooks.intuit.com/learn-support/en-us/help-article/access-permissions/happens-quickbooks-online-data-cancel/L6qDpbE1B_US_en_US) and [payments](https://quickbooks.intuit.com/learn-support/en-us/help-article/cancel-products-services/cancel-quickbooks-payments-subscription/L4wJIZbKy_US_en_US). Recheck terms for your own plan before acting.

For example, a customer pays $50 on January 31. Confirm the transaction with the processor and record the receipt once on January 31. Trace the February 2 settlement to its bank deposit. Search nearby dates to link the payment. Check the processor's refund process and continued access for a later customer refund. The merchant refund option in OpenBooks reduces a **purchase expense**. It cannot refund your customer.

### Check how deposits arrive

Compare actual settlement references with statement deposits. Do two customer receipts of $60 and $40 produce two identifiable credits, one $100 credit or $97 after a $3 fee? Check [how grouped deposits work](https://quickbooks.intuit.com/learn-support/en-us/help-article/bank-deposits/record-make-bank-deposits-quickbooks-online/L2BBZOPdr_US_en_US).

- With two separate credits, match each payment once. A separate $3 debit can be recorded once as an expense. Expect $100 received, $3 expense and $97 more cash. The deposit links leave both customer balances alone.
- A single $100 batch with a separate fee still needs a many-to-one link. A net $97 batch needs both payment references and evidence for the withheld $3. A future matching process would need to verify the components against the payout, clear the two receipts and account for that fee exactly once. Leave grouped deposits pending. Do not enter the deposit as additional income or guess the fee from the difference.
- If each actual deposit maps to one receipt, defer grouped matching. If settlement evidence is missing, keep this decision open. A setup screen does not establish how a processor settles.

## Try a month without a feed

Use another empty set of books. Start February 2024 with $100 in Checking, zero in Savings and a $100 equity credit. Use the [bank file columns](../README.md#import-a-file). Import the first two Checking rows, then another file with the second row repeated and the third row added. Import Savings separately.

| Account | Date | Description | Signed dollars | Stable ID |
| --- | --- | --- | ---: | --- |
| Checking | 2024-02-01 | Cafe | -12 | x |
| Checking | 2024-02-01 | Cafe | -12 | y |
| Checking | 2024-02-12 | Transfer | -50 | z |
| Savings | 2024-02-12 | Transfer | 50 | a |
| Savings | 2024-02-29 | Interest | 8.65 | b |

Expect five rows from six imported lines. Verify two separate lunches, one paired transfer and one interest credit. Checking should close at $26 with $74 out. Savings should close at $58.65 with $58.65 in. Check the two statements for the entire month, including days with no activity.

A download replaces the feed's delivery step. Budget time for each download, any conversion, duplicate review, missing-day checks and two statement comparisons. Record minutes for each step next to the same month's usual routine. Without stable identifiers, overlaps between different batches stay reviewable. Compare the actual statement before posting. If a period is missing, obtain the original file. If file preparation is unreliable or takes too long, keep the current process until the owner decides what must change. No bank connection or automatic posting is required for this exercise.
