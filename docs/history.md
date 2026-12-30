# Inspect a company history without posting it twice

[Try the demo](../README.md#start-a-fresh-demo) · [Opening balances](switching.md) · [Preserve your originals](archive.md) · [Coverage tracker](https://github.com/glitchwizard/OpenBooks/issues/17)

An opening balance tells you how much was in an account on a date. It cannot tell you which purchase a receipt belongs to. **History** keeps earlier records in a separate library in the same local database. **Books** reports the opening and the activity you enter after it. The two views never add their totals together.

OpenBooks accepts the structured format below. It does not sign in to Intuit or convert a standard QuickBooks download. A spreadsheet may omit source IDs, payment allocations or original documents. Keep those gaps open. Never guess links from amounts, dates or names. Keep private source files outside the repository.

## Try an example

Start a fresh demo and save this example as `shop.json` outside your checkout. A shop charged $19 to a card. The purchase and its bank posting have different dates.

```json
{
  "source": "Example shop",
  "records": [
    {"id":"account:card","name":"Store card","section":"card","active":true},
    {"id":"account:parts","name":"Parts","section":"expense","active":true},
    {"id":"vendor:7","name":"Sample shop"},
    {"id":"entry:101","date":"2024-01-31","kind":"purchase","description":"Lamp parts","party":"vendor:7",
      "postings":[{"account":"account:parts","cents":1900},{"account":"account:card","cents":-1900}]},
    {"id":"bank:42","date":"2024-02-01","status":"matched","account":"account:card","cents":-1900,"entry":"entry:101"}
  ]
}
```

1. Open **History → Import or compare a local copy**. Choose the file and select **Preview**. Expect five new records. Check the records and select **Save to history**.
2. Find `bank:42`. Open **Linked records** to follow it to `entry:101` and the vendor. Run the search through January 31. The January purchase appears in the cash report. The February bank row is outside the selected period.
3. Choose **Clear**, reopen the import panel and preview the same file. Expect five unchanged rows. The expense is still $19 in History. The demo's own Expenses total never changed.
4. In a separate copy, change the name of the vendor and keep its ID. Preview shows the change. Saving requires a second acknowledgment. Earlier versions stay available. Searching the old name still finds the purchase.

## Follow changes to a record

Open an entry and expand **Linked records**. After the other references, linked activity follows the same order as the History list. Each event shows its action and original timestamp when available. An event with no time shows its date. **Source row** gives the position in the original list when several events share a timestamp. Open an event to inspect the recorded changes.

### Check the original transaction identifier

When you have an original transaction list, keep its `Transaction ID` as text in the entry’s `transaction_list`. For example, `entry:002` should carry `"transaction_list": {"Transaction ID": "002"}`. Keep leading zeros and letter case. The document number in `Num` can repeat.

History warns if the identifier differs from the part after `entry:` or appears on several current entries. Compare flags the conflict even if both copies contain it. Check the source before accepting a correction. History preserves the original versions, amounts and links. It leaves every charge in the totals.

Only nonblank text identifiers participate in this check. A missing or unchecked identifier leaves the original relationship unverified.

## Check which side cleared

In **History → Find records**, select **entry** and a bank or card account. Search once to see status counts. Enter `cleared`, `uncleared`, `reconciled` or `mixed` in **Status** to narrow the list. For example, a $12 transfer can be reconciled in Savings while Checking still shows it as uncleared. Text search includes both sides.

For entries without an explicit status, History checks the original `source_lines` in posting order. Each selected line needs the unique full `Account Name`, the matching `Transaction date` in `MM/DD/YYYY`, and a two-decimal `Debit` or `Credit` with the other column empty. A zero transfer needs an explicit `0.00` on one side of the line. The `Cleared` value must be `Cleared`, `Uncleared` or `Reconciled`. Different states on the same account appear as `mixed` once per entry. Missing or ambiguous evidence stays under `other`.

The account filter changes the list only. Open the original entry to inspect each line. Verify settlement against the bank statement separately.

## Cash reports from a journal

Use **History → Cash reports** and choose the same dates as the independent cash report. The report includes all accounts. A provisional heading means that some links or classifications need review. Open **Review exclusions** for the source IDs. A period without warnings can still be incomplete. Verify source coverage separately.

Expand **Account activity** and choose an account to trace each change from the opening balance to the ending balance. Debits increase the signed balance and credits decrease it. A zero transfer shows **No change**. Select an entry reference to inspect the original. **Export reports** includes the same dated movements and running balances in cents.

For example, a $40 advance received on March 3 and applied to an invoice on March 12 can appear twice in Unapplied cash. The March 3 credit and March 12 debit both link to the original payment entry. A report starting March 12 includes the credit in the opening balance and shows only the debit. These dates describe the cash report. Its rows can combine source lines. A year carry on the first day is part of the opening balance. Later carries appear separately, with **Calculated** where there is no original closing entry.

### Check both sides of a bank deposit

Open **History → Cash reports → Deposit detail** for the selected dates. Each pair links to the original journal entry. Read the bank line once. For a $41.23 deposit, both the bank line and its offset display $41.23. For a $17.60 payment, the bank line displays $17.60 and the offset displays −$17.60. These display signs leave the journal and cash totals unchanged. Verify settlement and processing fees separately.

The view reconstructs pairs from saved journal lines. It requires a bank debit followed by a single matching credit to income, other income or equity for `Deposit`, or to an asset for `Payment`. Both original `source_lines` need the matching account, date and amounts described above, the same `Transaction type` as the entry, and text for `Num`, `Name`, `Description` and `Cleared`. Preserve empty text when a field is blank. Each line keeps its own clearing label.

Use **Review original entries** to inspect missing or inconsistent lines, ambiguous accounts and other layouts such as split deposits. The section appears only when the date range contains deposit or payment journal entries. Check the pairs against an independent deposit report to find omissions.

### Keep the rows behind a cash income movement

An income account can show one payment entry for several invoice lines. To keep the original detail, import one `cash_detail` record per observed cash-basis income account report. Use a distinct source reference for each report and keep its complete dates. For example, a $7.50 adjustment on January 30 reverses on February 4 in two rows.

```json
{
  "id":"cash_detail:held","account":"account:held","start":"2024-01-01","date":"2024-02-29",
  "row_count":3,"total":0,
  "rows":[
    {"date":"2024-01-30","document":"invoice:A","entry":"entry:bill","cents":-750,"balance":-750},
    {"date":"2024-02-04","document":"invoice:A","entry":"entry:p","description":"Install","split":"account:work","cents":250,"balance":-500},
    {"date":"2024-02-04","document":"invoice:A","entry":"entry:p","description":"Service","split":"account:work","cents":500,"balance":0}
  ]
}
```

Use the source report's inclusive start and end (`date`), printed row count and signed total in cents. Keep the original date order, including repeated lines. Each running `balance` starts from zero for the report and includes the current row. Here income credits are positive. Account activity uses the journal convention of positive debits.

`document` identifies the invoice or payment the report shows. `entry` identifies its supporting journal entry, which can belong to the payment on a later collection or application date. Supply the original `number`, `name`, `description` and `split` account reference when known. Verify both links before import. An amount or row position alone cannot identify an original line.

In **History → Cash reports → Account activity**, open the account and select the source report. Overlapping reports show their full original periods. **Export source rows** keeps those periods, row positions and both links. Compare a warning with the dated entries in the original report. A matching sum cannot prove that all underlying lines are correct. The source rows never create postings.

### Compare spending funded through equity

Run **Reports** for the period, then choose **Compare spending in History**. You can also open **History → Cash reports → Compare spending** directly. Both sides use the same inclusive dates. History combines regular and other expenses. Working spending counts purchases less refunds.

Expand an entry to see the category amounts and equity accounts. Select its reference to inspect the original and earlier versions. For example, an owner personally pays $7 for supplies and $18 for travel. If the entry credits $25 to owner equity, History shows $25 of expenses. With no working purchases, the $25 difference is fully explained and cash stays unchanged.

The comparison includes only entries between expense and equity accounts with unambiguous debit and credit sides. Reversals reduce the equity total. Closing entries are excluded. Mixed funding and other differences need separate review. A zero remainder alone cannot establish complete coverage or rule out duplicate purchases.

### Invoices and collections

Keep both original journal entries. On an invoice, `entry` identifies the `Invoice` journal record with the original debit to a receivable in the asset section and the credits to income. The entry's `party`, date and total must match the invoice. On a payment, `entry` identifies the original collection from that same customer. Each journal entry can be used once. Use original links only.

For example, add accounts `account:ar` (asset), `account:bank` (bank) and `account:work` (income) and customer `customer:a` to a test package with these four records.

```json
[
  {"id":"invoice:A","date":"2024-01-30","due":"2024-02-15","customer":"customer:a","status":"paid",
   "reference":"A","entry":"entry:bill","cents":4000,"lines":[{"id":"1","income":"account:work","cents":4000}]},
  {"id":"entry:bill","date":"2024-01-30","party":"customer:a","kind":"Invoice","description":"Design",
   "postings":[{"account":"account:ar","cents":4000},{"account":"account:work","cents":-4000}]},
  {"id":"payment:P","date":"2024-02-04","customer":"customer:a","entry":"entry:paid","cents":4000,
   "allocations":[{"invoice":"invoice:A","cents":4000}]},
  {"id":"entry:paid","date":"2024-02-04","party":"customer:a","kind":"Payment","description":"Collected",
   "postings":[{"account":"account:bank","cents":4000},{"account":"account:ar","cents":-4000}]}
]
```

At January 31 the customer owes $40. This sale adds zero cash assets and income. In February it adds $40 to both. A collection already credited to income counts once. An unlinked `Invoice` or `Payment` with a receivable posting stays available in History but is excluded from cash activity. Other journal kinds keep their original treatment. Check nonstandard labels, missing links, taxes, discounts, fees and other unsupported splits against the original report before relying on the totals.

### Compare current invoice balances with historical aging

Open **History → Cash reports**. Choose the view that matches your question.

| View | Which invoices appear? | Which payments reduce the balance? |
| --- | --- | --- |
| Invoice list by date | Invoices issued during the selected dates, including paid invoices | All saved payments applied to the invoice |
| Open invoices | Invoices issued through the end date that still have an open balance, grouped by customer | All saved payments applied to the invoice |
| Customer aging | Items outstanding on the end date, including customer credits | Payments applied by the end date |

For example, a $70 invoice issued January 31 and paid February 2 appears in the January invoice list with $70 invoiced and $0 open. It disappears from the current open list. January 31 aging still shows the full $70. Selecting only February 2 in the invoice list excludes that January invoice.

**Open invoices** shows the original and remaining amounts for each invoice, each customer and the whole list. The running balance adds only what remains open, in issue date and reference order. It starts over for each customer, even when two customers have the same name. A $50 invoice with $20 paid followed by a $14 unpaid invoice shows $64 originally invoiced and a running balance of $30, then $44. Check unapplied customer credits separately in **Customer aging**.

Both invoice lists use the latest imported records. Check coverage before relying on the totals. Open an invoice reference to review the original fields and any earlier versions. The lists show the invoice's saved `terms`, including on paid invoices in the dated list. **No terms** means the saved value was empty. **Terms unknown** means the label was unavailable. A due date alone cannot establish the terms.

The dated list also reads the memo and any text labels for `Sent`, `Sales printed` and `A/R paid` from the linked journal entry's `transaction_list`. A/R means accounts receivable. A blank label shows as **Blank**. Missing labels are omitted. These are original report fields. **Sent** cannot confirm customer receipt, and **A/R paid** does not determine the calculated open amount.

**Customer aging** lists invoices first and credits second. Within each group, rows follow transaction date, reference and original record identifier. Correcting a term keeps the same row position when those fields stay the same.

Review links identify void or disputed invoices, unknown application dates and inconsistent balances. These items stay outside the two lists' totals. If a linked journal entry supplies `Open balance` in `transaction_list`, use two decimal places with optional thousands separators. A mismatch on one invoice needs review even if another invoice offsets it. The lists never change aging or post a payment.

### Find the invoices behind payments received

In **History → Cash reports → Invoices and received payments**, choose dates by when the money came in. The report includes each saved payment in the period and each invoice it links to, even if the invoice was issued outside the period. An invoice can appear before its issue date in this view when a customer paid in advance. This does not change the balance on that date.

For example, a $60 payment on February 2 pays a $40 invoice and $20 of a $50 invoice. Another $30 on February 5 pays the rest. February 2 shows the $60 payment and both invoices at their full amounts. February 5 shows $30 and the $50 invoice. A range covering both days lists the $50 invoice once. Use **Payment allocations** for each portion applied. Adding the document amounts would count money twice.

The invoice number comes from `reference`. A linked journal entry's `transaction_list` can supply the payment number (`Num`) and either document's `Memo`. An empty string preserves a blank. Missing fields appear as unknown.

To retain the original order within each customer, add `received_order` to each invoice and payment using its unique positive position in the complete report. Unnumbered documents follow in order of first selected receipt date and then record reference. For an observed subgroup, add e.g. `"received_parent": "customer:pine"` to its customer record. Only one level is supported. A matching name alone never creates a link. The parent counts each subgroup heading as one row and the subgroup counts its documents separately.

### Check how often an invoice was sent

If the original invoice summary shows two sends, add `"invoice_activity": {"sent_count": 2}` to the invoice. For each confirmed send, keep one distinct activity record with the original action and a `sent_invoice` reference. For example, this event records a historical email.

```json
{"id":"activity:send7","date":"2024-05-01","action":"Emailed","time":"2024-05-01T10:01:00Z","sent_invoice":"invoice:sale"}
```

In History and **Linked records**, **Invoice send recorded** appears beside the invoice reference for each explicit send. The original action stays visible, even when the source labels it “Indirect edit.” Open the event to inspect its recorded fields.

History warns when the supplied count differs from the linked sends. Leave an unknown count absent or null. Two separate sends can share a timestamp. An edit can repeat the previous send time. Use ordinary `links` for related activity without evidence of a new send. A matching count cannot establish receipt, identify a reminder or prove the service is still used. Importing history never sends email.

When the invoice independently shows the latest send date, include it in the same summary, for example `"invoice_activity": {"sent_count": 2, "last_sent_date": "2024-05-01"}`. Use the calendar date displayed by the source. Leave an unknown date absent or null.

Preview and saved History warn when the date is invalid, there is no linked send to check, or the latest linked send falls on another day. For example, swapping two invoices’ sends can leave both counts correct. Different send dates reveal that swap. Sends on the same day still require checking the original references.

If a send names invoice A but links to invoice B’s journal entry in place of A’s, History warns on both the send and invoice A. This works even when both invoices show one send at the same time. Check the original records before correcting either link. History keeps both references as supplied. When a journal link is missing, the send count and date alone cannot verify which invoice was sent.

### Check how many payments an invoice received

If an independent activity list shows two payments on one invoice, add `"invoice_activity": {"payment_events": 2}` to that invoice. Preview and saved History flag a mismatch even if a single linked payment covers the full balance. One payment applied to two invoices counts once on each. Include zero only when the source confirms no payments. Leave an unknown count absent or null.

Check a warning against the original payment references. Matching counts alone cannot establish the identity of each payment, delivery of an invoice or settlement at the bank.

### Check payment dates and amounts

When the original invoice activity lists every payment, keep those details separately from the links on the payment records. For example, a customer paid $27 toward this invoice on February 2 and another $15 on February 7.

```json
{
  "invoice_activity": {
    "payment_events": 2,
    "payment_details": [
      {"date": "2024-02-02", "cents": 2700, "payment": "payment:early"},
      {"date": "2024-02-07", "cents": 1500}
    ]
  }
}
```

Use the date received, even for an advance applied later. For a payment split across invoices, enter only the portion applied to this invoice. Include the original payment reference when known. Keep repeated dates and amounts as separate items. Order does not matter.

Preview, comparison and saved History flag differences for review. The check leaves the links unchanged. Use an empty list only for a confirmed absence of payments. Omit `payment_details` or use `null` for an incomplete or unknown list. Without references, payments with identical dates and amounts remain indistinguishable. These details cannot establish delivery or settlement.

### Check every page of a payment or journal entry history

Expand the original history to its oldest available event before counting. Recheck the last row on each page after loading the next one. A previous value may appear only when the earlier version becomes visible.

If you independently counted four events, add `"audit_event_count": 4` to the payment. On each corresponding activity record, include `"audit_payment": "payment:p"` and its original `source_order` from 1 through 4, newest first. Keep the original event references separate from their positions. For related activity outside this payment history, use ordinary `links`.

For a journal entry, put the count on the entry. If the purchase history shows just one event, add `"audit_event_count": 1` to the purchase and include `"audit_entry": "entry:101", "source_order": 1` on the activity. Give each activity one source history. Use ordinary `links` for other related records, such as a bank match. A match label on a purchase alone cannot establish how a receipt was captured or linked.

History warns about count differences and missing, repeated or out-of-range positions. This also checks two identical copies against the supplied total. Leave the total absent or null if unknown. Use zero only for a confirmed empty history. Check the original fields separately, since correct positions alone cannot prove identity, receipt linkage or settlement.

### Check a transfer against its history

When a transfer has a complete count and unique positions, History checks its newest linked activity. Include the transfer date in `changes.effective_date` and the unsigned amount in `changes.amount_cents`. The activity date can be later. A single integer or a one-item list gives the amount. A two-item list gives the previous and resulting amounts.

For example, a void can have `"changes": {"effective_date": "2024-01-31", "amount_cents": [2500, 0]}`. The resulting amount is zero. If the first event on a deleted transfer is a deletion header with `"changes": {"deletion_only": true}`, the check uses row 2. Source positions decide the order even when timestamps match.

If neither field is present, History also recognizes a US transfer summary in `changes.source_fields`, for example `{"Type:": "Transfer", "Date:": "01/31/2024", "Amount:": "1,234.56"}`. Use month/day/year and a decimal point with two digits. Keep the original text.

Preview, Compare and the saved transfer flag conflicts with the transfer date, the magnitude of a two-line posting or the supplied deleted amount. The warning preserves the original records. Missing or unsupported values remain unverified. Check the accounts and original references separately.

### Keep a deleted transaction's history

A deleted purchase can still appear in the original audit history. Import it as a `deleted_entry` with the original transaction identifier, transaction `date`, `kind` and `deleted_on` date. Include the original amount in `cents` when available. Leave out postings. The record and its events stay out of financial totals.

```json
[
  {"id":"deleted_entry:stone","date":"2024-01-31","kind":"Expense","cents":2500,"deleted_on":"2024-03-18","audit_event_count":3},
  {"id":"activity:edit","audit_entry":"deleted_entry:stone","date":"2024-03-18","time":"2024-03-18T17:15:00-07:00","source_order":1,"actor":"Reviewer","action":"Edited"},
  {"id":"activity:remove","audit_entry":"deleted_entry:stone","date":"2024-03-18","time":"2024-03-18T17:15:00-07:00","source_order":2,"actor":"Reviewer","action":"Deleted"},
  {"id":"activity:create","audit_entry":"deleted_entry:stone","date":"2024-02-01","time":"2024-02-01T09:00:00-08:00","source_order":3,"actor":"Reviewer","action":"Added"}
]
```

Count every visible event heading, including the deletion even if it has no detail table. Keep the original positions when events share a timestamp. In **History → Find records**, select **deleted entry** and search by the original transaction date. Open the reference and expand **Linked records**. History flags a missing count, missing or repeated positions, a missing or repeated deletion, a deletion on a different date and an unverified original addition. Preserve a partial history as shown. Leave the earlier period unverified.

Keep an active payment under its own reference even when it has the same amount. A posting and a deleted record cannot share the same original entry identifier. If an older import already contains a journal entry labeled deleted, its archived balances need review. OpenBooks preserves the stored postings and flags them. Compare the original journal before correcting the source package.

### Allocations and unapplied cash

Ordinary allocations take effect on receipt. For a partial payment against several income accounts, supply `categories` on the allocation, an array of original `income` account IDs and positive `cents` in separate objects. They must add to the allocation and stay within the invoice amounts. History never prorates an unknown split.

For money originally reported as unapplied, record the verified `unapplied` income account and `applied_on` date. A receipt before the invoice requires both. A remaining unapplied portion belongs in `unallocated` on the payment. Here $25 arrives on March 3 and $15 moves to the invoice income category on March 12. The remaining $10 stays unapplied. The change on March 12 reduces the open invoice and the credit by the same amount. Total income stays unchanged.

```json
{
  "id":"payment:early","date":"2024-03-03","entry":"entry:early","customer":"customer:a","cents":2500,
  "allocations":[{"invoice":"invoice:later","cents":1500,"unapplied":"account:held","applied_on":"2024-03-12"}],
  "unallocated":{"income":"account:held","cents":1000}
}
```

**Customer aging** shows the net receivable for each customer and the individual invoice and credit rows behind it. In this example, a $40 invoice dated March 10 leaves these balances.

| Through | Open invoice | Customer credit | Net receivable |
| --- | ---: | ---: | ---: |
| March 8 | — | −$25 | −$25 |
| March 10 | $40 | −$25 | $15 |
| March 12 | $25 | −$10 | $15 |

Each row shows the transaction date and available document number. **Original** is the full invoice or credit. **Open** is the portion outstanding through the selected date. On March 12, the original amounts above are $40 and −$25. The open amounts are $25 and −$10. Only the open amounts add up to the $15 net receivable.

In the aging section of the CSV, the first five columns keep their order. **Cents** is the signed open amount. The next four columns are **Transaction date**, **Reference**, **Original cents** and **Customer name**. A missing document number leaves **Reference** blank. Use the source identifiers in the first two columns to distinguish records with the same name or number.

Open the payment reference to check the credit. Credits age from the payment date, including payments received before the report period. Each receipt contributes one negative row for its remaining amount. Invoice rows age from their due dates. A missing posting or an unresolved application can leave a credit out of aging. Check **Review exclusions** before relying on the balance. The CSV includes net customer balances and uses **Invoice or payment** and **Due or received** for the aging reference and date.

Keep the original invoice, payment and account records alongside this allocation. If the entire receipt remains unapplied, use an empty `allocations` array and the full amount in `unallocated`. A missing allocation date for an advance leaves aging unresolved. Unsupported splits hold the whole collection out of the cash calculation. Check **Payment allocations** and the CSV against the original dates and income categories even when profit agrees.

### Invoice income adjustments

A cash report can show a separate debit to Unapplied cash and a credit to Sales on the invoice date. Verify both sides against the original dated report rows and invoice ID. Only then add `cash_adjustments` to the linked invoice. For example, this adjustment moves $7.50 between two income accounts on January 30. Profit, bank balances and the $40 owed in the example above stay unchanged.

```json
{
  "cash_adjustments": [
    {"id":"cash-row","date":"2024-01-30","income":"account:work","unapplied":"account:held","cents":750,"reversed_by":"payment:P"}
  ]
}
```

Include the separate income account `account:held` in the package. Supply `reversed_by` only when a source report credits Unapplied cash on the linked receipt date. Here the payment credits $32.50 to work and $7.50 to Unapplied cash. Without that evidence, omit the reversal. Review the two balances and **Invoice income adjustments** in the report and export.

Use a single documented total per account pair on an invoice. A payment already classified as an advance handles its own application. Combining both treatments on the same invoice is unsupported. Keep the original report for comparison and leave any unclear split under review.

### Retained earnings

On the verified equity account, include `"year_starts":["2025-01-01","2026-01-01"]` for those two confirmed openings. Supply the prior history and only the boundaries supported by the source. Before activity on each date, History moves the previous result into retained earnings and starts income and expense balances at zero. Losses reduce retained earnings. A start inside a longer report appears as a signed year carry, separate from period profit. No working journal entry is created.

For a source closing entry dated the day before or the day of the opening, set `closes_on` to the new year's first date. Its postings must match the previous balances exactly. History uses that close once at the opening. A second close or conflicting target blocks import. Check unmarked transfers between results and retained earnings under **Review exclusions**.

## Prepare a package

Use one stable source name per database and one unique `type:id` for each original object. Include linked records in the same batch or load their dependencies first. Keep both sides of a circular relationship, such as billed time and its invoice, together. Reusing an ID updates that record only after review. Omitting a record from an import never deletes it.

**Preview** and **Save to history** accept up to 10,000 records and 16 MiB (16,777,216 bytes) per batch. **Compare** checks one complete inventory of up to 30,000 records and 48 MiB (50,331,648 bytes) without saving changes.

For example, after importing three batches of 8,000 records, compare all 24,000 together against an independent copy. Comparing each batch separately would flag the other batches as unexpected. If the complete inventory exceeds either comparison limit, leave full verification open.

Use ISO dates such as `2024-02-01`. Monetary fields and hourly rates are integer US cents. Positive postings are debits. Each register entry needs offsetting credits. Bank rows use positive amounts for money in and negative amounts for money out. Only register entries contribute to the historical cash statements. Original fields beyond those below remain visible in the detail view. Extra metadata does not define new posting behavior. Put other explicit relationships in a `links` array of typed IDs.

| Record | Fields to preserve |
| --- | --- |
| `account` | `name`, `active` as a Boolean and `section` from bank, card, asset, liability, equity, income, expense, other_income or other_expense. Optional `parent` is a source account ID. Optional `code` references one compatible local account. |
| `vendor`, `customer` | `name` and the original party fields. Identical names can belong to separate IDs. |
| `entry` | `date`, `kind`, `description`, optional `party` and a balanced list of `postings` with `account` and `cents`. Link the two postings of a transfer across dates through an account for money in transit. |
| `bank` | `date`, `account`, `cents` and `status`. Matched and posted rows require `entry`. Pending and excluded rows stay separate. Preserve `rule` when known. Use lowercase status values. |
| `rule` | `name`, `account`, `destination`, `priority`, `direction`, `field`, `operator`, `pattern`, `kind`, `memo`, `enabled` and `auto`. Archived rules are inert. Unsupported conditions are for review. |
| `receipt`, `attachment` | `date`, `filename` and original `file` as base64 data without a URL prefix. Up to 5 MB per PDF, JPEG or PNG. A receipt can carry `party` and `cents`. Use status `pending` or `reviewed` with an `entry` for reviewed items. Use `links` for other attachments. Missing originals are flagged. If a reviewed receipt has a verified purchase link but neither the file nor its name is available, omit both fields. History keeps the link and warns about both gaps. Comparison stays incomplete. When the original is recovered, supply the file and filename on the same receipt reference and review the change. A pending receipt may omit the date, amount and vendor. Supply a vendor name in `vendor` or a vendor ID in `party`. |
| `reviewed_receipts` | Capture `date` and ordered page `visits` from a Reviewed list. See [Reviewed receipt pages](#reviewed-receipt-pages). |
| `attachment_list` | Capture `date` and ordered `rows` from one attachment register. See [Attachment lists](#attachment-lists). |
| `statement_list` | Preserve a bank or card account’s [statement lists](#statement-lists) as displayed on the capture date, even without balances. |
| `bill` | Use status `pending`. Preserve the original `reference`, `source`, `vendor` or vendor ID in `party`, `category`, `date`, `due`, `cents`, `filename` and `file` where available. The same file limits apply. |
| `reconciliation` | A summary from the reconciliation history list. Supply the bank or card `account`, statement ending `date`, `reconciled_on` work date and original `closing` balance in signed cents. Optional `changes` and `auto_adjustment` are signed cents. Set `attachments_listed` to true or false only when shown. Omit unknown values. |
| `statement` | `account`, `start`, closing `date`, signed `opening` and `closing`, status `effective`, `superseded` or `unavailable`, and separate arrays of `cleared` and `outstanding` bank IDs. Keep missing detail explicit. |
| `deleted_entry` | Original transaction `date`, `kind`, `deleted_on` and optional `cents`. Include `audit_event_count` when verified. Link the original activity using `audit_entry`. |
| `activity` | `date`, `action`, original `time` as an ISO timestamp, `actor`, `links` and available `changes`. Missing actor or time remains unknown. For equal timestamps, supply the original positive `source_order` from a newest-first list, starting at 1. Within a date, History shows events with an offset first, then local times, then events with unknown times. Each timed group runs newest first. Tied events with a position precede unnumbered events. References break remaining ties without establishing chronology. |
| `timesheet` | `report`, positive `row` number and `date`. Include `minutes`, `description` and the original `customer` reference when known. These observations stay in History. |
| `time` | `customer`, `date` and status `open`, `unbilled`, `converted` or `billed`. Include `description`, `minutes`, hourly `rate` and `cents` where known. Billed work requires `invoice` and its matching line. |
| `invoice` | `customer`, `date`, `reference`, `terms`, `due` when known, `cents`, and `lines` with original `id`, `cents` and any `time` and `income` references. Status can be open, partial, paid, deposited, overdue, disputed or void. |
| `payment` | `customer`, `date`, `cents` and `allocations` with `invoice` and `cents`. Include the collection `entry` and subsequent `deposit` if known. |
| `deposit` | `date`, `cents`, `bank` when available and status pending, deposited, cleared or unknown. Grouped or net settlements need independent review. |

### Attachment lists

Use one reference for each dated copy of the register. Keep every appearance in order, including identical rows. Record the upload date in `uploaded`, the displayed type in `file_type` and the displayed size including units in `size`. Omit `name` or `link_label` when the column is blank. Leave signed URLs out of the package.

```json
{
  "source": "Example",
  "records": [
    {"id":"attachment_list:example","date":"2024-02-29","row_count":3,"rows":[
      {"uploaded":"2024-02-12","file_type":"Image","size":"18 KB"},
      {"uploaded":"2024-02-12","file_type":"Image","size":"18 KB"},
      {"uploaded":"2024-02-13","file_type":"PDF","size":"20 KB","name":"Lunch","link_label":"Purchase"}
    ]}
  ]
}
```

Use `row_count` only when you counted the same register independently, for example on a separate pass through every page. Count each appearance, including unnamed and repeated rows. Omit the field or use `null` if the count is unknown. Zero means you confirmed there were no rows.

In this example the two images look identical. If one disappears from both copies, the independent count of three still flags the two supplied rows in preview, saved History and **Compare**. Keep the original count when correcting the list. Matching counts cannot identify the files or rule out one row replacing another.

In **History → Find records**, select **attachment list** and open the reference to inspect each range of rows. **Compare** flags an omitted appearance, a changed label or a different sequence of displayed values under the same list reference. Two equal rows could represent different originals. A link label alone cannot establish a purchase relationship.

Only add `transaction` to a labelled row if you followed that row’s link and checked the source transaction. Use its original entry reference, transaction date and positive amount in cents, including for a credit card credit. For example, a row pointing to the purchase at the start of this guide could read

```json
{"uploaded":"2024-02-13","file_type":"PDF","size":"20 KB","link_label":"Purchase",
 "transaction":{"entry":"entry:101","date":"2024-01-31","cents":1900}}
```

Include the entry in the package or save it in History first. Several rows can point to the same entry without changing spending. Open the entry from the row or return to the list through **Linked records**. History flags a date or amount discrepancy by row. **Compare** detects a different reference even if the totals match. The list alone cannot verify file identity, contents or receipt coverage. Keep identified documents and their original links in separate attachment records.

Use `thumbnail_ref` for the thumbnail shown in the register and `preview_ref` for the document shown when you open a file. Record each independently. For example, a file with no thumbnail or purchase link can still have a preview.

If you checked the thumbnail, set `thumbnail_shown` to `true` if the picture appeared or `false` if loading finished without a picture. Omit the field when you did not check or loading was still in progress. Existing lists can keep their references without adding a display result. A row with `thumbnail_shown: false` cannot have a `thumbnail_ref`. It can still have a `preview_ref`. A missing thumbnail tells you nothing about whether the original file is available.

```json
{"uploaded":"2024-02-13","file_type":"Image","size":"15 KB","name":"Cafe","thumbnail_shown":false,"preview_ref":"cedar"}
```

If you also checked a purchase or credit, preserve its document references in `transaction.document_refs` in the order shown. Keep every repetition. Use an empty list for a confirmed empty view and omit the list if you could not check it.

```json
{"uploaded":"2024-02-13","file_type":"Image","size":"18 KB","name":"Lunch",
 "link_label":"Purchase","thumbnail_ref":"leaf","preview_ref":"oak",
 "transaction":{"entry":"entry:101","date":"2024-01-31","cents":1900,
                "document_refs":["leaf","oak","oak"]}}
```

Use only a bare reference or a consistent private label. Start with a letter or digit and use up to 180 ASCII letters, digits, underscores or hyphens. Keep addresses, access tokens and file paths out of the register. In this example the transaction showed three document links. Two had the same reference. History keeps all three without assuming which file belongs to which row. It warns separately for each thumbnail or preview reference missing from the checked list. Matching references alone cannot verify original files, their contents or a purchase link.

When several rows link to one transaction, History can also check how often each preview appears. Suppose two rows both show `cedar` while the purchase lists `cedar` and `pine`. Each preview appears in the list, but one appears twice in the register. History flags the first linked row for review. Two previews of `cedar` agree with a purchase that lists `cedar` twice.

This check requires a preview on every linked row, identical observations of the transaction and its ordered document list, and as many linked rows as documents. Preview order can differ. A preview outside the list gets the individual row warning. No warning can establish that a file is missing or that the register is complete.

### Reviewed receipt pages

When the Reviewed list changes as you turn the page, keep each visit under one dated list reference. Record `first`, `last` and `total` exactly as displayed, even when the end is before the start. Include the visible `rows` in order. Use an empty array when you saw a blank page. Keep a return visit separate.

```json
{
  "source": "Example",
  "records": [
    {"id":"reviewed_receipts:example","date":"2024-02-10","visits":[
      {"first":1,"last":2,"total":3,"rows":[
        {"date":"2024-01-31","cents":1800,"link_label":"Expense","action_label":"Undo match"},
        {"date":"2024-01-31","cents":1800,"link_label":"Expense","action_label":"Undo add"}
      ]},
      {"first":3,"last":2,"total":2,"rows":[]},
      {"first":3,"last":3,"total":3,"rows":[
        {"date":"2024-02-01","cents":1800,"link_label":"Expense"}
      ]}
    ]}
  ]
}
```

Use the receipt date and positive amount in cents. Keep any displayed `description`, `amount_text` (including separate tax text) and `link_label`. Only include a [transaction observation](#attachment-lists) after checking that row’s destination. Its date and amount can differ from the receipt.

When you follow a receipt to its purchase, you can include `document_refs` inside that row's `transaction`. Keep the document references in the order shown, including repeats. Omit the list if you did not check it. Use `[]` when you looked and saw no documents. Two different observed lists at the same position appear under **Changed positions**.

For example, a receipt preview may show `slip-B` while the purchase lists `["slip-A", "slip-B"]`. History keeps both documents. If the checked list contains only `slip-A`, History warns about the mismatch and preserves both readings. Use consistent references for the preview and the purchase.

If you checked the document in a row's preview, keep its short reference in `preview_ref`. For example, two $25 receipts can show identical text. When `slip-A` and `slip-B` trade places, **Changed positions** flags both rows. Omit the field for an unchecked preview. Seeing a reference for the first time leaves that position unchanged. **Compare** still detects a missing reference in a copy of the same visit.

If `slip-A` ends one page at position 10 and starts the next at position 11, open **Previews at multiple positions**. Choose the reference to compare each visit, position and checked purchase in that saved version. A return visit to position 10 alone won’t trigger the warning. References are case-sensitive. Keep both rows until you can check the originals.

Use up to 180 letters, digits, underscores or hyphens, starting with a letter or digit. Keep the same labels within the list. Never include a URL, file path or access token. A preview reference alone cannot establish an original receipt ID, a purchase link or the contents of a file.

Use `action_label` for the separate action shown on that visit. Omit it if you did not see one. History displays the text without offering an undo command or setting the origin of a working receipt link. **Changed positions** highlights two different observed actions at the same position. Seeing a label for the first time leaves the position unchanged. **Compare** still detects a label added, changed or omitted in a copy of the same visit.

In **History → Find records**, open **reviewed receipts** to inspect the visits. History flags changing totals, inconsistent ranges, repeated positions and positions unseen within the largest displayed total. A position can show different receipts over time. A gap can reflect a loading delay. **Compare** checks the sequence even when identical rows appear twice. The observation creates no individual receipts or postings. Verify original identifiers and file contents separately.

Open **Changed positions** to see what occupied the same position on each visit within a saved version. For example, two rows for $18 and $26 can trade places without changing the page total. History highlights both positions. It also highlights a different receipt date or two distinct checked purchase references. If a $21 row reads “Paper” on one visit and “Ink” on another, both descriptions appear together even when the date, amount and action stayed the same. An omitted description leaves that comparison unknown. Checking a previously unknown link alone leaves the position unchanged. A shift can reflect the order of the list. Check each purchase before concluding that a receipt was changed or lost.

### Timesheet rows and time charges

Keep a fixed report reference and the original row numbers even if the report is later filtered or sorted. Supply a stable `timesheet:` ID when the original has one. Otherwise use `"type":"timesheet"` and omit `id`. History reserves `timesheet:@` for IDs it builds from the report and row. Use a different report reference for a different export.

```json
{
  "source": "Example",
  "records": [
    {"type":"timesheet","report":"Week-4","row":7,"date":"2024-01-31","minutes":35,"description":"Drawing"},
    {"type":"timesheet","report":"Week-4","row":8,"date":"2024-01-31","minutes":35,"description":"Drawing"}
  ]
}
```

The two rows above remain separate on reimport. Filter History by `timesheet` to inspect them. Neither creates a customer or any billable work. Leave a missing customer or charge unresolved. When an independent source establishes a link, supply the original `charge` such as `time:42` and a `charge_evidence` reference to that source. Check the evidence yourself. OpenBooks validates the date, any known customer and minutes, and one use of that charge per report. Matching descriptions alone cannot identify a charge.

### Check a timesheet report

Open **History → Timesheet report** and choose a **Source report**. This view uses every imported row in that report, in numeric source order. It ignores the search filters and shows durations and running totals in hours and minutes. Select a row number to inspect its original fields. **Export timesheet** downloads all pages of the selected report with durations and totals in whole minutes. The cash export stays separate.

A missing position, including a first row numbered above 1, or an unknown duration stops the running total. Later durations remain visible. The report shows **Incomplete report** and the export leaves the affected totals blank. A recorded zero counts as zero. Compare the last row number to the original report. An omitted final page can leave no gap in the imported sequence.

### Work billed to another customer

An invoice can bill one customer for work done for several projects. Keep the customer who owes the money in the invoice's `customer` field. When the original records identify both parties, add `service_billing` to each affected line. For example, this line bills Elm Studio for work on its North project.

```json
{
  "id": "sketch",
  "cents": 5000,
  "time": "time:task",
  "service_billing": {
    "service_customer": "customer:north",
    "billed_customer": "customer:elm",
    "evidence": "Project log, ticket 75"
  }
}
```

Both customer records must exist in History. The billed customer must match the invoice. Give a source reference of up to 500 characters in `evidence`. Open the invoice in History and expand **Lines** and **Service billing** to review the pair. **Linked records** connects the invoice to both customers. Only the billed customer owes the balance.

Include `time` only when the original charge is independently identified. The charge must belong to the service customer and point back to the invoice. Without `service_billing`, the charge must belong to the invoice customer. If only a label is available, keep it as `service_customer_label` and leave unverified links out. A matching name, description or amount cannot establish a link.

### Preserve time charges

Use the original time ID, even when the date and description repeat. Enter `0` only for an explicit zero. Omit unavailable values or use `null`. For example, `{"id":"time:42","customer":"customer:7","date":"2024-01-31","status":"open","cents":0}` preserves a zero total with unknown minutes and rate. Open, incomplete or zero-value time stays in History for review. Verify the details independently before accepting a corrected revision with the same ID.

History flags two unusual originals for review. A `Transfer` can have exactly two explicit zero amounts on distinct accounts. A `Credit Card Credit` can debit and credit the same card for equal nonzero amounts. Inspect both lines in the entry. The trial balance retains the card's gross activity, with no net change. Neither record creates a transaction or a bank match. Leave missing amounts unresolved instead of supplying zeros.

If the register says **Converted**, use `"status":"converted"` even when the original invoice line is missing. For example, `{"id":"time:42","customer":"customer:7","date":"2024-01-31","status":"converted","minutes":35}` keeps the status and flags the missing link. The charge creates no income or billable work. A later open register entry cannot make previously converted time eligible for billing.

When the original invoice line is verified, keep the converted status and add `"invoice":"invoice:A"` to the charge and `"time":"time:42"` to that line in the same import. History checks both references and retains the earlier revision. A general link, a matching name or an equal amount cannot establish the relationship.

A linked invoice line can include the original service `date`. It must match the time record, and work cannot fall after the invoice date. When the two amounts differ, both records show the original amounts and signed difference in cents. History keeps missing time details unknown. It never infers duration from the price.

Time descriptions retain their full text within the import size limit. The invoice editor accepts up to 2,000 characters. Longer descriptions and records with missing or blank descriptions stay in History. Search for a distinctive ending or open the record to review the complete text. Choosing a blank on a manual entry does not authorize restoring incomplete work.

To bill work that has never been invoiced, inspect an unbilled time record and select **Restore unbilled time**. This creates one editable time entry in Invoices. It preserves the customer ID in the label. It never sends an invoice. Repeating the import cannot restore that work a second time. Check the original before restoring it. A later change to its source record requires review outside this workflow.

For an unbilled time record, include `service_customer_label` and `service` when the original provides a project or recipient label and a service name. Each is optional. The editor accepts one line of up to 500 characters per label. If a supplied value cannot be copied, the record stays in History with a warning. Restoring eligible time copies these labels without changing the billed customer or creating customer links.

## Statement lists

Choose **History → Find records → Record type → statement list**. Filter by account and capture date. Open a list to inspect **Unreconciled** and **Reconciled** separately. The categories record what the source displayed. Importing a list leaves balances, transactions and reconciliation status unchanged.

Use a separate reference for each dated observation. Include the bank or card account in the package or save it first. Keep the rows in display order, including repeats. Include at least one category. Use `[]` for a category you checked and found empty. Omit a category you could not check.

```json
{
  "source":"Example",
  "records":[
    {"id":"account:cash","name":"Checking","section":"bank","active":true},
    {"id":"statement_list:pine","account":"account:cash","date":"2024-02-05",
     "unreconciled":[
       {"label":"winter.pdf","downloaded":"2024-02-02"},
       {"label":"winter.pdf","downloaded":"2024-02-02"},
       {"start":"2024-02-01","end":"2024-02-01","downloaded":"2024-02-03"}
     ],
     "reconciled":[
       {"start":"2024-01-01","end":"2024-01-31","downloaded":"2024-02-01"}
     ]}
  ]
}
```

Record the displayed download date in `downloaded`. Use `start` and `end` when both dates are shown. Otherwise use `label` for a displayed filename, timestamp or consistent private substitute. Keep paths, addresses and access credentials out of labels. A timestamp alone leaves the period unknown.

In the example, both appearances of winter.pdf survive a restore. Removing one changes `unreconciled` in **Compare**. Verify original files and links independently, even when a period ends on the same date as a reconciliation report. Use a separate `statement` record when you have the opening and closing balances and can check the entries.

## Check past reconciliation summaries

Choose **History → Find records** and select **reconciliation**. Filter by account and statement ending date. Open each reference to compare versions. A reconciliation can happen after the ending date. Use a separate stable source ID for each session, even when both dates repeat. A change to the same session keeps its existing ID.

History shows the latest statement ending date first. For the same ending date, it shows the most recent reconciliation first. For example, if you reconciled the April 30 statement on May 1 and again on May 6, the May 6 report appears first.

When both dates match, use `source_order` to preserve the original list order. Count from 1 across all pages of the account history. Omit the field if the position is unknown. Known positions come first, in ascending order. Ties and missing positions use descending record ID order. The position never replaces the session ID.

```json
{"id":"reconciliation:session42","account":"account:bank","date":"2024-03-31","reconciled_on":"2024-04-05","closing":5000,"changes":-100,"attachments_listed":true}
```

Here the reported closing balance stays $50. The −$1 change is shown separately. The automatic adjustment is unknown. An attachment indicator cannot verify the file. A summary never posts a balance, clears entries or locks a period. Import the separate `statement` record when the required details are available.

### Check a detailed reconciliation report

If the original report includes a register balance at statement end and a complete breakdown through that day, add a `detail` object to the same reconciliation. Keep every row in its original order, including repeated transactions. A missing reference can stay empty. Use zero only for known zero totals. When the report omits the outstanding section, omit `outstanding` only if there are no outstanding lines and the register at statement end equals the closing balance. History shows **Not shown on report** for that field.

If the original stops at the statement date, omit `as_of`, `later_register`, `later_cleared`, `later_uncleared` and all later rows together. History shows **Later activity · Not shown on report**. If a later section exists, include its date, balance, both activity totals and every row, even when the net change is zero. Keep just the summary if any part of a displayed section is missing.

```json
{
  "id": "reconciliation:session43", "account": "account:bank",
  "date": "2024-03-31", "reconciled_on": "2024-04-05", "closing": 8200,
  "detail": {
    "opening": 10000, "cleared_out": -2300, "cleared_in": 500,
    "cleared_counts": {"cleared_out": 1, "cleared_in": 1},
    "outstanding": -200, "register": 8000,
    "later_cleared": 0, "later_uncleared": 300,
    "as_of": "2024-04-09", "later_register": 8300,
    "lines": [
      {"group":"cleared_out","date":"2024-03-25","type":"Expense","payee":"Paper Shop","cents":-2300},
      {"group":"cleared_in","date":"2024-03-27","type":"Deposit","reference":"","cents":500},
      {"group":"outstanding","date":"2024-03-31","type":"Expense","cents":-200},
      {"group":"later_uncleared","date":"2024-04-08","type":"Deposit","cents":300}
    ]
  }
}
```

Preview checks each signed group against its lines. Cleared payments and deposits take the opening $100 to the statement closing balance of $82. The outstanding $2 purchase brings the register to $80 at closing. Later activity through April 9 brings it to $83. A later cleared item belongs to `later_cleared`. Open the record and expand **Original report lines** to inspect both cutoffs. The arithmetic cannot confirm that every original document or transaction ID is present.

When the original shows a count beside a cleared section, copy that number into `cleared_counts`. Use `cleared_out` for decreases and `cleared_in` for increases. Include a displayed zero. Omit an unknown count and leave out the whole object if neither count is available. Use the original counts even if your import has fewer lines. For example, preview rejects a single $25 expense when the report lists two $12.50 expenses.

History shows each supplied count beside the corresponding cleared total. **Original report lines** and **Change report** label the reference and payee separately. **Blank** means the field was supplied as an empty string. **Not supplied** means the field was omitted. Quoted text is the original value.

### Read a card report

Keep the signs from a report that shows the amount owed. A $23 charge adds `2300` to `cleared_in` and a $7 payment contributes `-700` to `cleared_out`. An opening card balance of $100 becomes $116. History labels the groups **Cleared charges and cash advances** and **Cleared payments and credits**. Bank reports still show deposits and payments. If the saved account classifications disagree, the labels describe increases and decreases. The original lines and amounts stay in source order.

### Compare a reconciliation change report

When the source shows a separate change report, keep its rows under `detail.change_lines` and the signed session total in `changes` on the reconciliation. Preserve the displayed transaction dates, action text and signed amounts in cents. Leave an absent change report out. An empty list means a known empty report with a zero total.

For example, a reconciliation with `"changes": -500` might include this field inside its detail object.

```json
{"change_lines": [
  {"date":"2024-03-27","type":"Deposit","reference":"","payee":"",
   "original":500,"current":0,"change":"Deleted","amount_change":-500}
]}
```

Open **Change report** in the record to compare the original and current amounts. Preview checks that the signed **Amount change** column adds up to the session total. These historical rows never update a transaction or change the register balances.

For **Moved** and **Deleted** rows, History also checks the cleared lines in that same report. The date, type, reference and payee must match as recorded. The original amount must match in size and the signed change must reverse the cleared amount. Blank and omitted labels stay distinct. Outstanding items and entries from other sessions cannot fill a gap.

For example, suppose $25 cleared for Elm and $25 for Oak. Two $25 deletions for Elm still total $50. History flags the two change rows because only one cleared line matches. If both original lines say Elm, History flags the multiple possible matches. Review the numbered rows against the original transaction references. The report remains available in either case. Even one matching row cannot establish the transaction’s identity.

## Check a reviewed receipt against a bank match

When the original receipt and bank record both identify the same purchase, include `"matched_bank": "bank:42"` on the reviewed receipt alongside its `entry`. The bank row must be matched or posted to that entry. Open **Linked records** from either side to follow the reference.

The receipt, purchase and posting dates can differ. Two purchases can have identical amounts on the same day. Leave `matched_bank` absent when the original bank reference is uncertain. A matching purchase reference alone cannot prove file identity or settlement.

A personal card purchase can have a receipt even though it adds nothing to business spending. For a two-line purchase of $26 posted against owner equity, keep the original positive 2600 on equity and negative 2600 on the card. History checks the receipt, Reviewed list and attachment register against those amounts. The amount alone cannot verify a file or its identity.

A refund can show a positive amount on the receipt. For example, keep `cents` at 1800 for an $18 refund. On a `Credit Card Credit` entry, record the original positive 1800 on the card and negative 1800 across the reversed expense lines. History checks the document against that reversal. A second document on the same credit does not reduce spending again. Review a warning if amounts differ or the credit includes other types of postings. Keep the original signs even when a warning remains.

## Correct a pending receipt

A pending receipt can include the original text labels `payment_account` and `category`. When you copy the receipt from History, review shows these suggestions from the version you copied. They stay separate from local account codes.

Check the payment account and category on each possible match. **Review** and **Linked** show custom categories with their parent names and account codes. For example, look for **North / Supplies [ns]** or **Workshop / Supplies [ss]** when two purchases have the same amount. Linking or unlinking a receipt preserves the existing expense and its funding. For **Create a new expense**, select a local category and optionally a bank or card account. Choose **Leave unassigned** if the funding is uncertain. You can assign it later in Books.

The new expense starts with the receipt vendor as its payee. Change it or clear it if the payee is unknown. The receipt keeps its vendor, date and total. Enter an optional purchase description and use **+ Add items** for individual lines. For example, a $25 receipt can include $10 of paper and $15 of folders. Items share the selected category and must add up to the receipt total. Review the item total before choosing **Create expense**.

If a purchase already has a document, **Review** shows **Add to** with the expense number and the documents already linked. For example, you may have a store receipt and a card slip for the same $18. Check the payee, date, amount and existing document. Select **Add to** and confirm **Link another document**. Both files stay available and spending remains $18. Use **Search nearby dates** if the posting date differs by up to seven days.

If the two documents cover separate purchases, choose the correct expense or **Create a new expense**. An equal amount alone cannot identify a purchase. **Unlink** returns only the selected document to review. The other links, expense and funding stay in place.

If you have verified that a receipt supports a purchase with a different total, choose **Check a different amount**. This separate list covers the receipt date and seven days on either side. Check the vendor, expense number, payment account, dates, existing documents and both amounts. For example, a $20 receipt on a $24 purchase shows a $4 difference. Only confirm **Link with difference** if you can verify the association independently. **Cancel** leaves the receipt pending. Neither total changes. **Linked** keeps the difference visible until you unlink the document. OpenBooks leaves the reason for the difference open.

If a card charge was recorded as an **Owner withdrawal**, open **Receipts → Review** and look for **Owner withdrawal**. Use **Search nearby dates** for a posting up to seven days earlier or later. Confirm the card, equity account, date, amount, **Bank #** and bank text, then choose **Link withdrawal**. The receipt stays with the existing withdrawal without adding an expense. Contributions are excluded. Under **Linked owner withdrawal**, expand **Bank #** to check the original debit. Unlink all its receipts before undoing the withdrawal in Bank review.

For a return already recorded with **Record a refund** in Bank review, use the existing card credit. In **Receipts → Review**, look for **Card refund** for the same amount. Use **Search nearby dates** if the credit posted up to seven days earlier or later. A purchase for the same amount can appear alongside it. Check the direction, card, payee, dates and any documents already linked before choosing **Link refund**. Each document keeps its own date and original. Linking leaves the credit, balance and spending unchanged. Use **Unlink** on each document before undoing the refund.

If two refunds look alike, check **Bank #** and any original bank text before choosing one. Under **Linked card refund**, expand **Bank #** to check the posting date, positive amount, description and bank text. Find the same bank and refund numbers in **Bank review → Reviewed**. Bank entries get their numbers on import and refunds get theirs when recorded. For example, recording the second imported credit first can pair **Bank #2** with **Refund #1**.

In **Receipts → Linked**, a refund shows **Linked card refund**. A purchase shows **Matched existing expense** or **Created expense from receipt**. Earlier links without a recorded action show **Link origin unknown**. To tell two similar purchases apart, check the expense number, saved description and individual items under each link. Items appear in their original order with their amounts. Several receipts can show the same purchase details while spending counts the expense once. **Unlink** returns the receipt to review and keeps the expense. If you match it again, the label describes the new link. Activity retains the earlier recorded change.

When a purchase has a bank entry, expand **Bank #** under the linked receipt. Check the posting date, signed amount, description and any original bank text. **Matched to expense** means Bank review linked an existing expense. **Created expense** means Bank review recorded the purchase. Find the same bank and expense numbers in **Bank review → Reviewed**. These numbers are local to OpenBooks. Assigning a payment account alone leaves the bank detail absent. Undoing a bank match removes the bank detail and keeps the receipt on its expense.

Start with **Receipts → Add receipt**. Attach a PDF, JPEG or PNG up to 5 MB or enter the details you have. Leave uncertain values blank. For a pending receipt already in **History**, open its record and choose **Copy for receipt review**. This copies the available document and proposed fields once. Changes in Receipts leave the source version intact.

When you add a file with missing details, **Review receipt** opens automatically. OpenBooks tries to read the original on your computer. Check each suggestion against the document. You can type while the reader runs. It skips fields you entered and stops suggesting once you save corrections, even if you cleared a value.

For example, a stationery receipt shows a $30 subtotal, a $32 total and two different dates. Expect a suggestion of $32 and a blank date. Enter the purchase date and choose **Save corrections** to refresh possible matches. A separate confirmation is required to link or create an expense. Cancel to leave the original pending without saving suggestions.

For a **multi-page PDF**, the fields stay blank until you choose suggestions or type. Use **Next** and **Previous** to review each page. Choose **Use** beside each detail that belongs to the purchase. The field shows its source page until you type a correction or save. To remove a selection, return to that page and choose **Undo**. If your browser doesn't follow the selected page in the preview, open the downloaded original alongside the form.

For example, take the vendor and January 12 date from page 1 and the $32 total from page 2 only if both pages describe the same purchase. If page 2 shows a different purchase, leave its fields alone. One receipt can link to one purchase, card refund or card withdrawal. Saving keeps the entire original PDF. OpenBooks discards the page suggestions after review.

The reader looks for a merchant, a US purchase date with a four-digit year and a labeled dollar total on each page. Conflicting or missing values may need manual entry. OpenBooks sends the file to local tools only and discards their text. It keeps the original in the database. If a tool is missing, the file is unreadable or the result looks wrong, enter the details yourself.

- On macOS, the optional Swift helper uses PDFKit and Vision with Xcode or the Command Line Tools. The first read can take longer while Swift starts.
- OpenBooks can also use Poppler’s `pdftotext` for text PDFs and Tesseract with English language data for images. Scanned PDFs on this path require both `pdftotext` and `pdftoppm` plus Tesseract. Make the tools available on the app’s `PATH`. OpenBooks installs nothing.

To practice a correction without a file, try these steps.

1. In a fresh demo, enter a $19 purchase dated January 11, 2024. Add a receipt with the same vendor and amount but a proposed payment date of January 12.
2. Choose **Review**. Inspect the original when available. If your browser cannot preview a PDF, use the download link. Change the date to January 11 and choose **Save corrections**. The matching purchase should appear. Corrections never change spending.
3. Check the payee, select the existing purchase and choose **Link expense**. **Unlink** returns the document to review and leaves the $19 expense in place.

If both dates are accurate, leave the receipt unchanged. Choose **Search nearby dates** to see available purchases for the same amount up to seven days before or after the receipt date. Check the dates, payee and expense number, then select the right purchase and choose **Link expense**. If you cannot tell which purchase matches, cancel and leave the receipt pending. The link preserves both dates, the original file and the recorded spending.

A date on a bank statement may differ from the purchase date. Keep the original receipt accurate. Search for the later posting in Bank review. Email forwarding and mobile capture are outside this workflow.

## Inspect a pending bill

Open **History**, preview the following example in a fresh demo and save it. Select **Pending bills** in History or Receipts. Open `bill:31` to see the proposed details. This example omits the file, so expect a warning. For a real document, include its original bytes as base64 in `file` and keep the file private.

```json
{
  "source": "Example shop",
  "records": [
    {"id":"bill:31","status":"pending","reference":"S-48","source":"Upload",
     "vendor":"Example Supply","category":"Supplies","date":"2024-01-12",
     "due":"2024-02-11","cents":4800,"filename":"supply-bill.pdf"}
  ]
}
```

Preview the same file again. Expect one unchanged bill, no new purchase and no change to spending. The pending list includes all dates. It preserves a request for payment without determining whether money is owed.

## Verify a restored copy

Use **Compare** with a complete independent inventory for the same source. This checks source IDs, fields, relationships and document checksums. An independent inventory must come from the original records. Two copies of an incomplete list can agree. Compare expects the full set in one request. A subset reports other saved IDs as unexpected.

The search dates control the financial comparison. The other search filters affect the list only. Review each account's opening, debits, credits and ending balance. Compare ordinary and other income and expenses independently. Check invoice aging by customer at the same cutoff. A later payment must leave earlier balances alone. Cash reports depend on the supplied register entries and start at the earliest balance supplied. An export shows cents.

Check every missing file, unknown actor, unsupported field, period gap and unexpected ID. Broken references prevent the whole batch from saving. Correct the source package and preview again. An interrupted transaction leaves earlier commits intact. After a [separate restore](switching.md#restore-and-check), repeat the comparison and open original documents. Keep the source books available until every workflow and required period can be verified independently.
