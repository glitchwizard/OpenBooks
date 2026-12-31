"use strict";

let lines = [];
let accounts;
let reviewed = false;
let active;
let busy = false;
const dateLabel = day => new Date(day + "T12:00:00").toLocaleDateString("en-US",
  { month: "short", day: "numeric", year: "numeric" });
const amountLabel = cents => (cents > 0 ? "+" : "") + money(cents);

function bankDescription(row) {
  return row.memo || "No description";
}

function showDepositMemo(parent, row) {
  if (row.deposit_memo != null) {
    parent.append(element("small", row.deposit_memo ? "Deposit memo · “" + row.deposit_memo + "”" : "Deposit memo · Blank"));
  }
}

function bankReference(id, imported) {
  return "Bank #" + id + (imported ? " · Imported ID " + imported : "");
}

function transactionReference(row) {
  const reference = bankReference(row.id, row.imported_id);
  if (row.paired_id) {
    return reference + " · Linked to " + (accounts.labels[row.paired_account] || row.paired_account) +
      " · " + bankReference(row.paired_id, row.paired_imported_id);
  }
  if (row.kind === "refund") return reference + " · Refund #" + row.decision_id;
  return row.expense_id ? reference + " · Expense #" + row.expense_id : reference;
}

function suggestion(row) {
  if (row.kind === "transfer") {
    const other = accounts.labels[row.target || row.paired_account];
    if (row.card_credit_id) {
      const label = "Card credit #" + row.card_credit_id + " · " + other;
      if (row.matched_transfer) return "Matched · " + label;
      return row.equity_credit || row.paired_id ? label : label + " · Awaiting bank match";
    }
    const kind = row.repayment_id ? "Repayment #" + row.repayment_id + " " : "Transfer ";
    const label = kind + (row.cents < 0 ? "to " : "from ") + other;
    if (row.target && !row.paired_id) return label + " · Awaiting bank match";
    return row.matched_transfer ? "Matched · " + label : label;
  }
  if (row.kind === "refund") return "Refund · " + payeeLabel(row) + " · " + accounts.labels[row.target];
  if (row.target) return ({ carry: "Opening item", income: "Income", owner: "Owner" })[row.kind]
    + " · " + (row.kind === "carry" ? row.target : accounts.labels[row.target]);
  if (row.kind === "payment") {
    if (row.direct_account) return "Payment #" + row.payment_id + " · Matched in " + accounts.labels[row.direct_account];
    if (row.payments) return row.payments.length + " payments · One deposit";
    const split = row.invoice_numbers.includes(",");
    const invoices = (split ? "Invoices " : "Invoice ") + row.invoice_labels;
    if (row.credit_remaining) return "Payment #" + row.payment_id + " · " + invoices +
      " · " + money(row.credit_remaining) + " credit left";
    return split ? "Payment #" + row.payment_id + " · " + invoices : invoices + " · Deposit";
  }
  if (row.kind) return (row.kind === "match" ? "Matched" : "Created") + " · " + payeeLabel(row);
  const count = row.transfers + row.matches;
  if (count > 1) return count + " possible matches";
  if (row.similar) return "Check for duplicates";
  if (row.check_group) return "Check for a combined deposit";
  if (row.transfers) return "Possible transfer";
  if (row.matches) return row.cents > 0 ? "Payment match" : "Expense match";
  if (row.suggested) return "Rule · " + accounts.labels[row.suggested];
  return row.cents < 0 ? "No match found" : "Unmatched credit";
}

