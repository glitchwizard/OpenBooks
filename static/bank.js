"use strict";

let lines = [];
let accounts;
let reviewed = false;
let active;
let busy = false;
const dateLabel = day => new Date(day + "T12:00:00").toLocaleDateString("en-US",
  { month: "short", day: "numeric", year: "numeric" });
const amountLabel = cents => (cents > 0 ? "+" : "") + money(cents);

function suggestion(row) {
  if (row.kind === "payment") return "Invoice #" + row.invoice_id + " · Deposit";
  if (row.kind === "transfer") return "Transfer " + (row.cents < 0 ? "to " : "from ") + row.paired_account;
  if (row.kind) return (row.kind === "match" ? "Matched" : "Created") + " · " + row.payee;
  const count = row.transfers + row.matches;
  if (count > 1) return count + " possible matches";
  if (row.similar) return "Check for duplicates";
  if (row.transfers) return "Possible transfer";
  if (row.matches) return row.cents > 0 ? "Payment match" : "Expense match";
  if (row.suggested) return "Rule · " + row.suggested;
  return row.cents < 0 ? "No match found" : "Unmatched credit";
}

function render() {
  const pending = lines.filter(line => !line.kind).length;
  $("#pending span").textContent = pending;
  $("#reviewed span").textContent = lines.length - pending;
  $("#pending").setAttribute("aria-pressed", String(!reviewed));
  $("#reviewed").setAttribute("aria-pressed", String(reviewed));
  $("#details-heading").textContent = reviewed ? "Decision" : "Suggestion";
  const list = $("#lines");
  list.replaceChildren();
  for (const row of lines) {
    if (!!row.kind !== reviewed) continue;
    const item = element("li", undefined, "bank-grid");
    const label = element("div", undefined, "transaction");
    const icon = element("span", row.cents > 0 ? "↙" : "↗", row.cents > 0 ? "incoming" : "outgoing");
    icon.setAttribute("aria-hidden", "true");
    const title = element("div");
    title.append(element("strong", row.memo), element("small", dateLabel(row.posted_on)));
    label.append(icon, title);
    const detail = element("span", suggestion(row), "suggestion");
    if (reviewed) detail.classList.add("done");
    else if (row.similar || row.matches + row.transfers > 1) detail.classList.add("caution");
    else if (row.matches || row.transfers || row.suggested) detail.classList.add(row.transfers ? "transfer" : "match");
    const amount = element("strong", amountLabel(row.cents), "amount" + (row.cents > 0 ? " credit" : ""));
    const button = element("button", reviewed ? "Undo" : "Review", "secondary");
    button.setAttribute("aria-label", button.textContent + " " + row.memo + " on " + row.posted_on + " in " + row.account);
    button.onclick = () => reviewed ? showUndo(row) : showReview(row);
    if (row.locked) {
      button.textContent = "Cleared";
      button.setAttribute("aria-label", "Cleared · reopen the statement to edit");
      button.disabled = true;
    }
    item.append(label, element("span", accounts.labels[row.account], "account"), detail, amount, button);
    list.append(item);
  }
  $("#no-lines").hidden = !!list.childElementCount;
  $(".column-head").hidden = !list.childElementCount;
  $("#no-lines h2").textContent = reviewed ? "No decisions yet" : lines.length ? "All caught up" : "No transactions yet";
  $("#no-lines p").textContent = reviewed ? "Confirmed matches, transfers and new expenses appear here."
    : lines.length ? "You can undo a decision from Reviewed." : "Import a CSV file from Checking or Savings to get started.";
}

