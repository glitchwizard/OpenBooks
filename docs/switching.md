# Rehearse a month before switching

Start with a fictional business. You can check this example independently with a calculator. It uses the cash basis, a January fiscal year start and US dollars. Keep your current books authoritative during any private comparison. Do not send a second invoice, collect again or move funds for a rehearsal.

[Archive the source first](archive.md) · [Try the smaller demo](walkthrough.md) · [Installation](../README.md#try-the-demo)

## Start with empty books

From the folder containing `openbooks.py`, run the following in a macOS or Linux terminal. Keep this terminal open so the folder names remain available. Use temporary folders only for invented examples.

```sh
trial="$(mktemp -d)" && mkdir "$trial/before" "$trial/working" "$trial/restored"
OPENBOOKS_DATA_DIR="$trial/working" python3 openbooks.py --port 8781
```

Open [the empty books](http://127.0.0.1:8781/books). The sample demo already contains purchases, so it cannot take a new opening. On Windows, create three empty folders, set `$env:OPENBOOKS_DATA_DIR` to the working folder in PowerShell and run `py openbooks.py --port 8781`. Use File Explorer for the copies below, always with the server stopped.

## Map the accounts

In **Books → Accounts**, keep the built-in Checking and Savings accounts. Paste this block. Select **Preview accounts** and then **Confirm mapping**.

```csv
code,name,type,parent,active
card1,Company card,card,,yes
```

Choose stable codes for additional accounts. Use up to 40 letters, digits, hyphens or underscores, starting with a letter or digit. Keep the codes distinct even when capitalization changes. Use `bank`, `card`, `income`, `expense`, `asset`, `liability` or `equity`. For subaccounts, supply the parent's code of the same type. A parent and a child each keep their own activity. Compare individual balances without adding a parent's subtotal twice.

Convert a **copy** of the source list to these columns. Check duplicate warnings and resolve unknown types. Reuse the code to rename an account, or set active to `no` to retire it after review. Historical postings keep their codes. Reactivate a bank or card to reconcile it again. Built-in codes are reserved. Save your source-to-code mapping privately.

Stop with **Ctrl+C**. Make the pre-import copy and restart.

```sh
cp "$trial/working/expenses.sqlite3" "$trial/before/"
OPENBOOKS_DATA_DIR="$trial/working" python3 openbooks.py --port 8781
```

## Compare the opening

In **Books → Opening**, use **January 31, 2024** as the prior close. February 1 is the first day for new transactions. Paste the following as balances. Enter debits as positive, credits as negative and card debt as negative. The last column is required only for bank and card accounts.

```csv
account,balance,statement
Checking,940,1000
Savings,100,100
card1,0,0
Owner equity,-1040,
```

The January books include a $60 payment still absent from the bank statement. Paste it in the outstanding items field.

```csv
account,reference,amount
Checking,old-1,-60
```

Change the statement balance to `1000.01` and preview. The one-cent mismatch should stop the import. Restore `1000`, preview again and check each figure against the prior close. Checking should be $1,000 less $60, or $940. Confirm once. Repeating the same submission cannot add a second opening. Correct a wrong opening by [returning to the saved copy](#restore-and-check).

Use verified balance sheet accounts. Do not enter income, expenses or earlier bank activity again. For a midyear start, retain the earlier profit and loss report separately. The app does not reconstruct that part of the year. Choose a year boundary if you need a complete year in one file. Stop if the closing figures include an unsupported outstanding balance.

## Bring forward one customer and one purchase

1. In **Books → Aging**, expand **Bring forward an open invoice**. Enter Studio, reference `INV-12`, original amount $100, issue date January 1 and due date January 31, 2024. Enter “Net 30” under **Payment terms**. Leave this field blank when the original terms are unknown. Aging uses only the due date. Paste the earlier payment below and save.

   ```csv
   date,amount
   2024-01-20,30
   ```

2. In **Invoices**, view Studio and record a $20 payment dated February 10. Rerun Aging as of January 31 and February 15. Expect $70 current, then $50 in the 1–30 day group. The January payment belongs to the prior books. Review disputes and missing dates separately.
3. Under **Receipts**, add a $20 Paper receipt dated February 9. Attach a small fictional PDF, PNG or JPEG if available. Review it and create one **Other** expense. Its funding remains unassigned until the bank match.

### When a customer paid before the invoice

For an open invoice with an advance applied by the prior close, use four columns. Enter the receipt date first. Supply a verified application date for every row, on or after both receipt and invoice issue. Leave the deposit reference empty unless you can identify the matching outstanding bank item.

For example, in a separate February 29 opening, a customer paid $25 on January 29 toward a $90 invoice issued February 3. The credit was applied February 7.

```csv
date,amount,reference,applied_on
2024-01-29,25,,2024-02-07
```

Aging shows a $25 credit on January 31. On February 3 it shows the $90 invoice and a separate $25 credit. On February 7 the invoice has $65 due. The opening already includes cash received. Only record new collections after the close. Keep advances with unknown application dates separate for review.

### Bring forward unused customer credit

If a payment is already in opening cash and some credit was still unused at the close, enter that remainder once in **Books → Aging → Bring forward a customer credit**. Use the original payment reference, customer, receipt date and income account. Check the balance against the prior books. Leave out any portion already applied to a prior invoice.

For example, a customer paid $85 on January 29. After paying off a $60 invoice, $25 remained at the January 31 close. Bring forward $25. When the customer applies it to a $40 invoice on February 3, choose **Invoices → Apply credit** and enter February 3. Aging shows $25 in credit on January 31 and $15 due on February 3. The opening credit never appears as a new payment or bank match.

To correct a mistake, open each affected invoice and choose **Undo credit**. Once the full amount is available, choose **Remove** on the opening credit and enter the corrected details. The opening cash balance stays unchanged.

### Keep credit for a later invoice

Try this separate example in a practice file with no opening balance. Fir Studio pays $85 on January 29 for a $60 invoice.

1. In **Invoices**, open the invoice and select **Record payment**. Enter $85 and January 29. Check **Keep remainder as customer credit**, apply $60 and confirm the income account for the $25 remainder. Match the full $85 deposit once in **Bank review**.
2. Issue a $40 invoice to Fir Studio on February 3. Under **Available customer credit**, choose **Apply credit**. Select the new invoice, enter $25 and use February 3 if that is the verified application date.
3. Check **Books → Aging**. January 31 still shows $25 in credit. February 3 shows $15 due. Applying credit moves the $25 to the invoice income account if it differs. Payments received stays at $85.

To correct the application, open the second invoice and choose **Undo credit**. This returns $25 to available credit and leaves the deposit matched. To remove the entire payment, first undo all its credit applications and unlink its deposit.

## Review three files

In **Bank review → Import CSV**, import each block into the named account. Keep signed amounts. Reimport the first block and check that it adds nothing.

**Checking**

```csv
date,description,amount,id
2024-02-01,Earlier check,-60,a
2024-02-10,Studio,20,b
2024-02-11,Capital,150,c
2024-02-12,Draw,-40,d
2024-02-13,Paper,-20,e
2024-02-14,Card,-50,f
2024-02-15,Savings,-200,g
```

**Company card**

```csv
date,description,amount,id
2024-02-03,Shop,-80,h
2024-02-07,Return,15,i
2024-02-14,Card,50,j
```

**Savings**

```csv
date,description,amount,id
2024-02-16,Savings,200,k
2024-02-28,Interest,8.65,l
```

| Entry | Decision | Expected effect |
| --- | --- | --- |
| Earlier check | Clear opening item `old-1` | No second expense |
| Studio | Match the payment | $50 still due, no extra income |
| Capital and Draw | Contribution and withdrawal to Owner equity | $110 increase in equity before profit |
| Paper | Search within 7 days and match the existing expense | One $20 purchase dated February 9 |
| Card payment and Savings movement | Link each pair as a transfer. Widen the dates for Savings. | Two transfers, four bank rows, no spending |
| Shop and Return | Create an $80 Software expense. Record a $15 refund to Software. | $65 net card spending |
| Interest | Record income to Interest | $8.65 income |

When recording a refund, enter the payee if you know it. Leave it blank if the memo is all you have. In **Books → Journal**, check **Recorded name** alongside the original memo. The **Financials** export includes the name on both lines of the active entry. If you undo and record the refund again, the new name appears only on the new entry.

Check references before confirming. An equal amount can belong to another transaction. For one customer payment, **Search within 7 days** includes dates before and after the credit. If the payment is dated later, the register uses the payment date. The credit stays outstanding on a statement ending between those dates. For a [combined deposit](walkthrough.md#4-match-the-deposit-without-applying-a-second-payment), choose payments dated on the deposit day or up to seven days earlier.

If only one side of a card repayment has arrived, choose **Record card repayment** on the bank withdrawal or the card credit. Select the card paid or the bank that funded it. Enter the recorded name if known. Both balances change on the first row’s date. Spending and income stay the same. Check **Reconcile** in the other account for the repayment number and **No imported match**.

When the other row arrives, review it and choose **Match repayment** with the same number. Use **Search within 7 days** if the dates differ. Check the account, amount and references. A match preserves the original posting date. If that side has already been reconciled, reopen its statement before matching. In **Reviewed**, use **Unmatch** to release just the later row. To reverse the repayment, release the later match and reopen any statement that reconciled either side before undoing the first row.

If the original document says **Credit Card Credit**, choose **Record card credit** on the positive card row. Select the bank or equity account shown on the document. For example, a $36 Studio card credit against Checking reduces the card balance and Checking by $36 on the card date. Both registers show the same credit number and the imported reference when provided. Spending and income stay unchanged. Use **Record a refund** for a purchase return against an expense and **Record card repayment** for a payment. Leave the row pending if the source is unclear.

For a credit against equity, choose an account labeled **Equity**. For example, a $26 card credit against Owner equity keeps its credit number, date and reference on the card. Only the card appears in reconciliation. There is no bank withdrawal to match. Choose **Owner contribution** separately for an actual contribution.

If the equity line has its own description, enter it under **Equity line description**. Otherwise leave it blank. For example, keep **Studio reversal** as the imported memo and enter **Owner supplies return** on the equity line. Check **Reviewed**, expand the entry in **Books → Journal** and check the equity row in the **Financials** export. Undo preserves the description on the original and reversing equity lines. A corrected credit gets its own description.

For a credit against a bank, when the withdrawal arrives choose **Match card credit** after comparing the reference, date, accounts and amount. If both rows are pending, choose **Record card credit with** the correct account to record and match them together. Use **Search within 7 days** for different dates. Reconcile each account separately. **Unmatch** releases the bank evidence and keeps the credit. To undo the credit itself, reopen any affected statements and unmatch the bank row first.

Customer receipts go to **Undeposited payments** by default. If you chose a bank under **Deposit to**, check that register for the manual payment, its statement status and any later bank match. A register entry alone does not prove the bank processed it. A transfer crossing month-end stays in **Transfers in transit** between its two posting dates. Investigate each remaining balance. Leave unexplained rows pending.

## Close February

On **Reconcile**, enter February 1–29, 2024 for each account. Enter the count and both positive totals from the independent statement. Select each listed entry. Only here, enter the card opening and closing **amount owed as positive**.

| Account | Opening | Rows | Out or charges | In or credits | Closing |
| --- | ---: | ---: | ---: | ---: | ---: |
| Checking | 1,000.00 | 7 | 370.00 | 170.00 | 800.00 |
| Company card | 0.00 | 3 | 80.00 | 65.00 | 15.00 |
| Savings | 100.00 | 2 | 0.00 | 208.65 | 308.65 |

A missing $42 debit and $42 credit would leave the same closing balance. Check both totals, the count and the actual rows. If you omit all four coverage fields, the saved statement stays **unverified**. Explain outstanding rows, check excluded transactions in the source and verify each missing period independently. Check for late imports even after finishing. Reopen completed statements newest first if a correction is needed. A completed statement on either side locks a transfer linked as a pair. For repayments recorded from one row, a reconciled first row still allows matching the other side. The clearing status of each side stays independent.

In **Books → Financials**, run February 1–29. Look for $28.65 income, $85 expense and a **$56.35 loss**. Gross purchases in Expenses are $100. Reports deducts the $15 refund. Assets are $1,108.65, liabilities $15 and equity $1,093.65. The $50 still due is in Aging and has no place in cash collected.

Expand an account to trace the activity or use **Journal** to see both sides, original postings and reversals. Review any unassigned funding in **Accounts**. **Export reports** saves a private file with the basis, dates, totals and source entries. The trial balance is cumulative before closing income and expense accounts. The balance sheet separates prior results since opening from current calendar-year results. Align the source's closing convention before comparing.

Paste the independent trial balance in **Check the trial balance**. Both sides total $1,193.65. Change Checking to 799 and Savings to 309.65 to see two errors even though the totals still balance. Return to the original figures before continuing.

```csv
account,balance
Checking,800
Savings,308.65
card1,-15
Owner equity,-1150
Services,-20
Interest,-8.65
Software,65
Other,20
```

## Restore and check

Stop the server. Preserve the working copy. Start a separate copy with the same version.

```sh
cp "$trial/working/expenses.sqlite3" "$trial/restored/"
OPENBOOKS_DATA_DIR="$trial/restored" python3 openbooks.py --port 8781
```

Reload and verify the same reports to the cent. Open the Paper receipt and download its file. Trace a transfer to both bank rows, Studio's payment to the deposit and the Checking statement to its seven entries. [Verify the separate archive](archive.md) with a second copy. A missing document or unexplained cent stops the decision.

For rollback, stop again. Copy the untouched pre-import file into a fresh folder. Start that copy and confirm the chart is present with no opening or activity.

```sh
mkdir "$trial/rollback" && cp "$trial/before/expenses.sqlite3" "$trial/rollback/"
OPENBOOKS_DATA_DIR="$trial/rollback" python3 openbooks.py --port 8781
```

For a real decision, use a private durable folder and a complete month on identical dates and reporting basis. Keep a variance list with the account or reference, expected amount, actual amount, cause, owner and resolution. Require zero unexplained differences, recoverable originals, all pending items explained and a decision on each connected service. The owner decides whether to switch.

## Preserve original classifications

In **Books → Accounts**, optionally add two columns to the mapping. Keep the source ID stable when an account changes names. The report section normally matches the type. Use `other_income` or `other_expense` to keep these outside operating profit.

```csv
code,name,type,parent,active,source_id,section
opsfees,Fees,expense,,yes,45,expense
otherfees,Fees,expense,,yes,46,other_expense
```

Parents and children need the same section. Select the original income account on each time invoice or opening invoice. Inspect **Books → Financials** and expand each account to check the underlying entries. Changing a mapping can affect historical presentation. Verify both years and keep the original report. **Activity** records the before and after values.

## Clear a collection across the opening

Suppose a customer paid $60 of a $100 invoice before the opening. The bank posted the $60 the next day. The prior bank statement says $100, the book balance says $160, and the $60 is already recognized. Include the outstanding bank item `Checking,incoming,60` under the opening's `account,reference,amount` header.

In **Books → Aging**, bring forward the invoice and supply the earlier payment using its outstanding reference.

```csv
date,amount,reference
2024-01-31,60,incoming
```

Only link a reference verified against the original payment. The two-column format still works when settlement is unknown. Check the invoice on the bank row before choosing **Clear item**. It should still have $40 due. The deposit adds no income. Recording the remaining $40 later adds $40 of income. Use [History](history.md) for fully settled earlier invoices.

## Simulate a bank update

Use fictional data only. Save this text as `sample-feed.json` outside the checkout.

```json
{"start":"2024-02-01","end":"2024-02-29","csv":"date,description,amount,id\n2024-02-02,Sample parts,-25,one"}
```

Start a fresh demo from the project folder with the path to that file.

```sh
OPENBOOKS_DATA_DIR="$(mktemp -d)" python3 openbooks.py --demo --port 8780 --simulate-feed Checking /path/to/sample-feed.json
```

Refresh **Bank review** after the first poll. The simulator reads the local file every 30 seconds. It never connects to a bank. Only demo mode accepts the flag. Each snapshot declares an inclusive interval and must supply stable bank IDs. Use `"csv":null` only for a confirmed empty interval.

Move the fictional file aside for one poll and refresh to see the failure. Restore it with a second $25 row using a new ID. Refresh after the next poll. The original row retains its decision, and the second row appears separately. A changed amount under the first ID rejects the batch. Coverage shows the last successful range and gaps between supplied intervals. It cannot establish whether dates outside that range are complete. Provider selection, access, cost and real bank coverage remain open.