function render() {
  const state = $("#bank-state").value;
  const filtered = lines.filter(r => {
    const match = ["match", "carry", "payment"].includes(r.kind) || (r.kind === "transfer" && !r.target);
    return (!$("#bank-account").value || r.account === $("#bank-account").value)
      && (!$("#bank-start").value || r.posted_on >= $("#bank-start").value)
      && (!$("#bank-end").value || r.posted_on <= $("#bank-end").value)
      && (!state || r.clearing === state || { match, post: r.kind && !match, auto: r.automatic, lock: r.locked }[state]);
  });
  const pending = filtered.filter(line => !line.kind).length;
  $("#pending span").textContent = pending;
  $("#reviewed span").textContent = filtered.length - pending;
  $("#pending").setAttribute("aria-pressed", String(!reviewed));
  $("#reviewed").setAttribute("aria-pressed", String(reviewed));
  $("#details-heading").textContent = reviewed ? "Decision" : "Suggestion";
  const list = $("#lines");
  list.replaceChildren();
  for (const row of filtered) {
    if (!!row.kind !== reviewed) continue;
    const item = element("li", undefined, "bank-grid");
    const label = element("div", undefined, "transaction");
    const icon = element("span", row.cents > 0 ? "↙" : "↗", row.cents > 0 ? "incoming" : "outgoing");
    icon.setAttribute("aria-hidden", "true");
    const title = element("div");
    title.append(element("strong", bankDescription(row)), element("small", dateLabel(row.posted_on)));
    if (row.bank_text) title.append(element("small", row.bank_text));
    showDepositMemo(title, row);
    const reference = transactionReference(row);
    title.append(element("small", reference));
    if (row.payee && (row.kind === "income" || row.kind === "transfer")) {
      title.append(element("small", "Recorded name · " + row.payee));
    }
    if (row.clearing) title.append(element("small", "Register · " + row.clearing));
    if (row.income_description) title.append(element("small", "Income line · " + row.income_description));
    if (row.equity_description) title.append(element("small", "Equity line · " + row.equity_description));
    if (row.automatic) title.append(element("small", "Automatic · " + row.automatic));
    else if (row.kind) title.append(element("small", row.confirmed_rule ? "Manual · " + row.confirmed_rule : "Manual"));
    else if (row.proposal) title.append(element("small", "Suggested · " + row.proposal + (row.hold ? " · " + row.hold : "")));
    if (row.category_rule_id) {
      title.append(element("small", "Confirmed rule #" + row.category_rule_id + " · " + row.rule_memo
        + " → " + row.rule_category));
    }
    label.append(icon, title);
    if (row.later_payment_on) title.append(element("small",
      "Payment #" + row.payment_id + " · In books " + dateLabel(row.later_payment_on)));
    for (const payment of row.payments || []) title.append(element("small", paymentLabel(payment)));
    const detail = element("span", suggestion(row), "suggestion");
    if (reviewed) detail.classList.add("done");
    else if (row.similar || row.matches + row.transfers > 1) detail.classList.add("caution");
    else if (row.matches || row.transfers || row.suggested) detail.classList.add(row.transfers ? "transfer" : "match");
    const amount = element("strong", amountLabel(row.cents), "amount" + (row.cents > 0 ? " credit" : ""));
    const undo = row.matched_transfer || row.direct_account ? "Unmatch" : "Undo";
    const button = element("button", reviewed ? undo : "Review", "secondary");
    const action = button.textContent + " " + bankDescription(row) + " on " + row.posted_on + " in " + row.account;
    button.setAttribute("aria-label", action + " · " + reference);
    button.onclick = () => reviewed ? showUndo(row) : showReview(row);
    if (row.kind === "transfer" && row.target && row.paired_id) {
      title.append(element("small", "Unmatch in " + accounts.labels[row.target] + " before undoing this transfer."));
      button.textContent = "Linked";
      button.setAttribute("aria-label", "Unmatch the later bank entry first");
      button.disabled = true;
    }
    if (row.locked) {
      button.textContent = "Locked";
      button.setAttribute("aria-label", "Locked · reopen the relevant statement to edit");
      button.disabled = true;
    }
    item.append(label, element("span", accounts.labels[row.account], "account"), detail, amount, button);
    list.append(item);
  }
  $("#no-lines").hidden = !!list.childElementCount;
  $(".column-head").hidden = !list.childElementCount;
  if (!filtered.length && lines.length) {
    $("#no-lines h2").textContent = "No rows in this selection";
    $("#no-lines p").textContent = "Check the account, dates and state. Verify coverage before treating this period as empty.";
    return;
  }
  $("#no-lines h2").textContent = reviewed ? "No decisions yet" : lines.length ? "All caught up" : "No transactions yet";
  $("#no-lines p").textContent = reviewed ? "Confirmed matches, transfers and new expenses appear here."
    : lines.length ? "You can undo a decision from Reviewed." : "Import a CSV file for a bank or card account to get started.";
}

