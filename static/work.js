"use strict";

(() => {
  const path = location.pathname;
  const page = $("#content");
  const dialog = $("#editor");
  const actions = $("#actions");
  let data;
  let revision = 0;
  let activityQuery = {};
  const cursors = [];
  let account = "Checking";
  let start = localToday().slice(0, 4) + "-01-01";
  let end = localToday();

  // Insert user-provided strings as text nodes, including filenames and bank descriptions.
  function h(tag, attributes, ...children) {
    const node = document.createElement(tag);
    Object.assign(node, attributes);
    node.append(...children.flat().filter(value => value != null));
    return node;
  }

  const box = (className, ...children) => h("div", { className }, ...children);
  const note = text => h("p", {}, text);
  const strong = text => h("strong", {}, text);
  const small = text => h("small", {}, text);
  const badge = (text, style = "") => h("span", { className: "badge " + style }, text);
  const action = (text, onclick, style = "secondary") => h("button", { type: "button", className: style, onclick }, text);
  const field = (text, input) => h("label", {}, text, input);
  const input = (name, value = "", props = {}) => h("input", { name, value, required: true, ...props });
  const dateField = (text, name, value = localToday()) => field(text, input(name, value, { type: "date", min: "1000-01-01" }));
  const amount = (name, value = "") => input(name, value, { inputMode: "decimal", placeholder: "0.00" });
  const fmt = day => new Date(day + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  const decimal = cents => (cents / 100).toFixed(2);
  const tally = (list, key) => list.reduce((sum, row) => sum + row[key], 0);
  const caption = (title, subtitle) => box("caption", strong(title), small(subtitle));
  const price = cents => h("strong", { className: "price" }, money(cents));
  const row = (...children) => box("item", ...children);
  const empty = text => box("empty", text);
  const card = (title, ...items) => h("section", { className: "card" }, h("h2", {}, title), ...items);
  const metric = (label, value) => box("metric", small(label), strong(value));
  const choices = (name, values, selected) => {
    const node = h("select", { name, required: true });
    if (!selected) node.add(new Option("Choose…", ""));
    for (const v of values) node.add(new Option(name === "customer" ? v : data.labels[v] || v, v, false, v === selected));
    return node;
  };

  async function load() {
    const current = ++revision;
    const params = path === "/activity" ? activityQuery : path === "/reports" ? { start, end } : path === "/reconcile" ? { account } : {};
    page.setAttribute("aria-busy", "true");
    actions.replaceChildren();
    try {
      const fresh = await request("/api" + path + "?" + new URLSearchParams(params));
      if (current !== revision) return;
      data = fresh;
      $("#demo").hidden = !data.demo;
      const render = { "/activity": activity, "/receipts": receipts, "/rules": rules, "/invoices": billing,
        "/reconcile": reconciliation, "/reports": reports }[path];
      render();
    } catch (error) {
      if (current !== revision) return;
      page.replaceChildren(box("empty", note(error.message), action("Retry", load)));
    } finally {
      if (current === revision) page.removeAttribute("aria-busy");
    }
  }

  function editor(title, content, submitText, submit, { refresh = true } = {}) {
    const error = h("p", { className: "error", role: "alert", hidden: true });
    const cancel = action(submit ? "Cancel" : "Close", () => dialog.close());
    const save = submit ? h("button", { className: "primary" }, submitText) : null;
    const form = h("form", { autocomplete: "off" }, h("h2", { id: "edit-heading" }, title),
      ...content, error, h("footer", {}, cancel, save));
    form.onsubmit = async event => {
      event.preventDefault();
      if (!submit || save.disabled) return;
      const fields = Object.fromEntries(new FormData(form));
      cancel.disabled = save.disabled = true;
      error.hidden = true;
      try {
        const [endpoint, body, message, afterSave] = await submit(fields);
        const result = await request("/api" + path + "/" + endpoint, "POST", body);
        dialog.close();
        if (refresh) await load();
        if (afterSave) afterSave(result);
        notify(message);
      } catch (err) {
        error.textContent = err instanceof TypeError ? "Connection interrupted. Refresh before retrying." : err.message;
        error.hidden = false;
        cancel.disabled = save.disabled = false;
        error.scrollIntoView({ block: "nearest" });
      }
    };
    dialog.oncancel = event => { if (save?.disabled && cancel.disabled) event.preventDefault(); };
    dialog.replaceChildren(form);
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    return save;
  }

  function confirmAction(title, detail, button, endpoint, body, message) {
    editor(title, [note(detail)], button, () => [endpoint, body, message]);
  }

  async function attachment(file) {
    if (!file.size) return null;
    if (file.size > 5 * 1024 * 1024) throw new Error("Choose a file up to 5 MB.");
    const reader = new FileReader();
    return new Promise((resolve, reject) => {
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("Could not read this file."));
      reader.readAsDataURL(file);
    });
  }

  function receiptFields(r = {}) {
    const vendor = input("vendor", r.vendor || "", { required: false, maxLength: 100 });
    const amount = input("amount", r.cents ? decimal(r.cents) : "", { required: false, inputMode: "decimal",
      placeholder: "0.00" });
    const day = input("paid_on", r.paid_on || "", { type: "date", required: false, min: "1000-01-01" });
    return box("receipt-fields", field("Vendor", vendor), box("pair", field("Amount ($)", amount),
      field("Payment date", day)));
  }

  const isLinked = r => !!(r.expense_id || r.refund_id || r.withdrawal_id);

  function receiptForm() {
    editor("Add receipt", [
      field("Original file", input("file", "", { type: "file", required: false, accept: ".jpg,.jpeg,.png,.pdf" })),
      small("PDF, JPEG or PNG up to 5 MB. You can also start with just the details."),
      receiptFields(), note("Leave fields blank for local suggestions. Adding a receipt does not record spending.")
    ], "Add receipt", async fields => ["add", { ...fields, filename: fields.file.name,
      file: await attachment(fields.file) }, "Receipt added for review", result => {
        const added = data.receipts.find(r => r.id === result.id);
        if (added?.extension && !added.complete && !isLinked(added)) matchReceipt(added);
      }]);
  }

  function receiptOriginal(r) {
    if (!r.extension) return null;
    const src = "/api/receipts/preview?id=" + r.id;
    const preview = r.extension === "pdf"
      ? navigator.pdfViewerEnabled === false
        ? note("This browser cannot preview PDFs. Download the original and open it alongside this form.")
        : h("iframe", { src, title: "Original receipt" })
      : h("img", { src, alt: "Original receipt" });
    return box("receipt-original", small(r.filename || "Original receipt"), preview,
      h("a", { href: "/api/receipts/file?id=" + r.id, download: "" }, "Download " + r.extension.toUpperCase()));
  }

  function suggestReceipt(version, proposed, status, pages, markChanged) {
    const inputs = [...proposed.querySelectorAll("input")];
    const names = { vendor: "Vendor", amount: "Total", paid_on: "Payment date" };
    const edited = new Set();
    const sources = new Map();
    const saving = () => proposed.closest("form").querySelector("footer button").disabled;
    const preview = dialog.querySelector(".receipt-original iframe");
    const values = ({ vendor, cents, paid_on }) => ({ vendor, amount: cents && decimal(cents), paid_on });
    let current;

    proposed.addEventListener("input", event => {
      edited.add(event.target);
      sources.delete(event.target);
      event.target.parentNode.querySelector(".receipt-source")?.remove();
      if (current) renderPage();
    });

    function renderPage() {
      const { page, more, page_suggestions, message } = current;
      const prev = action("Previous", () => read(page - 1), "plain");
      const next = action("Next", () => read(page + 1), "plain");
      prev.disabled = page === 1;
      next.disabled = !more;
      pages.replaceChildren(box("receipt-pages", prev, h("strong", { tabIndex: -1 }, "Page " + page), next));
      const suggestions = values(page_suggestions);
      for (const input of inputs) {
        const value = suggestions[input.name];
        if (!value) continue;
        const selected = sources.get(input) === page;
        const title = names[input.name];
        const display = input.name === "amount" ? money(page_suggestions.cents)
          : input.name === "paid_on" ? fmt(value) : value;
        const label = edited.has(input) ? "Edited" : selected ? "Undo" : "Use";
        const pick = action([caption(title, display), strong(label)], () => {
          if (saving() || edited.has(input)) return;
          input.value = selected ? "" : value;
          input.parentNode.querySelector(".receipt-source")?.remove();
          if (selected) sources.delete(input);
          else {
            sources.set(input, page);
            input.after(h("small", { className: "receipt-source" }, "From page " + page));
          }
          markChanged(edited.size > 0 || sources.size > 0);
          renderPage();
          pages.querySelector('[data-field="' + input.name + '"]').focus();
        }, "receipt-pick");
        pick.dataset.field = input.name;
        pick.setAttribute("aria-label", label + " " + title + " " + display + " from page " + page);
        pick.disabled = edited.has(input);
        pages.append(pick);
      }
      pages.append(small(message || (pages.childElementCount === 1
        ? "No suggestions on this page. You can enter details below."
        : "Choose only details for the same purchase. You can also type below.")));
    }

    async function read(page) {
      if (saving()) return;
      const navigating = !!current;
      status.textContent = "Reading page " + page + " on this computer… You can type while you wait.";
      pages.hidden = true;
      current = null;
      if (preview && navigating) preview.src = "/api/receipts/preview?id=" + version.id + "#page=" + page;
      let result;
      try {
        result = await request("/api/receipts/suggest", "POST", { ...version, page });
      } catch (error) {
        status.textContent = error instanceof TypeError ? "Reader unavailable. Enter details manually." : error.message;
        return;
      }
      if (!dialog.open || !proposed.isConnected) return;
      status.textContent = "";
      if (saving()) return;
      if (result.page) {
        current = result;
        renderPage();
        pages.hidden = false;
        if (navigating && !inputs.includes(document.activeElement)) pages.querySelector("strong").focus();
        return;
      }
      const suggested = values(result.suggestions);
      const filled = [], missing = [];
      for (const input of inputs) {
        if (edited.has(input) || input.value) continue;
        if (suggested[input.name]) {
          input.value = suggested[input.name];
          filled.push(names[input.name]);
        } else missing.push(names[input.name]);
      }
      status.textContent = result.message || [
        filled.length ? "Suggested locally · " + filled.join(", ") + ". Check against the original." : "",
        missing.length ? "Needs review · " + missing.join(", ") + "." : ""
      ].filter(Boolean).join(" ");
      if (filled.length) markChanged();
    }
    read(1);
  }

  const funding = r => r.account ? data.labels[r.account] : "Unassigned funding";
  const receiptCategory = r => data.labels[r.category] || r.category;
  function receiptHints(r) {
    const hints = [];
    if (r.suggested_payment_account) hints.push("Payment account · " + r.suggested_payment_account);
    if (r.suggested_category) hints.push("Category · " + r.suggested_category);
    return hints.length ? box("receipt-suggestions", strong("Suggestions from History"), hints.map(note)) : null;
  }

  const documentNames = e => e.documents.map(d => d.filename ? d.filename + " (#" + d.id + ")" : "Receipt #" + d.id).join(", ");
  const amountDifference = (r, cents) => "Receipt " + money(r.cents) + " · Expense " + money(cents) +
    " · Difference " + money(Math.abs(cents - r.cents));

  function reviewDifference(r, purchases) {
    const group = box("choices");
    const acknowledge = input("verified", "yes", { type: "checkbox", disabled: true });
    const edit = box("choices",
      strong(r.vendor + " · Receipt " + money(r.cents) + " · " + fmt(r.paid_on)),
      note("These purchases have different amounts and are within seven days of the receipt date. " +
        "Only link a purchase you have independently verified. Both amounts will stay in your books."),
      group, purchases.length ? h("label", { className: "option" }, acknowledge,
        "I verified that this receipt belongs to the selected purchase despite the different totals.") :
        note("No purchases with a different total in this date range."));
    const content = box(r.extension ? "receipt-review with-original" : "receipt-review", receiptOriginal(r), edit);
    const submit = editor("Check a different amount", [content], "Link with difference", fields => {
      const selected = purchases.find(e => String(e.id) === fields.purchase);
      if (!selected || fields.verified !== "yes") throw new Error("Verify the selected purchase and both amounts.");
      return ["link", { id: r.id, revision: r.revision, kind: "difference", expense_id: selected.id,
        expected_expense: selected, acknowledge_difference: true }, "Receipt linked with an amount difference"];
    });
    submit.disabled = true;
    acknowledge.onchange = () => { submit.disabled = !acknowledge.checked; };
    for (const e of purchases) {
      const radio = input("purchase", String(e.id), { type: "radio" });
      radio.onchange = () => {
        acknowledge.disabled = acknowledge.checked = false;
        submit.disabled = true;
      };
      const details = [fmt(e.paid_on), receiptCategory(e), funding(e), purchaseDetail(e),
        e.documents ? "Already linked · " + documentNames(e) : "No linked documents"];
      group.append(h("label", { className: "option" }, radio, box("caption",
        strong(payeeLabel(e) + " · Expense #" + e.id), strong(amountDifference(r, e.cents)),
        small(details.filter(Boolean).join(" · ")))));
    }
  }

  function matchReceipt(r, near = false) {
    const proposed = receiptFields(r);
    const category = choices("category", data.categories);
    const group = box("choices");
    const account = choices("account", data.accounts);
    account.required = false;
    account.options[0].text = "Leave unassigned";
    const create = h("fieldset", { className: "choices receipt-create", disabled: true, hidden: true },
      field("Expense payee (optional)", input("payee", r.vendor || "", { required: false })),
      small("Clear the payee if unknown. The receipt keeps its vendor."),
      field("Category", category), field("Payment account (optional)", account),
      field("Description (optional)", h("textarea", { name: "description", rows: 2 })),
      h("div", { id: "items" }),
      box("item-actions", h("button", { type: "button", id: "add-items" }, "+ Add items"),
        h("output", { id: "items-total" })),
      small("Items share the category and must add up to the receipt total."));
    const hasMatches = r.choices.length || r.linked_choices.length || r.refund_choices.length || r.withdrawal_choices.length;
    const instructions = near
      ? "Receipt · " + fmt(r.paid_on) + " · " + money(r.cents) + ". " +
        (hasMatches ? "Check each transaction within seven days before or after this date." :
          "No available transactions for this amount within seven days either way.")
      : r.complete
      ? hasMatches ? "Check the payee and direction. These transactions have the same date and amount."
        : "No match for this date and amount. Check the original before creating a purchase."
      : "Complete all three fields to check for matching transactions.";
    const version = { id: r.id, revision: r.revision };
    const searchError = h("small", { className: "error", role: "alert", hidden: true });
    const search = action("Search nearby dates", () => lookup(false));
    const different = action("Check a different amount", () => lookup(true));
    async function lookup(checkDifference) {
      if (submit.form.querySelector("footer button").disabled || search.disabled) return;
      searchError.hidden = true;
      search.disabled = different.disabled = true;
      try {
        const query = new URLSearchParams({ ...version, [checkDifference ? "different" : "near"]: 1 });
        const result = await request("/api/receipts?" + query);
        if (!dialog.open || !different.isConnected || dirty) return;
        if (checkDifference) reviewDifference(r, result.purchases);
        else matchReceipt({ ...r, ...result }, true);
      } catch (error) {
        searchError.hidden = false;
        searchError.textContent = error.message;
      } finally { search.disabled = different.disabled = false; }
    }
    const review = box("choices", note(instructions), r.complete && !near ? search : null,
      r.complete ? different : null, searchError, group, create);
    const changed = note("Save your corrections to check for matches. This does not record a purchase.");
    changed.hidden = true;
    const status = h("small", { role: "status", className: "receipt-status" });
    const pages = box("receipt-suggestions");
    pages.hidden = true;
    const edit = box("choices", r.source_ref ? small("From History · " + r.source_ref) : null, receiptHints(r), status, pages, proposed,
      changed, review);
    const content = box(r.extension ? "receipt-review with-original" : "receipt-review", receiptOriginal(r), edit);
    let dirty = false;
    const submit = editor("Review receipt", [content], "Confirm", fields => {
      if (dirty) return ["correct", { ...version, vendor: fields.vendor, amount: fields.amount, paid_on: fields.paid_on },
        "Receipt updated", () => {
          const fresh = data.receipts.find(item => item.id === r.id);
          if (fresh && !isLinked(fresh)) matchReceipt(fresh);
        }];
      if (search.disabled) throw new Error("Wait for the nearby transactions and check your selection.");
      if (fields.choice === "create") {
        const items = purchaseItems();
        return ["link", { ...version, near, kind: "create", category: fields.category, account: fields.account,
          payee: fields.payee, description: fields.description, ...(items.length ? { items } : {}),
          reviewed_matches: r.choices.map(e => e.id), reviewed_linked: r.linked_choices.map(e => e.id),
          reviewed_refunds: r.refund_choices.map(e => e.id), reviewed_withdrawals: r.withdrawal_choices.map(e => e.id)
        }, "Expense created"];
      }
      const withdrawal = r.withdrawal_choices.find(e => fields.choice === "withdrawal-" + e.id);
      if (withdrawal) {
        return ["link", { ...version, near, kind: "withdrawal", withdrawal_id: withdrawal.id,
          expected_withdrawal: withdrawal }, "Receipt linked to owner withdrawal #" + withdrawal.id];
      }
      const refund = r.refund_choices.find(e => fields.choice === "refund-" + e.id);
      if (refund) {
        return ["link", { ...version, near, kind: "refund", refund_id: refund.id, expected_refund: refund },
          "Receipt linked to card refund #" + refund.id];
      }
      const extra = r.linked_choices.find(e => fields.choice === "additional-" + e.id);
      if (extra) {
        return ["link", { ...version, near, kind: "additional", expense_id: extra.id, expected_expense: extra },
          "Document linked to expense #" + extra.id];
      }
      const expense_id = Number(fields.choice);
      return ["link", { ...version, near, kind: "match", expense_id,
        expected_expense: near ? r.choices.find(e => e.id === expense_id) : undefined }, "Receipt linked"];
    });
    submit.disabled = true;
    const markChanged = (hasChanges = true) => {
      dirty = review.hidden = hasChanges;
      changed.hidden = !dirty;
      group.replaceChildren();
      create.disabled = true;
      submit.textContent = dirty ? "Save corrections" : "Confirm";
      submit.disabled = !dirty;
    };
    proposed.oninput = () => {
      status.textContent = "";
      markChanged();
    };
    if (!r.complete) {
      if (r.revision === 1 && r.extension) suggestReceipt(version, proposed, status, pages, markChanged);
      return;
    }
    bindPurchaseItems(() => box("purchase-item", field("Item description", input("")),
      field("Amount ($)", amount("")), action("Remove", null)), 1);
    const option = (value, title, hint) => {
      const radio = input("choice", value, { type: "radio" });
      radio.onchange = () => {
        create.hidden = create.disabled = value !== "create";
        submit.textContent = value === "create" ? "Create expense"
          : value.startsWith("withdrawal-") ? "Link withdrawal"
          : value.startsWith("refund-") ? "Link refund"
          : value.startsWith("additional-") ? "Link another document" : "Link expense";
        submit.disabled = false;
      };
      group.append(h("label", { className: "option" }, radio, caption(title, hint)));
    };
    const details = e => [near ? fmt(e.paid_on) : "", receiptCategory(e), funding(e), purchaseDetail(e)]
      .filter(Boolean).join(" · ");
    for (const e of r.choices) {
      option(String(e.id), (r.refund_choices.length || r.withdrawal_choices.length ? "Purchase · " : "") + payeeLabel(e) + " · #" + e.id, details(e));
    }
    if (r.linked_choices.length) {
      group.append(note("These purchases already have documents. Link another only if it covers the same purchase. Spending stays the same."));
      for (const e of r.linked_choices) {
        option("additional-" + e.id, "Add to " + payeeLabel(e) + " · #" + e.id,
          details(e) + " · Already linked · " + documentNames(e));
      }
    }
    if (r.withdrawal_choices.length) {
      group.append(note("These card charges are recorded against equity. Linking a receipt leaves spending unchanged."));
      for (const e of r.withdrawal_choices) {
        option("withdrawal-" + e.id, "Owner withdrawal · #" + e.id,
          ["Bank #" + e.line_id, fmt(e.paid_on), money(e.cents) + " debit", funding(e), receiptCategory(e),
            e.description, e.bank_text ? "Bank text · " + e.bank_text : "",
            e.documents.length ? "Already linked · " + documentNames(e) : "No linked documents"]
            .filter(Boolean).join(" · "));
      }
    }
    if (r.refund_choices.length) {
      group.append(note("These credits are already on the card. Linking a document leaves balances and spending unchanged."));
      for (const e of r.refund_choices) {
        option("refund-" + e.id, "Card refund · " + payeeLabel(e) + " · #" + e.id,
          ["Bank #" + e.line_id, fmt(e.paid_on), money(e.cents) + " credit", funding(e), receiptCategory(e),
            e.description, e.bank_text ? "Bank text · " + e.bank_text : "",
            e.documents.length ? "Already linked · " + documentNames(e) : "No linked documents"]
            .filter(Boolean).join(" · "));
      }
    }
    option("create", "Create a new expense", "Adds " + money(r.cents) + " to spending");
  }

  function receiptStatus(r) {
    if (!r.complete) return badge("Missing details", "neutral");
    const count = r.choices.length + r.linked_choices.length + r.refund_choices.length + r.withdrawal_choices.length;
    return badge(count === 0 ? "No match" : count === 1 ? "Possible match" : count + " possible matches");
  }

  function receiptBankEntry(entry) {
    if (!entry) return null;
    const label = entry.kind === "owner" ? "Owner withdrawal" : entry.kind === "refund" ? "Card refund" :
      entry.kind === "match" ? "Matched to expense" : "Created expense";
    return h("details", { className: "receipt-bank" },
      h("summary", {}, "Bank #" + entry.id + " · " + fmt(entry.posted_on)),
      small(label + " · " + (entry.cents > 0 ? "+" : "") + money(entry.cents)),
      small("Description · " + (entry.memo || "No description")),
      entry.bank_text ? small("Bank text · " + entry.bank_text) : null);
  }

  function linkedPurchase(r) {
    const origins = { match: "Matched existing expense", create: "Created expense from receipt" };
    const title = r.expense_cents !== r.cents ? "Amount difference · " + amountDifference(r, r.expense_cents)
      : origins[r.link_origin] || "Link origin unknown";
    const details = payeeLabel(r) + " · " + receiptCategory(r) + " · " + funding(r) + " · Expense #" + r.expense_id +
      (r.paid_on !== r.expense_date ? " · Expense " + fmt(r.expense_date) : "");
    return box("caption", strong(title), small(details), r.description ? small(r.description) : null,
      (r.items || []).map(item => small(itemLabel(item))), receiptBankEntry(r.bank_entry));
  }

  function receipts() {
    $("#intro").textContent = "Review the original, correct missing details and check for an existing purchase, card refund or owner withdrawal first.";
    actions.append(h("a", { href: "/history#bills" }, "Pending bills"), action("+ Add receipt", receiptForm, "primary"));
    page.replaceChildren();
    for (const linked of [false, true]) {
      const items = data.receipts.filter(r => isLinked(r) === linked);
      const rows = items.map(r => row(caption(r.vendor || r.filename || "Receipt #" + r.id,
        [r.paid_on ? fmt(r.paid_on) : "Date unknown", r.vendor && r.filename, r.source_ref,
          linked && "Receipt #" + r.id].filter(Boolean).join(" · ")),
        r.extension ? h("a", { href: "/api/receipts/file?id=" + r.id, download: "" },
          "Download " + r.extension.toUpperCase()) : null,
        r.withdrawal_id ? box("caption", strong("Linked owner withdrawal"),
          small([funding(r), receiptCategory(r), "Withdrawal #" + r.withdrawal_id, fmt(r.bank_entry.posted_on)].join(" · ")),
          receiptBankEntry(r.bank_entry))
          : r.refund_id ? box("caption", strong("Linked card refund"), small([payeeLabel(r), receiptCategory(r),
          funding(r), "Refund #" + r.refund_id, fmt(r.refund_date)].join(" · ")), receiptBankEntry(r.bank_entry))
          : linked ? linkedPurchase(r)
          : receiptStatus(r),
        r.cents ? price(r.cents) : small("Amount unknown"), linked ? action("Unlink", () => confirmAction("Unlink receipt?",
          "The " + money(r.expense_cents ?? r.cents) + (r.withdrawal_id ? " owner withdrawal" : r.refund_id ? " card refund" : " expense") +
            " stays in your books. Only the receipt returns to review.",
          "Unlink", "unlink", { id: r.id, revision: r.revision,
            ...(r.withdrawal_id ? { withdrawal_id: r.withdrawal_id }
              : r.refund_id ? { refund_id: r.refund_id } : { expense_id: r.expense_id }) }, "Receipt unlinked"))
          : action("Review", () => matchReceipt(r))));
      page.append(card((linked ? "Linked" : "For review") + " · " + items.length,
        rows.length ? rows : empty(linked ? "Linked receipts will appear here." : "No receipts waiting for review.")));
    }
  }

  function ruleForm(old = {}) {
    editor(old.id ? "Edit rule" : "New rule", [
      field("Account", choices("account", data.accounts, old.account)),
      field("Exact bank description", input("memo", old.memo)),
      field("Suggested category", choices("category", data.categories, old.category)),
      note("Only outgoing transactions in this account qualify. Capitalization and spaces at the ends are ignored.")
    ], "Save rule", fields => ["save", { ...fields, id: old.id }, "Rule saved"]);
  }

  function orderedForm(old = {}) {
    const kind = choices("kind", ["income", "transfer", "owner"], old.kind || "income");
    const target = choices("destination", [], "");
    const destinations = () => {
      const options = { income: data.income, transfer: data.accounts, owner: data.equity.filter(v => v !== "Retained earnings") };
      target.replaceChildren(new Option("Choose…", ""),
        ...options[kind.value].map(k => new Option(data.labels[k], k, false, k === old.destination)));
    };
    const check = (name, checked) => input(name, "yes", { type: "checkbox", checked: !!checked, required: false });
    const source = choices("account", data.accounts, old.account);
    const direction = choices("direction", ["in", "out"], old.direction || "in");
    const automatic = check("auto", old.auto);
    const first = check("post_first", old.post_first);
    const timing = field("Record the transfer before the other bank entry arrives", first);
    const copy = check("copy_description", old.copy_description);
    const incomeLine = field("Copy the bank description to the income line", copy);
    const hint = note("");
    function showOptions() {
      const bank = code => data.accounts.includes(code) && !data.cards.includes(code);
      const income = automatic.checked && kind.value === "income" && direction.value === "in" && bank(source.value);
      incomeLine.hidden = copy.disabled = !income;
      if (!income) copy.checked = false;
      const supported = automatic.checked && kind.value === "transfer" && bank(source.value)
        && bank(target.value) && source.value !== target.value;
      timing.hidden = first.disabled = !supported;
      if (!supported) first.checked = false;
      hint.textContent = supported && first.checked
        ? "Both balances change on the first entry’s date. Match the other entry manually when it arrives."
        : "Automatic posting requires a bank ID. Transfers wait for both entries. Conflicts stay in review.";
    }
    function resetTiming() {
      first.checked = false;
      showOptions();
    }
    kind.onchange = () => { destinations(); resetTiming(); };
    source.onchange = target.onchange = direction.onchange = resetTiming;
    automatic.onchange = first.onchange = showOptions;
    destinations();
    showOptions();
    editor("Bank rule", [
      field("Rule name", input("name", old.name)), field("Priority · lowest first",
        input("priority", old.priority || ((data.ordered.at(-1)?.priority || 0) + 10), { type: "number", min: 1 })),
      field("Account", source), field("Money", direction),
      field("Test", choices("field", ["description", "bank_text"], old.field || "description")),
      field("Condition", choices("operator", ["contains", "exact"], old.operator || "contains")),
      field("Text to find", input("pattern", old.pattern)), field("Post as", kind), field("Destination", target),
      field("Memo", input("memo", old.memo, { required: false })),
      field("Enabled", check("enabled", old.enabled ?? true)),
      field("Automatically post eligible new rows", automatic), incomeLine, timing, hint
    ], "Save bank rule", f => ["configure", { id: old.id, revision: old.revision, ...f, priority: Number(f.priority),
      enabled: !!f.enabled, auto: !!f.auto, post_first: !!f.post_first, copy_description: !!f.copy_description },
      "Bank rule saved"]);
  }

  function rulePreview() {
    const form = h("form", { className: "filters" });
    const result = box("choices");
    const run = h("button", { className: "secondary" }, "Test without posting");
    form.append(field("Account", choices("sampleAccount", data.accounts, data.accounts[0])),
      field("Direction", choices("sampleDirection", ["in", "out"], "in")),
      field("Description", input("description")),
      field("Bank text (optional)", input("bank_text", "", { required: false, maxLength: 500 })), run);
    let version = 0;
    form.oninput = () => { version++; result.replaceChildren(); };
    const output = (title, matches) => box("panel", strong(title),
      matches.length ? matches.map((m, i) => row(caption((i ? "Also matches" : "First match") + " · " + m.priority,
        m.summary), badge(m.auto ? "Automatic preference" : "Suggest"))) : small("No supported match"),
      matches.length > 1 ? small("Overlapping matches need manual review.") : null);
    form.onsubmit = async event => {
      event.preventDefault();
      const current = ++version;
      run.disabled = true;
      try {
        const { sampleAccount, sampleDirection, ...fields } = Object.fromEntries(new FormData(form));
        const r = await request("/api/rules/preview", "POST", { ...fields, account: sampleAccount, direction: sampleDirection });
        if (current !== version) return;
        result.replaceChildren(output("Local bank rules", r.local));
        if (r.source_count) result.append(output("History · supported rules", r.original));
        if (r.skipped.length) result.append(box("panel", note("Incomplete comparison. Check " + r.skipped.join(", "))));
      } catch (err) {
        if (current === version) result.replaceChildren(box("panel", note(err.message)));
      } finally { run.disabled = false; }
    };
    return h("details", { className: "card" }, h("summary", {}, caption("Test bank rules",
      "Compare conditions on a fictional row. Nothing is saved or posted.")),
      box("panel", small("Only conditions are tested. A real import still checks bank IDs, duplicates, matches and closed dates.")),
      form, result);
  }

  function sourceRules() {
    const rows = data.source_rules.map(r => {
      if (r.problem) return row(caption(r.ref + " · " + r.name, r.problem), badge("Check source"));
      const rule = r.definition;
      const status = r.differences === null ? "No local rule with this name" : r.differences.length
        ? "Different fields · " + r.differences.join(", ") : "All fields agree";
      return row(caption(r.ref + " · " + rule.priority + " · " + r.summary,
        [data.labels[rule.account], "Money " + rule.direction, rule.enabled ? "Enabled" : "Disabled",
          rule.auto ? "Automatic preference" : "Suggest", status].join(" · ")),
        r.differences === null ? action("Review as new", () => orderedForm({ ...rule, auto: false })) : null);
    });
    return card("Rules from History", box("panel", small("Comparison uses explicitly mapped account codes and matching rule names. New local copies start with automatic posting off.")), rows);
  }

  function rules() {
    $("#intro").textContent = "Rules run in priority order. Category suggestions always need confirmation.";
    actions.append(action("+ Bank rule", () => orderedForm()));
    const bankRules = data.ordered.map(r => row(caption(r.priority + " · " + r.name,
      data.labels[r.account] + " · Money " + r.direction + " · " + r.field.replace("_", " ") + " " + r.operator +
      " “" + r.pattern + "” → " + r.kind + " · " + data.labels[r.destination] + (r.memo ? " · " + r.memo : "") +
      (r.copy_description ? " · Copy bank description to income line" : "")),
      badge(!r.enabled ? "Disabled" : r.post_first ? "Automatic · First entry" : r.auto ? "Automatic" : "Suggest"),
      action("Edit", () => orderedForm(r))));
    actions.append(action("+ New rule", () => ruleForm(), "primary"));
    const rows = data.rules.map(r => row(caption(r.memo, data.labels[r.account] + " · Money out"), badge(data.labels[r.category]),
      action("Edit", () => ruleForm(r)), action("Remove", () => confirmAction("Remove rule?",
        "Stop suggesting " + r.category + " for " + r.memo + ". Existing expenses keep their categories.",
        "Remove", "remove", { id: r.id }, "Rule removed"), "plain")));
    page.replaceChildren(rulePreview(), ...(data.source_rules.length ? [sourceRules()] : []),
      card("Bank rules · " + bankRules.length, bankRules.length ? bankRules :
      empty("Set up income, owner or transfer rules. Bank text requires the bank_text CSV column.")), card("Category suggestions · " + rows.length, rows.length ? rows :
      empty("Create a rule using the description from an imported transaction.")));
  }

  function parseBalance(value) {
    const parts = /^(-?)(\d{1,9})(?:\.(\d{1,2}))?$/.exec(value.trim());
    if (!parts) return null;
    return (Number(parts[2]) * 100 + Number((parts[3] || "").padEnd(2, "0"))) * (parts[1] ? -1 : 1);
  }

  function reconciliation() {
    $("#intro").textContent = "Check reviewed bank entries against a statement. Unchecked entries carry forward.";
    const selector = choices("account", data.accounts, account);
    selector.onchange = () => { account = selector.value; load(); };
    actions.append(field("Account", selector));
    const prior = data.history[0];
    const date = input("ended_on", localToday(), { type: "date", min: prior?.ended_on || "1000-01-01" });
    const cardAccount = data.cards.includes(account);
    const sign = cardAccount ? -1 : 1;
    const initial = prior?.closing ?? data.opening;
    const opening = amount("opening", initial == null ? "0.00" : decimal(sign * initial));
    opening.readOnly = initial != null;
    const pending = box("entries");
    const noteInput = input("note", "", { required: false, maxLength: 500, placeholder: "Outstanding payment, missing period or other exception" });
    const count = input("count", "", { type: "number", min: 0, required: false });
    const debits = amount("outflow"), credits = amount("inflow");
    const sourceStart = input("start", "", { type: "date", required: false });
    const displayBalance = value => money(value * sign);
    const closing = amount("closing");
    const entries = box("entries");
    const summary = box("metrics");
    const submit = action("Finish statement", finish, "primary");
    const hint = small("");
    const selected = new Set();
    const available = data.lines.filter(r => !r.statement_id);
    const bookDate = r => r.matched_on > r.posted_on ? r.matched_on : r.later_payment_on || r.posted_on;
    function entryDates(r) {
      if (r.card_credit_id) {
        const ref = r.credit_reference ? " · Imported ID " + r.credit_reference : "";
        const match = cardAccount ? "" : r.bank_id ? " · Bank row #" + r.bank_id + " · " + fmt(r.matched_on) : " · No imported match";
        return "Card credit #" + r.card_credit_id + ref + " · " + data.labels[r.other_account] +
          " · In books " + fmt(r.posted_on) + match;
      }
      if (r.repayment_id) return r.id + " · " + (r.cents < 0 ? "To " : "From ") +
        data.labels[r.other_account] + " · In books " + fmt(r.posted_on) +
        (r.bank_id ? (cardAccount ? " · Card row #" : " · Bank row #") + r.bank_id + " · " + fmt(r.matched_on)
          : " · No imported match");
      if (r.payment_id) return r.id + " · Manual · " + fmt(r.posted_on) +
        (r.bank_id ? " · Bank row #" + r.bank_id + " · " + fmt(r.matched_on) : " · No bank match");
      return r.later_payment_on ? "Bank " + fmt(r.posted_on) + " · In books " + fmt(r.later_payment_on) : fmt(r.posted_on);
    }

    function calculate() {
      const before = parseBalance(opening.value);
      const after = parseBalance(closing.value);
      const cleared = tally(available.filter(r => selected.has(r.id)), "cents");
      const computed = before === null ? null : before + cleared * sign;
      const delta = computed === null || after === null ? null : after - computed;
      summary.replaceChildren(metric("Selected · " + selected.size, displayBalance(cleared)),
        metric("Selected balance", computed === null ? "—" : money(computed)),
        metric("Difference", delta === null ? "—" : money(delta)));
      summary.lastChild.classList.toggle("positive", delta === 0);
      const exceptions = data.pending.filter(r => r.posted_on <= date.value);
      const unselected = available.filter(r => r.posted_on <= date.value && !selected.has(r.id));
      pending.replaceChildren(...exceptions.map(r => row(caption("Pending · #" + r.id + " " + r.memo, fmt(r.posted_on)), price(r.cents))),
        ...unselected.filter(r => bookDate(r) > date.value).map(r =>
          row(caption("Outstanding · " + (typeof r.id === "string" ? "" : "#" + r.id + " ") + r.memo, entryDates(r)), price(r.cents))),
        small(exceptions.length + " pending · " + unselected.length + " unchecked through the end date"));
      const invalidDate = !date.validity.valid || (prior && date.value <= prior.ended_on);
      submit.disabled = !!invalidDate || delta !== 0;
      hint.textContent = invalidDate ? "Choose a later statement date." : delta === null ? "Enter both balances."
        : delta !== 0 ? "Select entries until the difference is zero." : "Balances agree.";
    }

    function changeClearing(r, button) {
      const status = h("select", { name: "clearing" });
      for (const value of ["Unknown", "Uncleared", "Cleared"]) {
        status.add(new Option(value, value, false, value === r.clearing));
      }
      editor("Clearing status", [
        caption(r.memo + " · " + money(r.cents), data.labels[account] + " · " + entryDates(r)),
        field("Status in this account", status),
        note("Use Cleared when the bank or card issuer confirms the entry. Choose Unknown if you lack evidence. Only finishing a statement makes an entry Reconciled.")
      ], "Save status", fields => ["mark", {
        account, id: r.id, token: r.clearing_token, clearing: fields.clearing
      }, "Clearing status saved", result => {
        r.clearing = button.textContent = result.clearing;
        r.clearing_token = result.clearing_token;
      }], { refresh: false });
    }

    function displayEntries() {
      entries.replaceChildren();
      const visible = available.filter(r => bookDate(r) <= date.value);
      for (const r of available) if (bookDate(r) > date.value) selected.delete(r.id);
      for (const r of visible) {
        const check = h("input", { type: "checkbox", checked: selected.has(r.id) });
        check.onchange = () => { if (check.checked) selected.add(r.id); else selected.delete(r.id); calculate(); };
        const button = action(r.clearing, () => changeClearing(r, button), "secondary clearing");
        button.title = "Change clearing status for " + r.memo;
        const pick = h("label", { className: "pick" }, check, caption(r.memo, entryDates(r)), price(r.cents));
        entries.append(box("item register-entry", pick, button));
      }
      if (!visible.length) entries.append(empty("No reviewed entries through this date. Check Bank review for pending transactions."));
      calculate();
    }

    function finish() {
      const body = { account, ended_on: date.value, opening: decimal(sign * parseBalance(opening.value)),
        closing: decimal(sign * parseBalance(closing.value)), note: noteInput.value,
        entries: [...selected].filter(Number.isInteger),
        payment_ids: available.filter(r => r.payment_id && selected.has(r.id)).map(r => r.payment_id),
        repayment_ids: available.filter(r => r.repayment_id && selected.has(r.id)).map(r => r.repayment_id),
        card_credit_ids: available.filter(r => r.card_credit_id && typeof r.id === "string" && selected.has(r.id))
          .map(r => r.card_credit_id) };
      if (count.value || debits.value || credits.value || sourceStart.value) {
        if (!count.value || !debits.value || !credits.value || !sourceStart.value) {
          notify("Enter all four statement checks, including zeros."); return;
        }
        Object.assign(body, { count: Number(count.value), inflow: credits.value, outflow: debits.value, start: sourceStart.value });
      }
      confirmAction("Finish statement?", account + " · " + fmt(date.value) + " · " + selected.size +
        " selected. Closing balance " + money(parseBalance(closing.value)) +
        ". Reopen the statement before changing a reconciled entry.", "Finish", "finish", body, "Statement reconciled");
    }

    date.oninput = displayEntries;
    opening.oninput = closing.oninput = calculate;
    const panelNote = s => box("panel", small(s.checked == null ? "Statement coverage unverified" :
      fmt(s.start) + " · Count and totals checked · " + s.checked + " entries · " + money(s.outflow) + " out · " + money(s.inflow) + " in"),
      s.deferred ? small("Outstanding rows at close · " + s.deferred) : null, s.note ? note(s.note) : null);
    const session = s => "Session #" + s.id + " · " + fmt(s.ended_on);
    const entryLabel = r => typeof r.id === "string" ? entryDates(r)
      : entryDates(r) + (cardAccount ? " · Card row #" : " · Bank row #") + r.id;
    function followUp(r) {
      const { state, next, current } = r.follow_up;
      if (state === "unverified") return small("Row link unverified");
      if (current && next?.id === current.id) return small("Reconciled again · " + session(current));
      const status = current ? "Reconciled · " + session(current) : state === "pending" ? "For review" : "Outstanding";
      return [next ? small("Next reconciled · " + session(next)) : null, small("Now · " + status)];
    }
    const history = data.history.map(s => {
      const detail = h("details", {}, h("summary", {}, caption(session(s), s.entries +
        (s.entries === 1 ? " entry" : " entries") + " · Opening " +
        displayBalance(s.opening)), price(sign * s.closing)));
      detail.append(panelNote(s));
      for (const r of data.lines.filter(line => line.statement_id === s.id)) {
        detail.append(row(caption(r.memo, entryLabel(r)), badge(r.clearing), price(r.cents)));
      }
      if (s.id === prior.id) detail.append(box("panel", action("Reopen statement", () =>
        confirmAction("Reopen latest statement?", "Restore the prior clearing status of each entry for " + account + " on " +
          fmt(s.ended_on) + ". A read-only copy of the original report will remain. The bank entries remain available.",
          "Reopen", "reopen", { account, id: s.id }, "Statement reopened"))));
      return detail;
    });
    page.replaceChildren(card(cardAccount ? "Card statement · enter amount owed as positive" : "Statement details", box("filters", field("Ending date", date),
      field("Opening balance ($)", opening), field("Ending balance ($)", closing)), summary),
      card("Statement coverage", box("panel", pending, field("Explanation for outstanding rows", noteInput)),
        box("panel", small("Check the original statement independently. Leave all four fields empty to mark coverage unverified.")),
        box("filters", field("Statement start", sourceStart), field("Statement row count", count),
          field(cardAccount ? "Charges ($)" : "Money out ($)", debits), field(cardAccount ? "Payments and credits ($)" : "Money in ($)", credits))),
      card("Entries to check",
        box("panel", small("Choose a status to update clearing for this account. Check the boxes for this statement only.")),
        entries, box("panel between", hint, submit)),
      card("Completed statements", history.length ? history : empty("No completed statements for " + account + ".")),
      data.retired.length ? card("Previously reopened", data.retired.map(s =>
        h("details", {}, h("summary", {}, caption(session(s), "Reopened " + s.reopened + " UTC · Opening " +
          displayBalance(s.opening)), price(sign * s.closing)), panelNote(s),
          s.lines.map(r => row(box("caption", strong(r.memo), small(entryLabel(r)), followUp(r)), price(r.cents)))))) : "");
    displayEntries();
  }

  function activity() {
    $("#intro").textContent = "Local changes since activity tracking began. Times are UTC. Open an event to compare its values.";
    const filters = h("form", { className: "filters card" });
    const select = (name, values) => h("select", {name}, new Option("All", ""),
      values.map(v => new Option(v.replaceAll("_", " "), v, false, activityQuery[name] === v)));
    filters.append(field("Actor", select("actor", data.actors)), field("Record", select("entity", data.entities)),
      field("Change", select("action", ["insert", "update", "delete"])),
      field("From", input("from", activityQuery.from, {type:"date", required:false})),
      field("Through", input("to", activityQuery.to, {type:"date", required:false})),
      field("Find in details", input("q", activityQuery.q, {required:false, type:"search"})),
      h("button", {className:"primary"}, "Search"));
    filters.onsubmit = e => {
      e.preventDefault();
      cursors.length = 0;
      activityQuery = Object.fromEntries(new FormData(filters));
      load();
    };
    const events = data.events.map(e => {
      const fields = new Set([...Object.keys(e.before_data || {}), ...Object.keys(e.after_data || {})]);
      return h("details", {}, h("summary", {}, caption(e.entity.replaceAll("_", " ") + " · " + e.action,
        e.recorded + " · #" + e.id), badge(e.actor)),
        [...fields].map(k => row(strong(k.replaceAll("_", " ")), String(e.before_data?.[k] ?? "—"),
          " → ", String(e.after_data?.[k] ?? "—"))));
    });
    if (cursors.length) actions.append(action("Newer", () => {
      activityQuery.before = cursors.pop(); load();
    }));
    if (data.more) actions.append(action("Older", () => {
      cursors.push(activityQuery.before || ""); activityQuery.before = data.events.at(-1).id; load();
    }));
    const source = data.source;
    const coverage = card("Source activity coverage", box("panel", caption(
      source.recorded + " source events · " + source.unknown + " with unknown actors",
      "Selected dates only. Actor, record and change filters apply to the local log below. Inspect original events in History.")),
      source.gaps.length ? source.gaps.map(g => row(caption(fmt(g.start) + " – " + fmt(g.end),
        g.ref + (g.reason ? " · " + g.reason : "")), badge("Unavailable", "neutral")))
        : box("panel", small("No missing periods were reported for these dates. Source coverage remains unverified.")));
    page.replaceChildren(filters, coverage, card("Change history", events.length ? events : empty("No matching events.")));
  }

  function reports() {
    $("#intro").textContent = "Trace paid expenses by category. Dates include both ends of the selected period.";
    actions.append(h("a", { href: "/books#Financials" }, "Financial statements →"));
    if (data.has_history) {
      const dates = new URLSearchParams({ start: data.start, end: data.end });
      actions.append(h("a", { href: "/history#spending?" + dates }, "Compare spending in History →"));
    }
    const from = dateField("From", "start", data.start);
    const to = dateField("Through", "end", data.end);
    const update = action("Run report", () => {
      if (!from.lastChild.reportValidity() || !to.lastChild.reportValidity()) return;
      if (from.lastChild.value > to.lastChild.value) { notify("Choose a start date on or before the end date."); return; }
      start = from.lastChild.value;
      end = to.lastChild.value;
      load();
    });
    const groups = Object.entries(data.categories_total).sort((a, b) => b[1] - a[1]);
    const sections = groups.map(([category, total]) => {
      const items = data.expenses.filter(e => e.category === category);
      const bar = box("fill");
      bar.style.width = Math.min(100, 100 * Math.abs(total) / (Math.abs(data.total) || 1)) + "%";
      bar.style.background = colors[category] || colors.Other;
      return h("details", {}, h("summary", {}, caption(data.labels[category], items.length === 1 ? "1 payment" : items.length + " payments"),
        box("track", bar), price(total)), items.map(e => row(caption(payeeLabel(e),
          [fmt(e.paid_on), (e.cents < 0 ? "Refund · Bank #" : "Expense #") + e.id, purchaseDetail(e),
            e.bank_text && "Bank text · " + e.bank_text].filter(Boolean).join(" · ")),
          small(data.labels[e.account] || "No funding account"), price(e.cents))));
    });
    page.replaceChildren(box("card filters", from, to, update),
      box("card metrics", metric("Paid expenses", money(data.total)), metric("Payments", data.expenses.length),
        metric("Categories", groups.length)), card("Spending by category",
        sections.length ? sections : empty("No purchases in this period.")),
      note("Refunds reduce spending here. Expenses shows gross purchases. Transfers and invoice payments are excluded."));
  }


  const duration = minutes => Math.floor(minutes / 60) + "h " + String(minutes % 60).padStart(2, "0") + "m";
  const timeDetail = t => fmt(t.worked_on) + " · " + duration(t.minutes) + " at " + money(t.rate) + "/h";
  const timeDescription = t => h("span", { className: "time-description" },
    t.description || "No description · Entry #" + t.id);

  function timeCaption(t, unbilled = false) {
    const details = unbilled ? caption(t.customer, timeDescription(t)) : caption(timeDescription(t), timeDetail(t));
    for (const [label, value] of [["Service customer", t.service_customer_label], ["Service", t.service]]) {
      if (value) details.append(small([label + " · ", h("span", { className: "time-description" }, value)]));
    }
    return details;
  }

  function timeForm(entry = {}) {
    const minutes = input("minutes", entry.minutes ?? 60, { type: "number", min: 1, max: 1440, step: 1 });
    const rate = amount("rate", entry.rate ? decimal(entry.rate) : "");
    const total = small("");
    function update() {
      const cents = parseBalance(rate.value);
      total.textContent = cents > 0 && minutes.validity.valid ? "Line amount " +
        money(Math.floor((Number(minutes.value) * cents + 30) / 60)) : "Use whole minutes and a positive hourly rate.";
    }
    rate.oninput = minutes.oninput = update;
    update();
    const customer = input("customer", entry.customer, { maxLength: 100 });
    customer.setAttribute("list", "customers");
    const original = entry.description ?? "";
    const description = h("textarea", { name: "description", value: original, rows: 3, id: "time-description" });
    // A textarea normalizes line endings. Keep the source text when only other fields change.
    const initial = description.value;
    const text = () => description.value === initial ? original : description.value;
    const blank = input("blank_description", "yes", { type: "checkbox", required: false, checked: entry.description === "" });
    const hint = h("small", { id: "time-length", role: "status" });
    description.setAttribute("aria-describedby", hint.id);
    const limit = data.time_description_limit;
    function checkText() {
      blank.disabled = description.value !== "";
      description.disabled = blank.checked;
      description.required = !blank.checked;
      const count = Array.from(text()).length;
      const excess = count - limit;
      const message = excess > 0 ? "Remove " + excess + (excess === 1 ? " character" : " characters") + " before saving." : "";
      description.setCustomValidity(message);
      hint.className = message ? "error" : "";
      hint.textContent = count + " / " + limit + " characters" + (message ? " · " + message : "");
    }
    description.oninput = blank.onchange = checkText;
    checkText();
    const names = [...new Set([...data.unbilled, ...data.invoices].map(r => r.customer))];
    // Keep an invalid paste intact for correction, including line breaks.
    const serviceField = (label, name) => field(label + " (optional)",
      h("textarea", { name, rows: 1, className: "service-field", value: entry[name] ?? "" }));
    editor(entry.id ? "Edit billable time" : "Log billable time", [
      field("Customer", customer), h("datalist", { id: "customers" }, names.map(n => new Option(n))),
      dateField("Work date", "worked_on", entry.worked_on),
      box("pair", serviceField("Service customer", "service_customer_label"), serviceField("Service name", "service")),
      small("Use the service customer for a project or recipient. The customer above owes the invoice."),
      field("Description", description), hint,
      h("label", { className: "option" }, blank, "Leave description blank"),
      box("pair", field("Minutes", minutes), field("Hourly rate ($)", rate)), total
    ], "Save time", f => ["time", { ...f, description: text(), blank_description: blank.checked,
      minutes: Number(f.minutes), id: entry.id, revision: entry.revision },
      "Billable time saved"]);
  }

  const invoiceLabel = inv => inv.reference ? inv.reference + " (#" + inv.id + ")" : "#" + inv.id;

  function newInvoice() {
    const names = [...new Set(data.unbilled.map(r => r.customer))];
    const customer = choices("customer", names, names[0]);
    const list = box("choices");
    const total = strong("");
    const date = dateField("Invoice date", "issued_on");
    const selected = new Map();
    const positions = new Map();
    let cents = 0;
    const submit = editor("Create invoice", [field("Customer", customer),
      field("Invoice reference (optional)", h("textarea", { name: "reference", rows: 1, className: "service-field" })),
      field("Income account", choices("income", data.income, "Services")),
      box("pair", date, field("Due date (optional)", input("due", "", { type: "date", required: false }))),
      field("Payment terms (optional)", h("textarea", { name: "terms", rows: 1, className: "service-field" })),
      small("Payment terms describe the agreement. Enter a due date separately for aging."),
      note("Select time in invoice order. Uncheck and reselect a line to move it to the end."), list,
      total, small("The invoice stays local. No message will be sent.")], "Create invoice",
      fields => ["issue", { customer: fields.customer, issued_on: fields.issued_on, due: fields.due, income: fields.income,
        reference: fields.reference, terms: fields.terms, entries: [...selected.keys()],
        revisions: Object.fromEntries(selected), expected_cents: cents }, "Invoice created"]);
    function update() {
      let line = 1;
      for (const id of selected.keys()) positions.get(id).textContent = "Line " + line++;
      const items = data.unbilled.filter(t => selected.has(t.id));
      cents = tally(items, "cents");
      total.textContent = "Invoice total " + money(cents);
      submit.disabled = !items.length;
      date.lastChild.min = items.map(t => t.worked_on).sort().pop() || "1000-01-01";
    }
    function show() {
      selected.clear();
      positions.clear();
      list.replaceChildren();
      for (const t of data.unbilled.filter(t => t.customer === customer.value)) {
        const check = h("input", { type: "checkbox" });
        const position = badge("", "line-position");
        position.hidden = true;
        positions.set(t.id, position);
        check.onchange = () => {
          position.hidden = !check.checked;
          if (check.checked) selected.set(t.id, t.revision);
          else selected.delete(t.id);
          update();
        };
        const details = timeCaption(t);
        details.prepend(position);
        list.append(h("label", { className: "option" }, check, details, price(t.cents)));
      }
      update();
    }
    customer.onchange = show;
    show();
  }

  function payment(inv) {
    const date = dateField("Payment date", "paid_on", localToday() < inv.issued_on ? inv.issued_on : localToday());
    date.lastChild.min = inv.issued_on;
    const total = amount("amount", decimal(inv.balance));
    const others = data.invoices.filter(i => i.id !== inv.id && i.customer === inv.customer && !i.voided && i.balance > 0);
    const parts = [inv, ...others].map(i => {
      const control = amount("apply_" + i.id, i === inv ? decimal(i.balance) : "");
      control.required = i === inv;
      return { invoice: i, control };
    });
    const split = input("split", "yes", { type: "checkbox", required: false });
    const hold = input("hold", "yes", { type: "checkbox", required: false });
    const defaultAccount = "Unapplied cash payment income";
    const account = choices("credit_account", data.income, data.income.includes(defaultAccount) ? defaultAccount : "");
    const creditAccount = field("Income account until applied", account);
    const status = h("strong", { role: "status" });
    const amounts = box("choices", small("Enter the portion for each invoice. Leave unused invoices blank."),
      ...parts.map(({ invoice, control }) => field("Invoice " + invoiceLabel(invoice) +
        " · " + fmt(invoice.issued_on) + " · " + money(invoice.balance) + " due", control)), status);
    const selected = () => parts.filter(p => !p.control.disabled && p.control.value.trim());
    const allocated = () => selected().reduce((sum, p) => sum + (parseBalance(p.control.value) || 0), 0);
    function update() {
      amounts.hidden = !split.checked && !hold.checked;
      creditAccount.hidden = account.disabled = !hold.checked;
      for (const { invoice, control } of parts) {
        control.parentNode.hidden = control.disabled = amounts.hidden || (invoice !== inv && !split.checked);
      }
      const active = selected();
      date.lastChild.min = [inv.issued_on, ...active.map(p => p.invoice.issued_on)].sort().at(-1);
      const received = parseBalance(total.value);
      const applied = allocated();
      const invalid = active.find(p => !(parseBalance(p.control.value) > 0) ||
        parseBalance(p.control.value) > p.invoice.balance);
      status.textContent = invalid ? "Check the amount for invoice " + invoiceLabel(invalid.invoice) :
        !(received > 0) ? "Enter the amount received." : money(applied) + " applied · " +
        (applied === received ? "Fully allocated" : money(Math.abs(received - applied)) +
          (received < applied ? " over the payment total" : hold.checked ? " customer credit" : " left to apply"));
    }
    hold.onchange = split.onchange = total.oninput = amounts.oninput = update;
    update();
    const holding = "Undeposited payments";
    const banks = data.accounts.filter(code => !data.cards.includes(code));
    const destination = choices("deposit_to", [holding, ...banks], holding);
    editor("Record payment", [
      caption(inv.customer + " · Invoice " + invoiceLabel(inv), "Remaining balance " + money(inv.balance)),
      box("pair", field("Amount received ($)", total), date),
      field("Deposit to", destination),
      others.length ? h("label", { className: "option" }, split, "Apply to multiple invoices") : null,
      h("label", { className: "option" }, hold, "Keep remainder as customer credit"),
      amounts, creditAccount,
      note("Choose a bank to enter this payment in its register as uncleared. For a combined deposit, keep Undeposited payments.")
    ], "Record payment", () => {
      const body = { amount: total.value.trim(), paid_on: date.lastChild.value };
      if (destination.value !== holding) body.deposit_to = destination.value;
      if (split.checked || hold.checked) {
        if (split.checked && selected().length < 2) throw new Error("Enter another allocation or uncheck Apply to multiple invoices.");
        body.allocations = selected().map(({ invoice, control }) => ({
          invoice_id: invoice.id, expected_balance: invoice.balance, amount: control.value.trim()
        }));
        if (hold.checked) {
          const remaining = parseBalance(body.amount) - allocated();
          if (!(remaining > 0)) throw new Error("Leave a positive remainder or uncheck Keep remainder as customer credit.");
          body.credit = { account: account.value, amount: decimal(remaining) };
        }
      } else {
        Object.assign(body, { invoice_id: inv.id, expected_balance: inv.balance });
      }
      return ["pay", body, "Payment recorded"];
    });
  }

  function creditLabel(credit) {
    return credit.opening_ref ? "Opening credit " + credit.opening_ref : "Payment #" + (credit.payment_id ?? credit.id);
  }

  function applyCredit(credit, invoices) {
    const target = h("select", { name: "invoice_id", required: true },
      invoices.map(i => new Option("Invoice " + invoiceLabel(i) + " · " + fmt(i.issued_on) +
        " · " + money(i.balance) + " due", i.id)));
    const applied = amount("amount");
    const date = dateField("Application date", "applied_on", "");
    const invoice = () => invoices[target.selectedIndex];
    function update() {
      applied.value = decimal(Math.min(credit.remaining, invoice().balance));
      date.lastChild.min = [credit.first_day || credit.paid_on, invoice().issued_on].sort().at(-1);
    }
    target.onchange = update;
    update();
    editor("Apply credit", [
      caption(credit.customer + " · " + creditLabel(credit), money(credit.remaining) + " available"),
      field("Invoice", target), box("pair", field("Amount to apply ($)", applied), date),
      note(credit.opening_ref ? "Use the verified application date on or after " + credit.first_day + ". Opening cash stays unchanged." :
        "Use the date this credit was applied. The original payment and any deposit match stay in place.")
    ], "Apply credit", fields => ["apply-credit", {
      ...(credit.opening_credit_id ? { opening_credit_id: credit.opening_credit_id } : { payment_id: credit.payment_id }),
      invoice_id: invoice().id, expected_credit: credit.remaining,
      expected_balance: invoice().balance, amount: fields.amount.trim(), applied_on: fields.applied_on
    }, "Credit applied"]);
  }

  function invoiceDetail(inv) {
    const items = [
      caption(inv.customer, "Issued " + fmt(inv.issued_on)),
      ...inv.entries.map(t => row(timeCaption(t), price(t.cents))),
      row(strong("Invoice total"), price(inv.total))
    ];
    items.push(note("Income · " + data.labels[inv.income || "Services"]));
    if (inv.terms) items.push(h("p", { className: "time-description" }, "Payment terms · " + inv.terms));
    if (inv.due) items.push(note("Due " + fmt(inv.due)));
    if (inv.disputed) items.push(note("Disputed"));
    if (inv.brought) items.push(note("Opening item · " + inv.reference),
      ...inv.earlier.map(p => row(caption("Prior payment · " + fmt(p.day) +
        (p.applied_on ? " · Applied " + fmt(p.applied_on) : ""),
        p.ref ? p.ref + (p.line ? " · Deposited " + fmt(p.posted_on) +
          (p.statement_id ? " · Reconciled" : "") : " · Awaiting deposit") : "Settlement unknown"), price(-p.cents))));
    if (inv.voided) {
      editor("Voided invoice " + invoiceLabel(inv), [...items, note("This invoice is void. No payment is due.")]);
      return;
    }
    for (const p of inv.payments) {
      if (p.application_id) {
        const undo = { id: p.application_id };
        if (p.opening_credit_id) undo.opening_credit_id = p.opening_credit_id;
        items.push(row(caption("Credit applied " + fmt(p.applied_on),
          creditLabel(p) + " · Received " + fmt(p.paid_on)), price(-p.cents),
          action("Undo credit", () => confirmAction("Undo credit application?",
            "Return " + money(p.cents) + " to available credit and reopen that amount on this invoice. The payment and deposit are unchanged.",
            "Undo credit", "unapply-credit", undo, "Credit returned"), "plain")));
        continue;
      }
      const split = p.total_cents !== p.cents;
      const detail = p.credit_cents ? " · " + money(p.total_cents) + " received · " + money(p.credit_remaining) +
        " credit left · Applied to " + p.invoice_labels :
        split ? " · " + money(p.total_cents) + " across invoices " + p.invoice_labels : "";
      const locked = p.account || p.statement_id || p.credit_remaining !== p.credit_cents;
      const bank = data.labels[p.direct_account] || p.direct_account;
      const status = p.direct_account ? "Recorded in " + bank + " · " + (p.statement_id ? "Reconciled" : p.clearing || "Uncleared") +
        (p.account ? " · Matched · " + p.memo : " · No bank match") :
        p.account ? "Matched · " + p.account + " · " + p.memo : "No deposit linked";
      items.push(row(caption("Payment #" + p.id + " · " + fmt(p.paid_on) + detail, status),
        price(-p.cents), locked ? null : action("Undo", () => confirmAction("Undo payment?",
          (p.direct_account ? "This also removes " + money(p.total_cents) + " from the " + bank + " register. " : "") +
          (split ? "Remove the entire " + money(p.total_cents) + " payment from invoices " + p.invoice_labels +
            (p.credit_cents ? " and remove the " + money(p.credit_cents) + " credit" : "") +
            "? This restores each balance and moves no funds." :
            "The amount due will increase by " + money(p.cents) + ". This does not move funds."),
          "Undo payment", "remove-payment", { id: p.id }, "Payment removed"), "plain")));
    }
    items.push(row(strong("Balance due"), price(inv.balance)));
    if (inv.balance) items.push(action("Record payment", () => payment(inv), "primary"));
    if (!inv.brought && !inv.payments.length) items.push(action("Void invoice", () => confirmAction("Void invoice " + invoiceLabel(inv) + "?",
      "Its time entries will return to unbilled time so you can correct and invoice them again.",
      "Void invoice", "void", { id: inv.id }, "Invoice voided"), "plain"));
    editor("Invoice " + invoiceLabel(inv), items);
  }

  function billing() {
    $("#intro").textContent = "Log time, invoice it once and record payments already received.";
    const create = action("+ Create invoice", newInvoice, "primary");
    create.disabled = !data.unbilled.length;
    actions.append(h("a", { href: "/books#Aging" }, "Aging →"), action("Log time", () => timeForm()), create);
    const unbilled = data.unbilled.map(t => row(timeCaption(t, true), small(timeDetail(t)),
      price(t.cents), action("Edit", () => timeForm(t), "plain")));
    const invoices = data.invoices.map(inv => {
      const status = inv.voided ? "Void" : !inv.balance ? "Paid" : inv.balance === inv.total ? "Open" : "Partial";
      const details = ["Issued " + fmt(inv.issued_on)];
      if (inv.due) details.push("Due " + fmt(inv.due));
      else if (inv.balance) details.push("Missing due date");
      if (inv.disputed) details.push("Disputed");
      return row(caption(invoiceLabel(inv) + " · " + inv.customer, details.join(" · ")),
        badge(status, status === "Paid" ? "paid" : "neutral"),
        inv.overdue ? badge("Overdue", "overdue") : null,
        caption(money(inv.balance) + " due", money(inv.total) + " total"),
        action("View", () => invoiceDetail(inv)));
    });
    const credits = data.credits.filter(c => c.remaining).map(c => {
      const open = data.invoices.filter(i => i.customer === c.customer && !i.voided && i.balance > 0);
      const remove = c.opening_credit_id && c.remaining === c.cents ? action("Remove", () => confirmAction(
        "Remove opening credit?", "Remove " + money(c.cents) + " of credit for " + c.customer + " (" + c.opening_ref +
        ")? Opening cash stays unchanged.", "Remove credit", "remove-credit", { id: c.opening_credit_id },
        "Opening credit removed"), "plain") : null;
      return row(caption(c.customer + " · " + creditLabel(c), fmt(c.paid_on) + " · " + data.labels[c.account]),
        price(c.remaining), open.length ? action("Apply credit", () => applyCredit(c, open)) : small("No open invoices"), remove);
    });
    const net = tally(data.invoices, "balance") - tally(data.credits, "remaining");
    page.replaceChildren(box("card metrics", metric("Unbilled time", money(tally(data.unbilled, "cents"))),
      metric(credits.length ? "Net outstanding" : "Outstanding", money(net)),
      metric("Payments received", money(data.received))),
      ...(credits.length ? [card("Available customer credit", credits)] : []),
      card("Unbilled time", unbilled.length ? unbilled : empty("Log billable time to prepare an invoice.")),
      card("Invoices", invoices.length ? invoices : empty("Your invoices and payment history will appear here.")));
  }

  window.addEventListener("pageshow", event => { if (event.persisted) load(); });
  load();
})();
