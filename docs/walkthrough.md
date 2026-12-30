# Walk through a month in OpenBooks

This example uses only fictional records. You’ll match a receipt and a bank charge to one purchase, invoice two hours of work, and check a statement down to the cent.

Start [the demo](../README.md#try-the-demo). The sample month opens with 12 expenses totaling **$4,113.14**. If the total is different or you already reviewed some entries, [start a fresh demo](../README.md#start-a-fresh-demo). This leaves your earlier work intact.

**Working in two tabs?** If another tab changes the possible expense matches, selected billable time or invoice balance, OpenBooks asks you to refresh before saving. Check what was already recorded before trying again. Two purchases or payments can legitimately have the same amount.

## 1. Keep one purchase on the books

1. In **Receipts**, choose **Review** beside the $45 Figma receipt. Select the existing Figma expense and choose **Link expense**.
2. In **Bank review**, choose **Review** beside the $45 debit. Select **Match Figma**, then **Match expense**.
3. Return to **Expenses**. Spending stays at $4,113.14 because the receipt and the bank entry refer to the same purchase.

Check **Linked** to see whether the receipt matched an existing expense or created one. Older links can show **Link origin unknown**. If you link the wrong receipt, select **Unlink**. The expense remains in the books. A new receipt can also create an expense when there is no existing purchase to link. With several candidates, check the payee and description before choosing one.

## 2. Separate a transfer from a purchase

In **Bank review**, choose **Review** beside the $500 transfer out of Checking. Select **Link transfer with Savings**, then **Link transfer**. Both rows move to **Reviewed** together. There is no change to spending.

In **Rules**, find the Oak Street Cafe rule. It suggests Meals for a debit in Checking with that exact description. The comparison ignores capitalization and leading or trailing spaces. A credit or a different account will not trigger the rule.

Return to **Bank review** and choose **Create a new expense** for Oak Street Cafe. Keep the suggested Meals category and confirm. The $18.75 lunch brings the total to **$4,131.89**. Changing a rule later leaves saved purchases alone.

## 3. Bill two hours once

Under **Invoices**, select **Create invoice**. Check the Willow Studio entry and confirm. Two hours at $60 per hour gives a **$120 invoice**. Those minutes no longer appear under unbilled time.

Check entries in the order you want them on the invoice. Each selected entry shows its line number. To move a line to the end, uncheck it and select it again. Voiding an invoice keeps its original lines in place and returns the work to the unbilled list. Older invoices without saved positions keep their previous display order.

To add your own example, use **Log time**. Enter minutes and an hourly rate in US dollars. OpenBooks rounds each line to the nearest cent, with half a cent rounded up. An invoice can include several entries for the same customer.

Use **Customer** for whoever owes the invoice. If Fir Studio pays for two projects, enter Fir Studio on both entries. Put North or South in **Service customer** and the type of work, such as Design, in **Service name**. Both labels are optional and accept one line of up to 500 characters each. They appear when you choose work and review the invoice. Editing released work after a void leaves the original invoice labels intact.

Descriptions can contain up to 2,000 characters, including spaces and line breaks. If you paste more, the editor shows how much to remove and keeps your text available for correction. To record a deliberate blank, clear the field and select **Leave description blank**. The list and invoice show **No description** with the entry number. The saved description stays empty.

In **Create invoice**, enter an **Invoice reference** if the customer uses a specific number. Use a unique reference of up to 160 characters. OpenBooks trims spaces at the ends and keeps the local number alongside the reference. Opening and voided invoices keep their references reserved.

**Payment terms** can hold up to 500 characters on one line, such as “Net 15” or “First milestone”. Enter the agreed **Due date** separately. Aging uses that date. If you leave it empty, the invoice appears under **Missing due date** even when you entered terms.

The invoice list shows **Overdue** beside **Open** or **Partial** when a balance remains past its due date. The list uses your computer’s local date when it loads. A disputed invoice keeps its **Disputed** label. Viewing the list sends no reminders. For balances on a specific date, use **Aging**.

Choose **View** beside the Willow Studio invoice, then **Record payment**. Replace the suggested $120 with $50. Keep today’s date and leave **Deposit to** set to **Undeposited payments**. Choose **Record payment** to save. The customer now owes **$70**.

When one payment covers several open invoices for the same customer, choose **Apply to multiple invoices**. Enter the full amount received and each portion. Leave unused invoices blank. Check for **Fully allocated** before saving. Match the whole deposit once in Bank review. Undoing the payment from any of its invoices reverses every portion.

## 4. Match the deposit without applying a second payment

In **Bank review → Import CSV**, select Checking. Paste the two lines below and replace `YYYY-MM-DD` with the payment date shown on the invoice.

```csv
date,description,amount,id
YYYY-MM-DD,Willow Studio payment,50.00,willow-1
```

Confirm the import, review the credit and select the payment for Willow Studio. Choose **Match deposit**. The outstanding balance stays at **$70**. The deposit is evidence of the payment already entered.

For a separate payment that belongs directly in Savings, choose **Savings** under **Deposit to** when recording it. In **Reconcile**, select Savings. Look for a manual payment with its number and **No bank match**. It starts as **Uncleared**. Update its status when the bank confirms the payment. When the bank credit arrives, match it to that payment in **Bank review**. Reconcile the payment once, using a statement that covers both dates. If you already reconciled it, reopen the statement before matching.

Use **Unmatch** in **Reviewed** to return just the imported credit to review. The original payment stays in Savings and on its invoices. To remove that payment too, open the invoice and choose **Undo** after undoing any credit applications.

If the bank combines $60 from Oak Studio and $40 from Elm Studio into a single $100 credit, choose **Combine customer payments**. Check the names, payment numbers, dates and amounts against the deposit record. Select the two receipts and check for **Matches deposit** before choosing **Match payments**. If several sets add up to $100, use the payment references to identify the right set. Leave the row pending when the evidence is unclear.

Review starts with the same day. **Search within 7 days** looks in both directions for a single payment. For a combined deposit, it includes the deposit date and the preceding week. Open **Reviewed** to see the selected payments together. Clear the $100 credit once on the statement. Undoing a combined match unlinks all its payments and keeps their invoice balances unchanged. Reopen the statement before undoing a reconciled match.

If a bank credit arrives on January 31 and the recorded payment date is February 7, check the payment number, customer and dates before matching. An earlier payment for the same amount may also appear. If the evidence is unclear, leave the credit pending.

**Reviewed** keeps January 31 as the bank date. The register and income show the payment on February 7. The January statement lists the credit as outstanding. It can clear from February 7 onward. If the statement already includes the money in January, investigate the difference before closing.

You can unlink a deposit in **Reviewed**. To correct an invoice, unlink its deposits, undo its applied payments, then void it. The original invoice remains visible. Its time returns to the unbilled list for corrections.

## 5. Check the statement

In **Reconcile**, choose Checking and today’s date. Enter an opening balance of `1000.00`. Check these four entries.

| Entry | Change |
| --- | ---: |
| Figma | −$45.00 |
| Transfer to Savings | −$500.00 |
| Oak Street Cafe | −$18.75 |
| Willow Studio payment | +$50.00 |
| **Net change** | **−$513.75** |

Try an ending balance of `486.24`. The difference is one cent and finishing is disabled. Correct it to `486.25`, choose **Finish statement** and confirm with **Finish**. The next statement starts at that closing balance. Unchecked entries carry forward. With the four optional statement checks blank, history shows **Statement coverage unverified**. This exercise only checks the arithmetic. The [switching example](switching.md) uses a source count and gross totals.

Under **Entries to check**, choose the status beside an entry, select **Cleared** when the bank confirms it, then choose **Save status**. Use **Uncleared** for a known outstanding entry and **Unknown** when you lack evidence. Reviewed imports start as Unknown. Direct payments and the manually recorded side of card repayments start as Uncleared. A later match leaves the saved status in place.

Selecting a checkbox changes the statement calculation only. Finishing the statement marks its selected entries **Reconciled**. Reopening restores their prior clearing status. For example, a $32 credit on a finished statement is Reconciled. A confirmed $47 credit awaiting a statement is Cleared. A $15 repayment still outstanding on the card is Uncleared.

In **Bank review**, filter by the register status of each imported row. **Locked for editing** shows decisions protected by a statement. A transfer linked as a pair can be locked on both sides when only one account has been reconciled. Reopen statements newest first in the affected account before changing such a decision.

### Trace an entry after reopening

In **Reconcile**, expand a report under **Previously reopened**. Each row keeps its original amount and row number. Look for that same number in **Completed statements**. The session number identifies a particular close, even if you finished twice for the same date.

For example, suppose two $20 withdrawals both say Sweep. You reopen January and clear only the first withdrawal again. Its **Reconciled again** label gives the replacement session. The other withdrawal shows **Outstanding** if it is still reviewed, or **For review** if you undid the bank decision. If the replacement was also reopened, **Next reconciled** shows the first subsequent close and **Now** shows the current status.

**Row link unverified** means the saved details cannot establish a reliable match. Check the original statement before relying on it. This comparison uses local bank or card rows. Reports imported into History stay separate.

### Correct a reconciled expense

To correct just the category on a **Reconciled** expense, select the new category in Expenses. Check the purchase, statement and both categories. **Cancel** leaves everything unchanged. **Apply correction** moves the amount between expense categories on the original purchase date. Review the affected period in Reports and the adjustment in Books. The bank posting, statement balance and receipt links stay intact.

## 6. Trace the monthly total

In **Reports**, set **From** to the first of the current month and **Through** to today. Run the report and expand Meals. The $18.75 purchase should be there. Total recorded spending is **$4,131.89**.

The closing bank balance, spending total and outstanding invoice balance answer different questions. Sending money to Savings changes Checking without increasing spending. Matching a customer deposit confirms a payment without reducing what the customer owes a second time.