async function load() {
  $("#load-error").hidden = true;
  $("#bank-list").hidden = true;
  $("#import").disabled = true;
  try {
    const data = await request("/api/bank");
    lines = data.lines;
    accounts = data;
    const filter = $("#bank-account");
    const selected = filter.value;
    filter.replaceChildren(new Option("All accounts", ""), ...[...new Set([...data.accounts, ...lines.map(r => r.account)])]
      .map(code => new Option(data.labels[code], code, false, code === selected)));
    for (const field of document.querySelectorAll(".bank-filters input, .bank-filters select")) {
      field.onchange = () => { if ($("#bank-state").value) reviewed = true; render(); };
    }
    $("#feed-status").replaceChildren(...data.feeds.map(f => element("p", "Simulated · " + data.labels[f.account]
      + (data.watching.includes(f.account) ? "" : " · Paused") + " · Last success " + (f.success ? f.success + " UTC" : "unknown")
      + (f.start ? " · " + f.start + " to " + f.end : "") + (f.error ? " · Incomplete · " + f.error
      : f.recovered ? " · Recovered " + f.recovered + " UTC" : "")
      + f.gaps.map(g => " · Missing " + g.join(" to ")).join(""))));
    $("#account").replaceChildren(new Option("Select an account", ""),
      ...data.accounts.map(code => new Option(data.labels[code], code)));
    $("#demo").hidden = !data.demo;
    if ($("#category").length === 1) {
      for (const name of data.categories) $("#category").add(new Option(data.labels[name], name));
    }
    render();
    $("#bank-list").hidden = false;
    $("#import").disabled = false;
  } catch {
    $("#load-error").hidden = false;
  }
}

function errorText(form, text) {
  const error = form.querySelector(".error");
  error.hidden = !text;
  error.textContent = text;
}

function updatePostingFields() {
  const rule = active.proposal_rule;
  const option = $("#choices input[name=action]:checked");
  const destination = option?.value === "transfer" ? option.dataset.account : $("#posting").value;
  const kind = option?.value === "record_transfer" ? "transfer" : option?.value;
  const equity = kind === "record_card_credit" && active.creditEquity.includes(destination);
  $("#equity-fields").hidden = $("#equity-description").disabled = !equity;
  if (!equity) $("#equity-description").value = "";
  const matches = rule && kind === rule.kind && destination === rule.destination;
  $("#confirm-rule").checked = false;
  $("#rule-confirmation").hidden = $("#confirm-rule").disabled = !matches;
  $("#rule-description").textContent = matches ? active.proposal : "";
}
$("#posting").onchange = updatePostingFields;

function choice(kind, id, title, hint, repayment = false, account = "") {
  const label = element("label", undefined, "choice");
  const radio = element("input");
  radio.type = "radio";
  radio.name = "action";
  radio.value = kind;
  radio.required = true;
  radio.dataset.id = id;
  radio.dataset.account = account;
  radio.onchange = () => {
    const destinations = { record_transfer: active.transferAccounts, record_repayment: active.repaymentAccounts,
      record_card_credit: [...active.creditAccounts, ...active.creditEquity],
      income: accounts.income, refund: accounts.categories,
      owner: accounts.equity.filter(code => code !== "Retained earnings") }[kind];
    $("#destination").hidden = $("#posting").disabled = !destinations;
    $("#posting-label").textContent = kind === "record_card_credit" ? "Offset account" : kind === "record_repayment"
      ? (active.cents < 0 ? "Card paid" : "Paid from") : kind === "record_transfer"
      ? (active.cents < 0 ? "Transfer to" : "Transfer from") : "Post to";
    $("#income-fields").hidden = $("#income-description").disabled = kind !== "income";
    $("#recorded-name-field").hidden = $("#recorded-name").disabled = kind !== "income" && !repayment;
    $("#recorded-name").value = "";
    if (destinations) {
      const select = $("#posting");
      select.replaceChildren(new Option("Choose account…", ""));
      for (const code of destinations) {
        let label = accounts.labels[code];
        if (kind === "record_card_credit") {
          label = (active.creditEquity.includes(code) ? "Equity · " : "Bank · ") + label;
        }
        select.add(new Option(label, code));
      }
      if (["record_transfer", "record_repayment"].includes(kind) && destinations.length === 1) select.value = destinations[0];
    }
    updatePostingFields();
    $("#create-fields").hidden = $("#payee").disabled = kind !== "create" && kind !== "refund";
    $("#category-field").hidden = $("#category").disabled = kind !== "create";
    $("#expense-fields").hidden = $("#expense-memo").disabled = $("#expense-description").disabled = kind !== "create";
    $("#apply").textContent = { match: "Match expense", transfer: "Link transfer", create: "Create expense",
      record_card_credit: "Record card credit", link_card_credit: "Record and match credit",
      record_transfer: "Record transfer", record_repayment: "Record repayment", match_transfer: "Match transfer",
      payment_group: "Match payments", payment: "Match deposit", carry: "Clear item", owner: "Confirm equity", income: "Record income", refund: "Record refund" }[kind];
    $("#apply").disabled = false;
    const group = $("#payment-group");
    if (group) {
      group.hidden = group.disabled = kind !== "payment_group";
      if (!group.hidden) updateGroup();
    }
  };
  const text = element("div", title);
  text.append(element("small", hint));
  label.append(radio, text);
  $("#choices").append(label);
}

