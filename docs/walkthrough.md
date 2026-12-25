# Walk through a month in OpenBooks

This example uses only fictional records. You’ll match a receipt and a bank charge to one purchase, invoice two hours of work, and check a statement down to the cent.

Start [the demo](../README.md#try-the-demo) with a fresh database. The sample month opens with 12 expenses totaling **$4,113.14**. If you’ve already changed the demo, choose an unused directory for `OPENBOOKS_DATA_DIR` before launching. Leave the original directory in place.

**Working in two tabs?** If another tab changes the possible expense matches, selected billable time or invoice balance, OpenBooks asks you to refresh before saving. Check what was already recorded before trying again. Two purchases or payments can legitimately have the same amount.

## 1. Keep one purchase on the books

In **Receipts**, review the $45 Figma receipt. Select the existing Figma expense and choose **Link expense**. In **Bank review**, review the $45 debit and choose **Match Figma**. The receipt and the bank entry now refer to the same payment. Spending stays at $4,113.14.

If you link the wrong receipt, select **Unlink**. The expense remains in the books. A new receipt can also create an expense when there is no existing purchase to link. With several candidates, check the payee and description before choosing one.

## 2. Separate a transfer from a purchase

In **Bank review**, open the $500 transfer from Checking and link it with Savings. Both rows move to **Reviewed** together. There is no change to spending.

In **Rules**, find the Oak Street Cafe rule. It suggests Meals for a debit in Checking with that exact description. The comparison ignores capitalization and leading or trailing spaces. A credit or a different account will not trigger the rule.

Return to **Bank review** and choose **Create a new expense** for Oak Street Cafe. Keep the suggested Meals category and confirm. The $18.75 lunch brings the total to **$4,131.89**. Changing a rule later leaves saved purchases alone.

## 3. Bill two hours once

Under **Invoices**, select **Create invoice**. Check the Willow Studio entry and confirm. Two hours at $60 per hour gives a **$120 invoice**. Those minutes no longer appear under unbilled time.

To add your own example, use **Log time**. Enter minutes and an hourly rate in US dollars. OpenBooks rounds each line to the nearest cent, with half a cent rounded up. An invoice can include several entries for the same customer.

Open the Willow Studio invoice, select **Record payment**, enter $50 and keep today’s date. The customer now owes **$70**.

## 4. Match the deposit without applying a second payment

In **Bank review → Import CSV**, select Checking. Paste the two lines below and replace `YYYY-MM-DD` with the payment date shown on the invoice.

```csv
date,description,amount,id
YYYY-MM-DD,Willow Studio payment,50.00,willow-1
```

Confirm the import, review the credit and select the payment for Willow Studio. Choose **Match deposit**. The outstanding balance stays at **$70**. The deposit is evidence of the payment already entered.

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

Try an ending balance of `486.24`. The difference is one cent and finishing is disabled. Correct it to `486.25` and choose **Finish statement**. The next statement starts at that closing balance. Unchecked entries carry forward.

Only reviewed bank entries dated on or before the end date are selectable. A cleared entry is locked. To correct a past decision, reopen statements in reverse order for the affected account. For a transfer, check both accounts.

## 6. Trace the monthly total

In **Reports**, set **From** to the first of the current month and **Through** to today. Run the report and expand Meals. The $18.75 purchase should be there. Total recorded spending is **$4,131.89**.

The closing bank balance, spending total and outstanding invoice balance answer different questions. Sending money to Savings changes Checking without increasing spending. Matching a customer deposit confirms a payment without reducing what the customer owes a second time.