async function load() {
  $("#load-error").hidden = true;
  $("#bank-list").hidden = true;
  $("#import").disabled = true;
  try {
    const data = await request("/api/bank");
    lines = data.lines;
    accounts = data;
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

function choice(kind, id, title, hint) {
  const label = element("label", undefined, "choice");
  const radio = element("input");
  radio.type = "radio";
  radio.name = "action";
  radio.value = kind;
  radio.required = true;
  radio.dataset.id = id;
  radio.onchange = () => {
    $("#create-fields").hidden = kind !== "create";
    $("#payee").disabled = $("#category").disabled = kind !== "create";
    $("#apply").textContent = { match: "Match expense", transfer: "Link transfer", create: "Create expense",
      payment: "Match deposit" }[kind];
    $("#apply").disabled = false;
  };
  const text = element("div", title);
  text.append(element("small", hint));
  label.append(radio, text);
  $("#choices").append(label);
}

async function showReview(row) {
  active = row;
  $("#review-form").reset();
  errorText($("#review-form"), "");
  const summary = element("div", row.memo);
  summary.append(element("small", row.account + " · " + dateLabel(row.posted_on)));
  $("#summary").replaceChildren(summary, element("strong", amountLabel(row.cents)));
  $("#choices").replaceChildren();
  $("#warning").hidden = $("#create-fields").hidden = $("#apply").disabled = true;
  $("#payee").disabled = $("#category").disabled = true;
  $("#payee").value = row.memo.slice(0, 100);
  $("#apply").textContent = "Confirm";
  $("#reason").textContent = "Checking for matches…";
  $("#review").showModal();
  try {
    const data = await request("/api/bank?id=" + row.id);
    if (active !== row || !$("#review").open) return;
    row.reviewedMatches = data.match.map(expense => expense.id);
    const count = data.match.length + data.transfer.length + (data.payment?.length || 0);
    if (row.similar || count > 1) {
      $("#warning").hidden = false;
      $("#warning").textContent = row.similar
        ? "Another bank row has the same account, date and amount. Check for a duplicate before recording a purchase."
        : "Several records fit. Check the details before choosing one.";
    }
    $("#reason").textContent = count
      ? "These records share the date and amount. Confirm only if they describe the same transaction."
      : row.cents > 0 ? "No transfer or invoice payment matches this date and amount. Leave this credit pending."
      : "No exact match found. Check for a different payment date before creating an expense.";
    for (const payment of data.match) {
      choice("match", payment.id, "Match " + payment.payee, "Expense #" + payment.id + " · " + payment.category
        + (payment.description ? " · " + payment.description : "") + " · No change to spending");
    }
    for (const other of data.transfer) {
      choice("transfer", other.id, "Link transfer with " + other.account,
        "Entry #" + other.id + " · " + other.memo + " · " + amountLabel(-row.cents) + " · No change to spending");
    }
    for (const payment of data.payment || []) {
      choice("payment", payment.id, "Match invoice #" + payment.invoice_id + " · " + payment.customer,
        "Payment #" + payment.id + " · Already applied to the invoice");
    }
    if (row.cents < 0) {
      if (row.suggested) {
        $("#category").value = row.suggested;
        $("#reason").textContent += " The " + row.account + " rule for this exact debit description suggests "
          + row.suggested + ". You can change it before saving.";
      }
      choice("create", "", "Create a new expense", "Adds " + money(-row.cents) + " to spending on " + dateLabel(row.posted_on));
    }
  } catch (error) {
    if (active !== row) return;
    $("#reason").textContent = "";
    errorText($("#review-form"), error.message);
  }
}

function showUndo(row) {
  active = row;
  errorText($("#undo-form"), "");
  const explanation = {
    payment: "The deposit will return to review. The customer payment stays on its invoice.",
    transfer: "Both sides of this transfer will return to review. Spending stays the same.",
    match: "The original expense stays in your records. The bank entry will return to review.",
    create: "This removes the expense created from this bank entry, including any category change. The bank entry will return to review.",
  };
  $("#undo-text").textContent = row.memo + " · " + row.account + " · " + amountLabel(row.cents) + ". " + explanation[row.kind];
  $("#confirm-undo").textContent = row.kind === "create" ? "Remove expense" : "Undo review";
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
      confirmation = result.added + " added for review · " + result.skipped + " already imported";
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
  const option = $("#choices input:checked");
  if (!option) return;
  const body = { id: active.id, kind: option.value };
  if (option.value === "create") {
    body.payee = $("#payee").value;
    body.category = $("#category").value;
    body.reviewed_matches = active.reviewedMatches;
  } else body.target = Number(option.dataset.id);
  save(event.target, "decide", body, { match: "Expense matched", transfer: "Transfer linked",
    create: "Expense created", payment: "Deposit matched" }[body.kind]);
};
$("#undo-form").onsubmit = event => {
  event.preventDefault();
  const link = active.deposit_id ? { deposit_id: active.deposit_id } : { decision_id: active.decision_id };
  save(event.target, "undo", link, "Review undone");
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