function paymentLabel(p) {
  return ["Payment #" + p.id, p.customer, money(p.cents), dateLabel(p.paid_on), p.invoice_labels].join(" · ");
}

function selectedPayments() {
  return Array.from(document.querySelectorAll("#payment-group input:checked"));
}

function updateGroup() {
  const selected = selectedPayments();
  const total = selected.reduce((sum, input) => sum + Number(input.dataset.cents), 0);
  const difference = active.cents - total;
  const exact = selected.length >= 2 && difference === 0;
  const status = exact ? "Matches deposit" : money(Math.abs(difference)) + (difference > 0 ? " remaining" : " over");
  $("#payment-total").textContent = selected.length + " selected · " + money(total) + " · " + status;
  $("#apply").disabled = !exact;
}

function paymentGroup(payments) {
  choice("payment_group", "", "Combine customer payments",
    "Check the payment references against the deposit. Select at least two that add up exactly.");
  const group = element("fieldset");
  group.id = "payment-group";
  group.hidden = group.disabled = true;
  group.append(element("legend", "Payments in this deposit"));
  for (const payment of payments) {
    const label = element("label", undefined, "choice");
    const input = element("input");
    input.type = "checkbox";
    input.value = payment.id;
    input.dataset.cents = payment.cents;
    input.onchange = updateGroup;
    label.append(input, element("span", paymentLabel(payment)));
    group.append(label);
  }
  const total = element("strong");
  total.id = "payment-total";
  total.setAttribute("role", "status");
  group.append(total);
  $("#choices").append(group);
}

