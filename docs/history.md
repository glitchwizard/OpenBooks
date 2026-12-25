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

## Prepare a package

Use one stable source name per database and one unique `type:id` for each original object. Include linked records in the same batch or load their dependencies first. Use up to 10,000 records and 16 MB per request. Keep both sides of a circular relationship, such as billed time and its invoice, together. Reusing an ID updates that record only after review. Omitting a record from an import never deletes it.

Use ISO dates such as `2024-02-01`. Monetary fields and hourly rates are integer US cents. Positive postings are debits. Each register entry needs offsetting credits. Bank rows use positive amounts for money in and negative amounts for money out. Only register entries contribute to the historical cash statements. Original fields beyond those below remain visible in the detail view. Extra metadata does not define new posting behavior. Put other explicit relationships in a `links` array of typed IDs.

| Record | Fields to preserve |
| --- | --- |
| `account` | `name`, `active` as a Boolean and `section` from bank, card, asset, liability, equity, income, expense, other_income or other_expense. Optional `parent` is a source account ID. Optional `code` references one compatible local account. |
| `vendor`, `customer` | `name` and the original party fields. Identical names can belong to separate IDs. |
| `entry` | `date`, `kind`, `description`, optional `party` and a balanced list of `postings` with `account` and `cents`. Link the two postings of a transfer across dates through an account for money in transit. |
| `bank` | `date`, `account`, `cents` and `status`. Matched and posted rows require `entry`. Pending and excluded rows stay separate. Preserve `rule` when known. Use lowercase status values. |
| `rule` | `name`, `account`, `destination`, `priority`, `direction`, `field`, `operator`, `pattern`, `kind`, `memo`, `enabled` and `auto`. Archived rules are inert. Unsupported conditions are for review. |
| `receipt`, `attachment` | `date`, `filename` and original `file` as base64 data without a URL prefix. Up to 5 MB per PDF, JPEG or PNG. A receipt can carry `party` and `cents`. Use status `pending` or `reviewed` with an `entry` for reviewed items. Use `links` for other attachments. Missing originals are flagged. |
| `statement` | `account`, `start`, closing `date`, signed `opening` and `closing`, status `effective`, `superseded` or `unavailable`, and separate arrays of `cleared` and `outstanding` bank IDs. Keep missing detail explicit. |
| `activity` | `date`, `action`, original `time` as an ISO timestamp, `actor`, `links` and available `changes`. Missing actor or time remains unknown. |
| `time` | `customer`, `date`, `description`, `minutes`, hourly `rate`, `cents` and status `unbilled` or `billed`. Billed work requires `invoice` and its matching line. |
| `invoice` | `customer`, `date`, `reference`, `terms`, `due` when known, `cents`, and `lines` with original `id`, `cents` and any `time` and `income` references. Status can be open, partial, paid, deposited, overdue, disputed or void. |
| `payment` | `customer`, `date`, `cents` and `allocations` with `invoice` and `cents`. Include the collection `entry` and subsequent `deposit` if known. |
| `deposit` | `date`, `cents`, `bank` when available and status pending, deposited, cleared or unknown. Grouped or net settlements need independent review. |

To bill work that has never been invoiced, inspect an unbilled time record and select **Restore unbilled time**. This creates one editable time entry in Invoices. It preserves the customer ID in the label. It never sends an invoice. Repeating the import cannot restore that work a second time. Check the original before restoring it. A later change to its source record requires review outside this workflow.

## Verify a restored copy

Use **Compare** with a complete independent inventory for the same source. This checks source IDs, fields, relationships and document checksums. An independent inventory must come from the original records. Two copies of an incomplete list can agree. Compare expects the full set in one request. A subset reports other saved IDs as unexpected.

The search dates control the financial comparison. The other search filters affect the list only. Review each account's opening, debits, credits and ending balance. Compare ordinary and other income and expenses independently. Check invoice aging by customer at the same cutoff. A later payment must leave earlier balances alone. Cash reports depend on the supplied register entries and start at the earliest balance supplied. An export shows cents.

Check every missing file, unknown actor, unsupported field, period gap and unexpected ID. Broken references prevent the whole batch from saving. Correct the source package and preview again. An interrupted transaction leaves earlier commits intact. After a [separate restore](switching.md#restore-and-check), repeat the comparison and open original documents. Keep the source books available until every workflow and required period can be verified independently.
