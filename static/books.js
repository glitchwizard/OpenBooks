"use strict";

(() => {
  const page = $("#content");
  let data;
  let start = localToday().slice(0, 4) + "-01-01";
  let end = localToday();
  let tab = "Accounts";
  const views = { Accounts: accounts, Journal: journal, Opening: opening, Aging: aging, Financials: statements };
  if (Object.hasOwn(views, location.hash.slice(1))) tab = location.hash.slice(1);
  const node = (tag, style, ...children) => {
    const el = element(tag, undefined, style);
    el.append(...children.flat().filter(x => x != null));
    return el;
  };
  const box = (style, ...items) => node("div", style, ...items);
  const strong = text => element("strong", text);
  const small = text => element("small", text);
  const caption = (title, hint) => box("caption", strong(title), small(hint));
  const card = (title, ...items) => node("section", "card", element("h2", title), ...items);
  const row = (...items) => box("item", ...items);
  const panel = (...items) => box("panel", ...items);
  const metric = (title, amount) => box("metric", small(title), strong(amount));
  const field = (name, input) => node("label", "", name, input);
  const input = (value, type = "text") => Object.assign(element("input"), { type, value });
  const area = (placeholder, rows = 4) => Object.assign(element("textarea"), { placeholder, rows, spellcheck: false });
  const select = codes => node("select", "", new Option("Choose account…", ""),
    codes.map(code => new Option(data.labels[code], code)));
  const button = (text, action, style = "secondary") => {
    const b = element("button", text, style);
    b.type = "button";
    b.onclick = async () => {
      b.disabled = true;
      $("#book-error").hidden = true;
      try { await action(); }
      catch (error) {
        const alert = $("#book-error");
        alert.hidden = false;
        alert.textContent = error.message;
        alert.focus();
      } finally { b.disabled = false; }
    };
    return b;
  };
  const submit = async (route, fields, message) => {
    await request("/api/books/" + route, "POST", fields);
    await load();
    notify(message);
  };
  function period() {
    const from = input(start, "date"), through = input(end, "date");
    return box("card filters", field("From", from), field("Through", through), button("Run report", async () => {
      if (!from.value || !through.value || from.value > through.value) throw Error("Check the range.");
      start = from.value;
      end = through.value;
      await load();
    }, "primary"));
  }

  function accounts() {
    const table = data.chart.map(r => row(caption(data.labels[r.code], [r.code, r.source_id].filter(Boolean).join(" · ")),
      element("span", r.section, "badge"), small(r.active ? r.builtin ? "Built in" : "Mapped" : "Inactive")));
    const csv = area("code,name,type,parent,active\nops,Operating,bank,,yes\ncard1,Company card,card,,yes", 5);
    const preview = box("book-preview");
    csv.oninput = () => preview.replaceChildren();
    const review = button("Preview accounts", async () => {
      const text = csv.value;
      const result = await request("/api/books/preview", "POST", { csv: text });
      if (text !== csv.value) return;
      preview.replaceChildren(...result.rows.map(r => row(caption(r.name, [r.code, r.section, r.source_id, r.parent,
        r.active ? "Active" : "Inactive"].filter(Boolean).join(" · ")), strong(r.action),
        r.duplicate ? small("Possible duplicate · verify code") : null)));
      if (result.errors.length) preview.append(...result.errors.map(t => element("p", t, "panel error")));
      else preview.append(panel(button("Confirm mapping", () =>
        submit("chart", { csv: text, token: result.token }, "Accounts saved"), "primary")));
    });
    const funding = data.unassigned.map(r => {
      const account = select(data.accounts);
      account.setAttribute("aria-label", "Funding for " + payeeLabel(r) + " #" + r.id);
      return row(caption(payeeLabel(r), r.paid_on + " · Expense " + r.id), strong(money(r.cents)), account,
        button("Assign", () => submit("fund", { id: r.id, account: account.value }, "Funding assigned")));
    });
    const assigned = data.assigned.map(r =>
      row(caption(payeeLabel(r), r.paid_on + " · Expense " + r.id + " · " + data.labels[r.account]),
        strong(money(r.cents)), button("Undo assignment", () =>
          submit("fund", { id: r.id, previous: r.account }, "Review the original payment account"))));
    page.replaceChildren(box("card metrics", metric("Active accounts", data.chart.filter(r => r.active).length),
      metric("Bank and card", data.accounts.length), metric("Missing funding", funding.length)),
      card("Map accounts", box("panel book-inputs", field("Paste comma-separated rows with the header shown", csv),
        small("Types · bank, card, income, expense, asset, liability, equity. Keep codes stable. Use a parent code only for the same type. Set active to yes or no. Optionally append source_id,section for stable original IDs and reporting. Section is the type, other_income or other_expense."),
        review), preview),
      funding.length ? node("details", "card", node("summary", "", caption("Review funding · " + funding.length,
        "Link a bank entry or assign the original account. Unassigned purchases affect your balances.")), funding) : "",
      assigned.length ? node("details", "card", node("summary", "", caption("Assigned funding · " + assigned.length,
        "Undo an incorrect assignment before choosing a different account.")), assigned) : "",
      card("Chart of accounts", table));
  }

  function opening() {
    if (data.cutoff) {
      page.replaceChildren(card("Prior close · " + data.cutoff,
        panel("Opening balances are recorded. Check the Journal at this date. Restore your pre-import copy to start again.")),
        card("Still outstanding", data.carry.length ? data.carry.map(r => row(
          caption(r.ref, data.labels[r.account]), strong(money(r.cents)))) : panel("No opening items to clear.")));
      return;
    }
    const day = input("", "date");
    const csv = area("account,balance,statement\nChecking,940,1000\nOwner equity,-940,");
    const carry = area("account,reference,amount\nChecking,check-21,-60", 3);
    const preview = box("book-preview");
    const read = () => ({ day: day.value, csv: csv.value, carry: carry.value.trim() });
    for (const el of [day, csv, carry]) el.oninput = () => preview.replaceChildren();
    const review = button("Preview opening", async () => {
      const details = read();
      const plan = await request("/api/books/start", "POST", details);
      if (JSON.stringify(details) !== JSON.stringify(read())) return;
      preview.replaceChildren(...Object.entries(plan.balances).map(([k, v]) =>
        row(caption(data.labels[k], plan.bank[k] == null ? "" : "Statement " + money(plan.bank[k])), strong(money(v)))),
        ...Object.entries(plan.carry).map(([ref, [code, amount]]) =>
          row(caption("Outstanding · " + ref, data.labels[code]), strong(money(amount)))),
        panel(button("Confirm opening on " + plan.day, () => submit("open",
          { ...details, token: plan.token }, "Opening saved"), "primary")));
    });
    page.replaceChildren(card("Bring forward a verified close", box("panel book-inputs",
      small("Start in empty books. Stop the server and copy your database before importing. Use debits as positive and credits as negative. Enter a card debt as negative in both columns."),
      field("Prior closing date", day), field("Accounts · book balance and statement balance", csv),
      small("Use account codes from Accounts. Include bank and card statements. Leave the last column blank for other accounts."),
      field("Outstanding items already included in the book balances (optional)", carry),
      small("Enter payments as negative. When a bank entry arrives, match the opening item once."), review), preview));
  }

  function entryLabel(r) {
    const memo = r.memo || (r.source.startsWith("Expense ") ? "Unknown payee" : "");
    let label = memo ? r.source + " · " + memo : r.source;
    if (!memo && r.bank_description && r.source.startsWith("Bank ")) label += " · Deposit memo · Blank";
    return [label, r.recorded_name && "Recorded name · " + r.recorded_name,
      r.income_description && "Income line · " + r.income_description].filter(Boolean).join(" · ");
  }

  function journal() {
    const groups = new Map();
    for (const r of data.entries) {
      if (!groups.has(r.id)) groups.set(r.id, []);
      groups.get(r.id).push(r);
    }
    const items = [...groups.values()].map(lines => {
      const r = lines[0];
      return node("details", "", node("summary", "",
        caption(entryLabel(r), r.day + " · #" + r.id + " · " +
          (r.reversal_of ? "Reverses #" + r.reversal_of + " · " : "") + r.reason),
        strong(money(lines.reduce((n, x) => n + Math.max(0, x.cents), 0)))),
        lines.map(x => row(x.equity_description ? caption(data.labels[x.account], "Equity line · " + x.equity_description)
          : data.labels[x.account], small(x.cents > 0 ? "Debit" : "Credit"), strong(money(Math.abs(x.cents))))));
    });
    page.replaceChildren(period(), card("Cash basis · " + items.length + " entries",
      items.length ? items : panel("No activity in these dates.")));
  }

  function bringForward() {
    const customer = input(""), ref = input(""), original = input("");
    const issued = input("", "date"), due = input("", "date"), disputed = input("", "checkbox");
    const terms = area("Net 30", 1);
    const history = area("date,amount,reference\n2024-01-20,30.00,incoming", 3);
    const income = select(data.income);
    income.value = "Services";
    const save = button("Bring forward invoice", () => submit("invoice", {
      customer: customer.value, reference: ref.value, issued_on: issued.value, due: due.value, terms: terms.value,
      amount: original.value, income: income.value, disputed: disputed.checked, history: history.value.trim()
    }, "Open invoice saved"), "primary");
    return node("details", "card", node("summary", "", caption("Bring forward an open invoice",
      "Recreate a balance without billing old hours or recording income again.")),
      box("filters", field("Customer", customer), field("Original reference", ref), field("Original amount ($)", original), field("Income account", income),
        field("Issue date", issued), field("Due date, if known", due), field("Disputed", disputed)),
      box("panel book-inputs", field("Payment terms (optional)", terms),
        small("Enter the original wording on one line, up to 500 characters. Only the due date affects aging."),
        field("Payments through the prior close (optional)", history),
        small("Use date,amount or add a reference column to link an outstanding opening deposit. Leave the reference blank when uncertain."),
        small("For advances use date,amount,reference,applied_on. Enter the date received first and the verified application date last for every row. Both must be through the prior close."), save));
  }

  function bringCredit() {
    const customer = input(""), reference = input(""), paid = input("", "date"), remaining = input("");
    paid.max = data.cutoff;
    const account = select(data.income);
    if (data.income.includes("Unapplied cash payment income")) account.value = "Unapplied cash payment income";
    const save = button("Save opening credit", () => submit("credit", {
      customer: customer.value, reference: reference.value, paid_on: paid.value,
      amount: remaining.value, account: account.value
    }, "Opening credit saved"), "primary");
    return node("details", "card", node("summary", "", caption("Bring forward a customer credit",
      "Use the unapplied amount already included in cash at " + data.cutoff + ".")),
      box("filters", field("Customer", customer), field("Original payment reference", reference),
        field("Receipt date", paid), field("Unused amount ($)", remaining), field("Income account", account)),
      box("panel book-inputs", small("Enter only the balance still available at the close. Apply it later in Invoices. No new payment or deposit will be recorded."), save));
  }

  function aging() {
    const through = input(end, "date");
    const run = button("Check balances", async () => {
      if (!through.value) throw Error("Select an as-of date.");
      end = through.value;
      if (start > end) start = end.slice(0, 4) + "-01-01";
      await load();
    }, "primary");
    const buckets = ["Current", "1–30", "31–60", "61–90", "Over 90", "Missing due date"];
    const groups = buckets.map(group => {
      const list = data.aging.filter(r => r.group === group);
      const total = list.reduce((n, r) => n + r.cents, 0);
      return node("details", "", node("summary", "", caption(group, list.length + " open"), strong(money(total))),
        list.map(r => row(caption(r.customer + " · " + r.reference,
          r.received_on ? "Credit received " + r.received_on + (r.applied_on ? " · Applies " + r.applied_on : " · Unapplied") :
            (r.due ? "Due " + r.due : "Review terms") + (r.disputed ? " · Disputed" : "")), strong(money(r.cents)))));
    });
    page.replaceChildren(box("card filters", field("As of", through), run,
      metric("Outstanding", money(data.aging.reduce((n, r) => n + r.cents, 0)))),
      card("Days past due", groups), ...(data.cutoff ? [bringForward(), bringCredit()] :
        [panel("Set an opening before bringing forward invoices or customer credits.")]));
  }

  function download(name, rows) {
    function cell(v) {
      let s = String(v);
      if (typeof v === "string" && /^\s*[=+@-]/.test(s)) s = "'" + s;
      return '"' + s.replaceAll('"', '""') + '"';
    }
    const csv = rows.map(values => values.map(cell).join(",")).join("\r\n");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    link.download = "OpenBooks-" + name + "-" + end + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function accountDetail(account, amount, description) {
    const list = data.entries.filter(r => r.account === account.code);
    return node("details", "", node("summary", "", caption(data.labels[account.code], description), strong(money(amount))),
      list.length ? list.map(r => row(caption(entryLabel(r), r.day + " · Journal #" + r.id +
        (r.reversal_of ? " · Reversal" : "")), small(r.cents > 0 ? "Debit" : "Credit"), strong(money(Math.abs(r.cents))))) :
        panel("No activity in this period. Use an earlier From date to inspect the opening."));
  }

  function statements() {
    const f = data.financials;
    const activity = f.rows.filter(r => r.debit || r.credit || r.opening);
    const byType = (...types) => activity.filter(r => types.includes(r.kind));
    const groups = [["income", "Income"], ["expense", "Operating expenses"], ["operating", "Operating profit"],
      ["other_income", "Other income"], ["other_expense", "Other expenses"]];
    const section = key => activity.filter(r => r.section === key);
    const line = r => (r.debit - r.credit) * (r.kind === "income" ? -1 : 1);
    const save = button("Export reports", () => download("cash-basis", [
      ["Cash basis", start, end, "Amounts in dollars · debit positive in trial balance"],
      ["Profit and loss", "Account", "Amount"],
      ...groups.flatMap(([key, title]) => [...section(key).map(r => [key, data.labels[r.code], line(r) / 100]),
        [title, "Subtotal", f.sections[key] / 100]]),
      ["Net profit", "", f.profit / 100],
      ["Balance sheet", "Assets", "Liabilities", "Equity", "Prior results", "Current year result"],
      [end, f.assets / 100, f.liabilities / 100, f.equity / 100, f.prior / 100, f.earnings / 100],
      ["Trial balance", "Account", "Type", "Opening", "Debits", "Credits", "Ending"],
      ...activity.map(r => [r.code, data.labels[r.code], r.kind, r.opening / 100, r.debit / 100, r.credit / 100, r.ending / 100]),
      ["Journal", "Date", "Source", "Memo", "Account", "Debit", "Credit",
        "Expense description", "Bank description", "Original bank text", "Income line description", "Recorded name",
        "Equity line description"],
      ...data.entries.map(r => [r.id, r.day, r.source, r.memo, r.account,
        Math.max(r.cents, 0) / 100, Math.max(-r.cents, 0) / 100,
        r.description || "", r.bank_description || "", r.bank_text || "", r.income_description || "", r.recorded_name || "",
        r.equity_description || ""])
    ]));
    const position = r => accountDetail(r, r.ending * (["bank", "asset"].includes(r.kind) ? 1 : -1), r.kind);
    const compare = area("account,balance\nChecking,860.00\ncard1,-60.00\nOwner equity,-800.00", 3);
    const results = box("comparison");
    compare.oninput = () => results.replaceChildren();
    const check = button("Compare accounts", () => {
      const [header, ...lines] = compare.value.trim().split(/\r?\n/);
      if (header !== "account,balance" || !lines.length) throw Error("Include the account,balance header and account codes.");
      const source = new Map();
      for (const text of lines) {
        const [key, amount, ...extra] = text.split(",");
        if (extra.length || !f.rows.some(r => r.code === key) || source.has(key) || !/^-?\d{1,12}(\.\d{1,2})?$/.test(amount || ""))
          throw Error("Check the account code and amount on " + text);
        source.set(key, Math.round(Number(amount) * 100));
      }
      const differences = f.rows.filter(r => r.ending !== (source.get(r.code) || 0));
      results.replaceChildren(...differences.map(r => row(caption(data.labels[r.code],
        source.has(r.code) ? "Source " + money(source.get(r.code)) : "Missing in source"),
        strong("Difference " + money(r.ending - (source.get(r.code) || 0))))));
      if (!differences.length) results.append(panel("All supplied balances agree. Omitted accounts have zero balances."));
    });
    page.replaceChildren(period(), row(strong("Cash basis · " + start + " through " + end), save),
      data.unassigned.length ? panel("Review missing funding in Accounts before relying on these balances.") : "",
      card("Profit and loss", box("metrics", metric("Income", money(f.income)), metric("Expenses", money(f.expense)),
        metric("Net profit", money(f.profit))), groups.flatMap(([key, title]) =>
          [row(strong(title), strong(money(f.sections[key]))), ...section(key).map(r => accountDetail(r, line(r), title))])),
      card("Balance sheet · " + end, box("metrics", metric("Assets", money(f.assets)),
        metric("Liabilities", money(f.liabilities)), metric("Equity", money(f.equity))),
        byType("bank", "asset", "card", "liability", "equity").map(position),
        row("Prior-year results since opening", strong(money(f.prior))),
        row("Current calendar year", strong(money(f.earnings))),
        panel("Unpaid invoices are shown separately in Aging. Customer payments count on the date received.")),
      card("Trial balance · " + end, box("metrics", metric("Ending debits", money(f.debits)),
        metric("Ending credits", money(f.credits)), metric("Difference", money(f.debits - f.credits))),
        panel("Cumulative before closing income and expenses. Debits are positive, credits negative. Expand an account for activity within this period."),
        activity.map(r => accountDetail(r, r.ending, "Opening " + money(r.opening) + " · Debits " + money(r.debit) + " · Credits " + money(r.credit)))),
      card("Check the trial balance", box("panel book-inputs", field("Source balances by code · credits negative", compare), check), results));
  }

  function render() {
    $("#actions").replaceChildren(...Object.keys(views).map(key => button(key, () => {
      tab = key;
      history.replaceState(null, "", "#" + key);
      render();
    }, tab === key ? "primary" : "secondary")));
    $("#book-error").hidden = true;
    views[tab]();
  }

  async function load() {
    page.setAttribute("aria-busy", "true");
    try {
      data = await request("/api/books?" + new URLSearchParams({ start, end }));
      $("#demo").hidden = !data.demo;
      render();
    } finally { page.removeAttribute("aria-busy"); }
  }
  document.body.classList.add("books");
  $("#intro").textContent = "Map your accounts and follow each amount back to its source.";
  const error = element("p", "", "error");
  error.id = "book-error";
  error.role = "alert";
  error.tabIndex = -1;
  page.before(error);
  load().catch(e => page.replaceChildren(panel(e.message, button("Retry", load))));
})();