let reviewRequest = 0;
async function showReview(row, near = false) {
  const version = ++reviewRequest;
  row.near = near;
  $("#destination").hidden = $("#posting").disabled = true;
  $("#income-fields").hidden = $("#income-description").disabled = true;
  $("#recorded-name-field").hidden = $("#recorded-name").disabled = true;
  $("#near").textContent = near ? "Use exact dates" : "Search within 7 days";
  $("#near").onclick = () => showReview(row, !near);
  active = row;
  $("#review-form").reset();
  errorText($("#review-form"), "");
  const summary = element("div", bankDescription(row));
  summary.append(element("small", row.account + " · " + dateLabel(row.posted_on)));
  summary.append(element("small", transactionReference(row)));
  if (row.bank_text) summary.append(element("small", "Bank text · " + row.bank_text));
  showDepositMemo(summary, row);
  if (row.proposal) summary.append(element("small", "Suggested · " + row.proposal));
  $("#summary").replaceChildren(summary, element("strong", amountLabel(row.cents)));
  $("#choices").replaceChildren();
  updatePostingFields();
  $("#warning").hidden = $("#create-fields").hidden = $("#apply").disabled = true;
  $("#payee").disabled = $("#category").disabled = true;
  $("#expense-fields").hidden = $("#expense-memo").disabled = $("#expense-description").disabled = true;
  $("#expense-memo").value = row.memo;
  $("#payee").value = "";
  $("#apply").textContent = "Confirm";
  $("#reason").textContent = "Checking for matches…";
  if (!$("#review").open) $("#review").showModal();
  try {
    const data = await request("/api/bank?id=" + row.id + (near ? "&near=1" : ""));
    if (version !== reviewRequest || active !== row || !$("#review").open) return;
    row.reviewedMatches = data.match.map(expense => expense.id);
    row.transferAccounts = data.transfer_accounts || [];
    row.repaymentAccounts = data.repayment_accounts || [];
    row.creditAccounts = data.card_credit_accounts || [];
    row.creditEquity = data.card_credit_equity || [];
    const recorded = data.match_transfer || [];
    const count = data.match.length + data.transfer.length + recorded.length + (data.payment?.length || 0);
    if (row.similar || count > 1 || (count && data.payment_group)) {
      $("#warning").hidden = false;
      $("#warning").textContent = row.similar
        ? "Another bank row has the same account, date and amount. Check for a duplicate before recording a purchase."
        : "Several records fit. Check the details before choosing one.";
    }
    $("#reason").textContent = count || data.carry || data.payment_group
      ? "Compare the dates and accounts before linking. Confirm only one decision."
      : row.cents > 0 ? "Check the source before recording a credit. You can leave it pending."
      : near ? "No nearby match found. Check your records before creating an expense." : "No exact match found. Check for a different payment date before creating an expense.";
    if (data.cleared_payments) {
      const ids = data.cleared_payments.map(p => "#" + p.id).join(", ");
      $("#reason").textContent = "Already reconciled in this account · Payment " + ids +
        ". Check for duplicate income. Reopen the relevant statement before matching a reconciled payment.";
    }
    for (const item of data.carry || []) {
      choice("carry", item.ref, "Clear opening item · " + item.ref, item.invoice_ref ? "Invoice " + item.invoice_ref + " · Paid " + item.paid_on + " · No new income" : "Already included in the opening balance");
    }
    for (const payment of data.match) {
      const hint = [dateLabel(payment.paid_on), "Expense #" + payment.id, accounts.labels[payment.category],
        purchaseDetail(payment), "No change to spending"].filter(Boolean).join(" · ");
      choice("match", payment.id, "Match " + payeeLabel(payment), hint);
    }
    for (const other of recorded) {
      if (other.statement_id) {
        const name = other.card_credit_id ? "Card credit #" + other.card_credit_id : "Repayment #" + other.repayment_id;
        $("#choices").append(element("p", name + " with " + accounts.labels[other.account] +
          " is reconciled in this account. Reopen its statement before matching."));
        continue;
      }
      const hint = [dateLabel(other.posted_on), bankReference(other.id, other.imported_id), other.recorded_name,
        bankDescription(other), other.bank_text && "Bank text · " + other.bank_text,
        amountLabel(-row.cents), "Already recorded · No change to balances"].filter(Boolean).join(" · ");
      const label = other.card_credit_id ? "Match card credit #" + other.card_credit_id + " with "
        : other.repayment_id ? "Match repayment #" + other.repayment_id + " with " : "Match recorded transfer with ";
      choice("match_transfer", other.decision_id, label + accounts.labels[other.account], hint);
    }
    for (const other of data.transfer) {
      const hint = [dateLabel(other.posted_on), bankReference(other.id, other.imported_id),
        bankDescription(other), other.bank_text && "Bank text · " + other.bank_text,
        amountLabel(-row.cents), "No change to spending"].filter(Boolean).join(" · ");
      choice("transfer", other.id, "Link transfer with " + accounts.labels[other.account], hint,
        other.card_repayment, other.account);
      if (other.card_repayment) {
        choice("link_card_credit", other.id, "Record card credit with " + accounts.labels[other.account],
          hint + " · Use only for a Credit Card Credit with a bank offset. Uses the card date and links both rows.");
      }
    }
    if (row.repaymentAccounts.length) {
      choice("record_repayment", "", "Record card repayment",
        "Reduce bank funds and card debt on " + dateLabel(row.posted_on) +
        ". The other side stays uncleared. Match its imported entry when it arrives.", true);
    }
    if (row.creditAccounts.length || row.creditEquity.length) {
      choice("record_card_credit", "", "Record card credit",
        "Choose the bank or equity account shown on the credit. Only a bank offset can match a withdrawal.");
    }
    if (row.transferAccounts.length) {
      const direction = row.cents < 0 ? "to " : "from ";
      const other = row.transferAccounts.length === 1 ? accounts.labels[row.transferAccounts[0]] : "another bank account";
      choice("record_transfer", "", "Record transfer " + direction + other,
        "Update both balances on " + dateLabel(row.posted_on) + ". Match the other bank entry when it arrives.");
    }
    for (const payment of data.payment || []) {
      const split = payment.invoice_numbers.includes(",");
      const later = payment.paid_on > row.posted_on;
      const byPayment = split || payment.credit_remaining || later || payment.direct_account;
      const label = byPayment ? "Match payment #" + payment.id : "Match invoice " + payment.invoice_labels;
      const detail = byPayment ? (split ? "Invoices " : "Invoice ") + payment.invoice_labels : "Payment #" + payment.id;
      choice("payment", payment.id, label + " · " + payment.customer,
        dateLabel(payment.paid_on) + " · " + detail +
          (payment.credit_remaining ? " · " + money(payment.credit_remaining) + " credit left" : "") +
          (payment.direct_account ? " · Already in " + accounts.labels[payment.direct_account] + ". Balances stay unchanged."
            : later ? " · After the bank credit. Check the reference. This enters the register on the payment date."
            : " · Already recorded"));
    }
    if (data.payment_group) paymentGroup(data.payment_group);
    if (row.cents < 0) {
      if (row.suggested) {
        $("#category").value = row.suggested;
        $("#reason").textContent += " Rule #" + row.suggested_rule_id + " for this " + row.account
          + " debit suggests " + row.suggested + ". Creating an expense with this category records the rule."
          + " You can choose another category.";
      }
      choice("create", "", "Create a new expense", "Adds " + money(-row.cents) + " to spending on " + dateLabel(row.posted_on));
    } else {
      if (!accounts.cards.includes(row.account)) choice("income", "", "Record income", "For interest or other income without a prior payment");
      choice("refund", "", "Record a refund", "Reduce spending in the original purchase category");
    }
    choice("owner", "", row.cents < 0 ? "Owner withdrawal" : "Owner contribution", "Changes equity without affecting profit");
  } catch (error) {
    if (version !== reviewRequest || active !== row) return;
    $("#reason").textContent = "";
    errorText($("#review-form"), error.message);
  }
}

