# Compare a bank rule with its original

Use **Rules → Test bank rules** to check a description without adding a transaction. The check runs on a read-only database connection. It shows matches in priority order for your saved bank rules and the supported rules in [History](history.md). Category suggestions are separate.

## Try a fictional example

Use a fresh local company. Save this example as a JSON file, then open **History → Import or compare a local copy**. Preview it and save the five records. Expect a warning about the unavailable period.

```json
{
  "source": "Example",
  "records": [
    {"id":"account:bank","name":"Operating","section":"bank","active":true,"code":"Checking"},
    {"id":"account:earned","name":"Interest","section":"income","active":true,"code":"Interest"},
    {"id":"rule:1","name":"Interest credit","priority":10,"enabled":true,"auto":true,
     "account":"account:bank","direction":"in","field":"description","operator":"contains",
     "pattern":"earned","kind":"income","destination":"account:earned","memo":"Monthly"},
    {"id":"rule:2","name":"First","priority":1,"enabled":true,"auto":false,
     "account":"account:bank","direction":"in","field":"description","operator":"contains",
     "pattern":"interest","kind":"income","destination":"account:earned"},
    {"id":"activity:gap","start":"2024-01-01","date":"2024-01-10",
     "status":"unavailable","reason":"Source history unavailable"}
  ]
}
```

1. In **Rules**, test a credit to Checking with the description `Interest earned`. History shows **First** at priority 1 and **Interest credit** at priority 10. An overlap requires manual review. Change the direction to out and test again. Neither rule matches.
2. Under **Rules from History**, choose **Review as new** for **Interest credit**. Review the destination and save with automatic posting off. The saved definition differs from the original in `auto`. Test the credit again to see the local result alongside the two original matches.
3. In **Activity**, choose dates that include January 5. The unavailable period appears even when only part of it is in the selected range. It contributes zero events. No one is assigned responsibility for a gap.

## Copy a deposit description to the income line

In **Rules**, choose a bank account, money in, and an income destination. Select **Automatically post eligible new rows**, then **Copy the bank description to the income line**. This second option starts off for new and existing rules.

For example, if the rule looks for `interest` and the bank description says `Studio interest`, the income line receives `Studio interest`. The rule memo and original bank text stay separate, even when the rule matches the original bank text. Check the result in **Reviewed**, **Journal**, or the exported report.

Only new automatic postings use this choice. Blank descriptions and overlapping matches stay pending. During manual review you choose the income description yourself. Changing the rule leaves earlier entries intact.

## Record the first bank entry automatically

In **Rules**, edit a transfer rule between two bank accounts. Check **Automatically post eligible new rows**, then **Record the transfer before the other bank entry arrives**. Save the rule. Existing rules keep waiting for both entries unless you choose this option. Changing either account or direction clears the choice. Card repayments still need both entries.

For example, set up a Checking withdrawal rule for the exact description `Sweep` with Savings as the destination. Import a new $20 sweep with a bank identifier. Both balances change on the withdrawal date. **Reviewed** shows the automatic rule, its version and **Awaiting bank match**. When the deposit arrives, choose **Match recorded transfer** in Savings. Use **Search within 7 days** for different posting dates. **Unmatch** releases only the deposit. Neither action changes balances.

The rule also works with a deposit first. If one eligible opposite row is already available, the usual pair checks apply. Ambiguous matches, overlapping rules, missing bank identifiers and duplicates stay in review. A first entry cannot post automatically when its date falls in a completed statement for either account. Enabling the option leaves older pending rows alone.

## Confirm a bank rule during review

Open the pending row with the suggestion in **Bank review**. Choose the matching transfer, income or owner action. For a transfer, check the imported identifiers and select the other bank row. If that row has yet to arrive, choose **Record transfer** and confirm the other bank account. A later **Match recorded transfer** links the bank row to this decision. **Unmatch** leaves the original rule confirmation and transfer intact. For income or equity, select the suggested account.

Check **Confirm this bank rule** to record that you followed the suggestion. Choosing another row or account clears the checkbox. Leaving it unchecked records a manual decision without a rule. Confirmation applies only to this decision and leaves automatic posting settings alone.

For example, a Checking rule might suggest moving $20 to Savings. If two deposits fit, confirm the rule only after identifying the correct one. Both sides in **Reviewed** show the manual decision, original rule version and originating bank row. **Undo** releases both rows. **Activity** keeps the original rule and the undo even if the rule later changes.

If the suggestion changes while review is open, refresh and review it again. Earlier reviews without a recorded rule stay unattributed.

## Trace a confirmed category suggestion

Save a category rule for the description `Cafe` on Checking with the category Meals. Review a Checking debit with that exact description, ignoring capitalization. Choose **Create a new expense** and keep Meals. **Reviewed** shows a manual decision with the confirmed rule number, description and category. **Activity** keeps those details and the account even if you later change the expense, remove the rule or undo the decision.

Choosing another category leaves the decision manual with no rule attached. If the rule changes while review is open, refresh before accepting the suggestion. OpenBooks leaves earlier decisions without recorded rule details as they were.

## Give a new purchase its own memo

In **Bank review**, choose **Create a new expense**. The **Expense memo** starts with the bank description. Keep it, clear it or enter a note for the purchase. Use **Expense line description** for the item you bought.

For example, a $12 debit from “Print shop” can have a blank expense memo and one $12 item called “Cards”. The original bank description and bank text stay on the bank entry. Matching a purchase you already recorded keeps its existing description.

## Keep the deposit memo separate

For standalone income, use the optional `deposit_memo` column when the journal memo differs from the bank description. Include a stable `id` for each credit. This example leaves the first memo empty and records “Separate note” on the second deposit.

```csv
date,description,amount,id,bank_text,deposit_memo
2026-02-01,Studio interest,12,gain,Narrative 2,
2026-02-02,Studio interest,17,gain2,Narrative 3,Separate note
```

Bank rules still see `Studio interest` and the original bank text. Copying the description to the income line leaves the journal memo alone. Check **Bank review**, then **Books → Journal** and **Financials → Export reports**. The two deposits should add $29 to income once.

Omit the column to use the bank description as the memo. Leave it empty on money going out. A repeat import with a different memo, including switching between an empty cell and an omitted column on a credit, stops for review. Verify the original record before retrying.

## What to check

Each source account needs an explicit local `code`. Check the account and destination before saving a rule. OpenBooks compares definitions with the same name, including the original automatic posting preference. History keeps the original. Copying requires a separate save and starts with automatic posting off.

Unsupported conditions, missing mappings and duplicate names or priorities make the comparison incomplete. Check flagged originals in History before relying on the result. A real import also checks bank identifiers, duplicates, possible matches, closed dates and transfer counterparts.

An unavailable period runs from `start` through `date`, inclusive. Supply an optional `reason` and omit event fields such as `action`, `actor`, `time` and `changes`. For an actual event with no known actor, omit `actor` and keep the event details. Activity counts these events separately. A quiet period alone says nothing about whether the source history is complete.
