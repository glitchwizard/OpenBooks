"use strict";

(() => {
  const page = $("#content");
  let data;
  let start = localToday().slice(0, 4) + "-01-01";
  let end = localToday();
  let tab = "Accounts";
  const views = { Accounts: accounts, Journal: journal };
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
    const table = data.chart.map(r => row(caption(data.labels[r.code], r.code),
      element("span", r.kind, "badge"), small(r.active ? r.builtin ? "Built in" : "Mapped" : "Inactive")));
    const csv = area("code,name,type,parent,active\nops,Operating,bank,,yes\ncard1,Company card,card,,yes", 5);
    const preview = box("book-preview");
    csv.oninput = () => preview.replaceChildren();
    const review = button("Preview accounts", async () => {
      const text = csv.value;
      const result = await request("/api/books/preview", "POST", { csv: text });
      if (text !== csv.value) return;
      preview.replaceChildren(...result.rows.map(r => row(caption(r.name, [r.code, r.kind, r.parent,
        r.active ? "Active" : "Inactive"].filter(Boolean).join(" · ")), strong(r.action),
        r.duplicate ? small("Possible duplicate · verify code") : null)));
      if (result.errors.length) preview.append(...result.errors.map(t => element("p", t, "panel error")));
      else preview.append(panel(button("Confirm mapping", () =>
        submit("chart", { csv: text, token: result.token }, "Accounts saved"), "primary")));
    });
    const funding = data.unassigned.map(r => {
      const account = select(data.accounts);
      account.setAttribute("aria-label", "Funding for " + r.payee + " #" + r.id);
      return row(caption(r.payee, r.paid_on + " · Expense " + r.id), strong(money(r.cents)), account,
        button("Assign", () => submit("fund", { id: r.id, account: account.value }, "Funding assigned")));
    });
    page.replaceChildren(box("card metrics", metric("Active accounts", data.chart.filter(r => r.active).length),
      metric("Bank and card", data.accounts.length), metric("Missing funding", funding.length)),
      card("Map accounts", box("panel book-inputs", field("Paste comma-separated rows with the header shown", csv),
        small("Types · bank, card, income, expense, asset, liability, equity. Keep codes stable. Use a parent code only for the same type. Set active to yes or no."),
        review), preview),
      funding.length ? node("details", "card", node("summary", "", caption("Review funding · " + funding.length,
        "Link a bank entry or assign the original account. Unassigned purchases affect your balances.")), funding) : "",
      card("Chart of accounts", table));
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
        caption(r.source + " · " + r.memo, r.day + " · #" + r.id + " · " +
          (r.reversal_of ? "Reverses #" + r.reversal_of + " · " : "") + r.reason),
        strong(money(lines.reduce((n, x) => n + Math.max(0, x.cents), 0)))),
        lines.map(x => row(data.labels[x.account], small(x.cents > 0 ? "Debit" : "Credit"), strong(money(Math.abs(x.cents))))));
    });
    page.replaceChildren(period(), card("Cash basis · " + items.length + " entries",
      items.length ? items : panel("No activity in these dates.")));
  }

  function render() {
    $("#actions").replaceChildren(...Object.keys(views).map(key => button(key, () => {
      tab = key;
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