function showUndo(row) {
  active = row;
  errorText($("#undo-form"), "");
  const explanation = {
    payment: row.payments
      ? "Unlink all payments in this deposit? The payments stay on their invoices. " + row.payments.map(paymentLabel).join(" / ")
      : "The deposit will return to review. The customer payment stays on its invoice.",
    transfer: "Both sides of this transfer will return to review. Spending stays the same.",
    match: "The original expense stays in your records. The bank entry will return to review.",
    create: "This removes the expense created from this bank entry, including any category change. The bank entry will return to review.",
  };
  if (row.matched_transfer) {
    explanation.transfer = "Only this bank entry will return to review. The recorded transfer and both balances stay unchanged.";
  } else if (row.kind === "transfer" && row.target) {
    explanation.transfer = suggestion(row) + ". Undo reverses this transfer in both accounts and returns this entry to review.";
  }
  if (row.repayment_id) explanation.transfer = row.matched_transfer
    ? "Only this row returns to review. Repayment #" + row.repayment_id + " and both balances stay unchanged."
    : "Undo repayment #" + row.repayment_id + " in both accounts and return this row to review?";
  if (row.card_credit_id) explanation.transfer = row.matched_transfer
    ? "Only this row returns to review. Card credit #" + row.card_credit_id + " and both balances stay unchanged."
    : "Undo card credit #" + row.card_credit_id + " in both accounts and return this row to review?";
  if (row.direct_account) explanation.payment = "Only the bank row returns to review. Payment #" + row.payment_id +
    " stays in the register and on its invoices.";
  $("#undo-title").textContent = row.matched_transfer || row.direct_account ? "Unmatch bank entry?" : "Undo review?";
  const details = [bankDescription(row), row.account, amountLabel(row.cents), transactionReference(row), row.confirmed_rule];
  if (row.later_payment_on) details.push("Bank " + dateLabel(row.posted_on),
    "Payment #" + row.payment_id + " · In books " + dateLabel(row.later_payment_on));
  $("#undo-text").textContent = details.filter(Boolean).join(" · ") + ". " +
    (explanation[row.kind] || "Reverse this decision and return the row to review.");
  $("#confirm-undo").textContent = row.matched_transfer || row.direct_account ? "Unmatch"
    : row.kind === "create" ? "Remove expense" : "Undo review";
  $("#undo").showModal();
}

async function save(form, path, body, confirmation) {
  if (busy) return;
  busy = true;
  errorText(form, "");
  form.inert = true;
  try {
    const result = await request("/api/bank/" + path, "POST", body);
    form.closest("dialog").close();
    if (path === "import") {
      reviewed = false;
      form.reset();
      confirmation = result.added + " added · " + result.skipped + " already imported";
    }
    await load();
    notify(confirmation);
  } catch (error) {
    errorText(form, error instanceof TypeError ? "Connection interrupted. Refresh before retrying." : error.message);
  } finally {
    form.inert = false;
    busy = false;
  }
}

$("#import").onclick = () => {
  $("#import-form").reset();
  errorText($("#import-form"), "");
  $("#importer").showModal();
};
$("#file").onchange = async event => {
  const input = event.target;
  const file = input.files[0];
  $("#csv").value = "";
  if (!file) return;
  try {
    if (file.size > 256 * 1024) throw new Error();
    const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    if (file === input.files[0]) {
      $("#csv").value = text;
      errorText($("#import-form"), "");
    }
  } catch {
    errorText($("#import-form"), "Choose a UTF-8 CSV file up to 256 KB.");
  }
};
$("#import-form").onsubmit = event => {
  event.preventDefault();
  save(event.target, "import", { account: $("#account").value, csv: $("#csv").value });
};
$("#review-form").onsubmit = event => {
  event.preventDefault();
  const option = $("#choices input[name=action]:checked");
  if (!option) return;
  const body = { id: active.id, kind: option.value, near: active.near };
  if (!$("#confirm-rule").disabled && $("#confirm-rule").checked) {
    const { id, revision } = active.proposal_rule;
    body.bank_rule = { id, revision };
  }
  if (!$("#recorded-name").disabled) body.payee = $("#recorded-name").value;
  if (body.kind === "income") body.description = $("#income-description").value;
  if (!$("#equity-description").disabled) body.description = $("#equity-description").value;
  if (body.kind === "create" || body.kind === "refund") body.payee = $("#payee").value;
  if (body.kind === "create") {
    body.category = $("#category").value;
    if ($("#expense-memo").value !== active.memo.replace(/\r\n?/g, "\n")) {
      body.expense_memo = $("#expense-memo").value;
    }
    body.expense_description = $("#expense-description").value;
    if (active.suggested_rule_id && body.category === active.suggested) {
      body.category_rule_id = active.suggested_rule_id;
    }
    body.reviewed_matches = active.reviewedMatches;
  } else if (body.kind === "payment_group") {
    body.payment_ids = selectedPayments().map(input => Number(input.value));
  } else if (body.kind === "carry") body.ref = option.dataset.id;
  else if (!$("#posting").disabled) body.account = $("#posting").value;
  else body.target = Number(option.dataset.id);
  save(event.target, "decide", body, { match: "Expense matched", transfer: "Transfer linked",
    record_card_credit: "Card credit recorded", link_card_credit: "Card credit recorded and matched",
    record_repayment: "Card repayment recorded", record_transfer: "Transfer recorded", match_transfer: "Transfer matched",
    create: "Expense created", payment_group: "Payments matched", payment: "Deposit matched" }[body.kind] || "Entry reviewed");
};
$("#undo-form").onsubmit = event => {
  event.preventDefault();
  const link = active.deposit_id ? { deposit_id: active.deposit_id } : { decision_id: active.decision_id };
  save(event.target, "undo", link, active.direct_account ? "Payment unmatched" : active.matched_transfer ? (active.card_credit_id ? "Card credit unmatched" : "Transfer unmatched") : "Review undone");
};
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector(".cancel").onclick = () => dialog.close();
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
}
$("#pending").onclick = () => { reviewed = false; render(); };
$("#reviewed").onclick = () => { reviewed = true; render(); };
$("#retry").onclick = load;
window.addEventListener("pageshow", event => {
  if (event.persisted) load();
});
load();
