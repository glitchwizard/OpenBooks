"use strict";

const $ = (selector) => document.querySelector(selector);
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (cents) => usd.format(cents / 100);

const payeeLabel = expense => expense.payee || "Unknown payee";

const itemLabel = item => item.description + " · " + money(item.cents);
function purchaseDetail(expense) {
  const parts = [expense.description, ...(expense.items || []).map(itemLabel)];
  return parts.filter(Boolean).join(" · ");
}

let noticeTimer;

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function notify(message) {
  clearTimeout(noticeTimer);
  $("#notice").textContent = message;
  noticeTimer = setTimeout(() => { $("#notice").textContent = ""; }, 3200);
}

async function request(path, method = "GET", data) {
  const response = await fetch(path, {
    method,
    headers: data ? { "Content-Type": "application/json" } : {},
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

const pad = (number) => String(number).padStart(2, "0");
const monthName = (month, style = "long") => new Date(month + "-01T12:00:00")
  .toLocaleDateString("en-US", { month: style, ...(style === "long" && { year: "numeric" }) });

function localToday() {
  const now = new Date();
  return [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join("-");
}

function shiftMonth(month, delta) {
  const [year, index] = month.split("-").map(Number);
  const d = new Date(year, index - 1 + delta, 1);
  return d.getFullYear() + "-" + pad(d.getMonth() + 1);
}

const colors = {
  Rent: "#108c70", Travel: "#8a79dc", Software: "#539eeb", "Office supplies": "#efa64b",
  Utilities: "#e5788d", Meals: "#47b9bd", Advertising: "#c16bc1", Equipment: "#6aab69",
  Insurance: "#687cce", "Professional services": "#b98162", Transport: "#84982e", Other: "#8694ab",
};
const icons = { Rent: "rent", Travel: "travel", Software: "software", "Office supplies": "office",
  Utilities: "utilities", Meals: "meals" };

let accountLabels = {};
let month = localToday().slice(0, 7);
let chartEnd = month;
let requestId = 0;
const form = $("#expense-form");

function api(path, method, data) {
  return request("/api/expenses" + path, method, data);
}

async function showMonth(selected) {
  const id = ++requestId;
  month = selected;
  $("#month").textContent = monthName(month);
  $("#previous").disabled = month === "1000-01";
  $("#next").disabled = month === "9999-12";
  $("#load-error").hidden = true;
  $("#report").setAttribute("aria-busy", "true");
  try {
    const data = await api("?month=" + month);
    if (id !== requestId) return;
    $("#demo").hidden = !data.demo;
    $("#sections").hidden = !data.bank_review;
    $("#total").textContent = money(data.totals[month] || 0);
    accountLabels = data.labels;
    renderChart(data.totals);
    renderBreakdown(data.expenses);
    renderRows(data.expenses, data.categories);
    if (form.elements.category.length === 1) {
      data.categories.forEach(name => form.elements.category.add(new Option(accountLabels[name], name)));
    }
    $("#add").disabled = false;
    $("#report").hidden = false;
  } catch (error) {
    if (id !== requestId) return;
    $("#load-error span").textContent = "Could not load expenses. Check the local server and retry.";
    $("#load-error").hidden = false;
    $("#report").hidden = true;
    $("#add").disabled = true;
    console.error(error);
  } finally {
    if (id === requestId) $("#report").removeAttribute("aria-busy");
  }
}

function renderChart(totals) {
  // Keep the bars stationary when someone selects a different visible month.
  if (month > chartEnd) chartEnd = month;
  if (month < shiftMonth(chartEnd, -5)) chartEnd = shiftMonth(month, 5);
  const months = Array.from({ length: 6 }, (_, i) => shiftMonth(chartEnd, i - 5));
  const max = Math.max(...months.map(key => totals[key] || 0));
  const unit = 10 ** Math.floor(Math.log10(Math.max(1, max / 3)));
  const tick = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map(x => Math.round(x * unit))
    .find(n => n * 3 >= max);
  const chart = $("#chart");
  chart.replaceChildren();
  for (let i = 0; i <= 3; i++) {
    const amount = tick * i / 100;
    const label = amount >= 1000
      ? "$" + (amount >= 1e6 ? amount / 1e6 + "m" : amount / 1000 + "k")
      : "$" + amount;
    const line = element("div", undefined, "gridline");
    line.style.bottom = (i / 3 * 100) + "%";
    line.setAttribute("aria-hidden", "true");
    if (max || i === 0) line.append(element("span", label));
    chart.append(line);
  }
  for (const key of months) {
    const cents = totals[key] || 0;
    const button = element("button", undefined, "bar");
    button.setAttribute("aria-label", monthName(key) + ", " + money(cents));
    button.setAttribute("aria-pressed", String(key === month));
    const column = element("span", undefined, "column");
    column.style.height = (100 * cents / (3 * tick)) + "%";
    if (cents) column.style.minHeight = "3px";
    column.append(element("span", money(cents), "tooltip"));
    button.append(column, element("span", monthName(key, "short"), "bar-label"));
    button.onclick = async () => {
      const byKeyboard = button.matches(":focus-visible");
      await showMonth(key);
      if (byKeyboard) $('.bar[aria-pressed="true"]')?.focus();
    };
    chart.append(button);
  }
}

function renderBreakdown(expenses) {
  const groups = new Map();
  let total = 0;
  for (const { category, cents } of expenses) {
    groups.set(category, (groups.get(category) || 0) + cents);
    total += cents;
  }
  const ring = $("#ring");
  const legend = $("#legend");
  legend.replaceChildren();
  ring.replaceChildren();
  $("#quantity").replaceChildren(element("strong", expenses.length),
    element("span", expenses.length === 1 ? "expense" : "expenses"));
  let offset = 0;
  function segment(portion, color, gap) {
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    const space = Math.min(gap, portion / 3);
    for (const [name, value] of Object.entries({
      cx: 60, cy: 60, r: 51, fill: "none", stroke: color, "stroke-width": 16,
      pathLength: 100, "stroke-dasharray": (portion - space) + " 100",
      "stroke-dashoffset": -offset - space / 2, transform: "rotate(-90 60 60)",
    })) circle.setAttribute(name, value);
    ring.append(circle);
    offset += portion;
  }
  if (!total) {
    segment(100, "#e9eeef", 0);
    legend.append(element("li", "Your categories will appear here.", "no-data"));
  }
  for (const [category, cents] of [...groups].sort((a, b) => b[1] - a[1])) {
    const item = element("li");
    const color = colors[category] || colors.Other;
    item.style.setProperty("--color", color);
    item.append(element("span", accountLabels[category]), element("strong", money(cents)));
    legend.append(item);
    segment(cents / total * 100, color, groups.size > 1 ? 0.55 : 0);
  }
}

function confirmCorrection(expense, category) {
  const dialog = $("#correction");
  $("#correction-detail").textContent = payeeLabel(expense) + " · " + money(expense.cents)
    + " on " + expense.paid_on + " · " + accountLabels[expense.statement_account]
    + " statement ending " + expense.ended_on;
  $("#correction-categories").textContent = accountLabels[expense.category] + " → " + accountLabels[category];
  dialog.returnValue = "";
  dialog.querySelector(".secondary").onclick = () => dialog.close();
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue === "correct");
    dialog.showModal();
  });
}

function categoryField(expense, categories) {
  const chip = element("div", undefined, "chip");
  chip.style.setProperty("--color", colors[expense.category] || colors.Other);
  const icon = Object.hasOwn(icons, expense.category) ? icons[expense.category] : "receipt";
  // The only markup here is a reference to our own fixed set of symbols.
  chip.innerHTML = '<svg aria-hidden="true"><use href="#' + icon + '"/></svg>';
  chip.append(element("span", accountLabels[expense.category]));
  chip.insertAdjacentHTML("beforeend", '<svg class="arrow" aria-hidden="true"><use href="#down"/></svg>');
  const select = element("select");
  select.setAttribute("aria-label", "Category for " + payeeLabel(expense) + " on " + expense.paid_on);
  if (!categories.includes(expense.category)) {
    const inactive = new Option(accountLabels[expense.category] + " · Inactive", expense.category, false, true);
    inactive.disabled = true;
    select.add(inactive);
  }
  for (const category of categories) {
    select.add(new Option(accountLabels[category], category, false, category === expense.category));
  }
  select.onchange = async () => {
    const hadFocus = document.activeElement === select;
    select.disabled = true;
    try {
      const change = { id: expense.id, category: select.value };
      if (expense.statement_id) {
        select.value = expense.category;
        if (!await confirmCorrection(expense, change.category)) {
          select.disabled = false;
          select.focus({ preventScroll: true });
          return;
        }
        await request("/api/books/reclassify", "POST", { ...change,
          statement_id: expense.statement_id, previous: expense.category });
      } else {
        await api("", "PATCH", change);
      }
      await showMonth(month);
      if (hadFocus && document.activeElement === document.body) {
        document.getElementById(select.id)?.focus({ preventScroll: true });
      }
      notify("Category updated");
    } catch (err) {
      select.disabled = false;
      select.value = expense.category;
      notify(err.message);
    }
  };
  select.id = "category-" + expense.id;
  chip.append(select);
  return chip;
}

function renderRows(expenses, categories) {
  $("#count").textContent = expenses.length;
  $("table").hidden = !expenses.length;
  $("#empty").hidden = !!expenses.length;
  $("#empty-title").textContent = "No expenses in " + monthName(month);
  const rows = $("#rows");
  rows.replaceChildren();
  for (const expense of expenses) {
    const row = rows.insertRow();
    const day = new Date(expense.paid_on + "T12:00:00")
      .toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
    row.insertCell().textContent = payeeLabel(expense);
    const dateCell = row.insertCell();
    dateCell.textContent = day;
    if (expense.statement_id) dateCell.append(element("small", "Reconciled", "item-detail"));
    row.insertCell().append(categoryField(expense, categories));
    const detail = row.insertCell();
    detail.textContent = expense.description || (expense.items ? "" : "—");
    for (const item of expense.items || []) detail.append(element("span", itemLabel(item), "item-detail"));
    row.insertCell().textContent = money(expense.cents);
  }
}

function dollars(value) {
  const text = value.trim().replace(/^\./, "0.");
  return /^[0-9]{1,3}(,[0-9]{3})+(\.[0-9]{1,2})?$/.test(text) ? text.replaceAll(",", "") : text;
}

function purchaseItems() {
  return Array.from($("#items").children, row => {
    const [description, amount] = row.querySelectorAll("input");
    return { description: description.value, amount: dollars(amount.value) };
  });
}

function updateItemTotal() {
  const lines = purchaseItems();
  const amounts = lines.map(({ amount }) => {
    if (!/^\d{1,9}(\.\d{1,2})?$/.test(amount)) return 0;
    const [whole, fraction = ""] = amount.split(".");
    return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  });
  $("#items-total").textContent = lines.length ? "Items total " + money(amounts.reduce((a, b) => a + b, 0)) : "";
}

function refreshItems() {
  updateItemTotal();
  $("#add-items").textContent = $("#items").childElementCount ? "+ Add another item" : "+ Add items";
  Array.from($("#items").children).forEach((row, index) => {
    const [description, amount, remove] = row.querySelectorAll("input, button");
    description.setAttribute("aria-label", "Item description " + (index + 1));
    amount.setAttribute("aria-label", "Item amount " + (index + 1));
    remove.setAttribute("aria-label", "Remove item " + (index + 1));
  });
}

function bindPurchaseItems(makeRow, initialCount) {
  const items = $("#items");
  items.oninput = updateItemTotal;
  $("#add-items").onclick = () => {
    const count = items.childElementCount ? 1 : initialCount;
    for (let i = 0; i < count; i++) {
      const row = makeRow();
      row.querySelector("button").onclick = () => {
        row.remove();
        refreshItems();
        $("#add-items").focus();
      };
      items.append(row);
      if (i === 0) row.querySelector("input").focus();
    }
    refreshItems();
  };
}

const picker = $("#picker");
function renderPicker(year) {
  $("#year").textContent = year;
  $("#prev-year").disabled = year <= 1000;
  $("#next-year").disabled = year >= 9999;
  $("#months").replaceChildren();
  for (let i = 1; i <= 12; i++) {
    const key = year + "-" + pad(i);
    const btn = element("button", monthName(key, "short"));
    btn.setAttribute("aria-label", monthName(key));
    btn.setAttribute("aria-pressed", String(key === month));
    btn.onclick = () => {
      picker.close();
      showMonth(key);
    };
    $("#months").append(btn);
  }
}

// Both pages use the formatting, request and notification helpers above.
if (form) {
  $("#retry").onclick = () => showMonth(month);
  $("#previous").onclick = () => showMonth(shiftMonth(month, -1));
  $("#next").onclick = () => showMonth(shiftMonth(month, 1));
  $("#choose").onclick = () => {
    renderPicker(Number(month.slice(0, 4)));
    picker.showModal();
    $('#months [aria-pressed="true"]').focus();
  };
  $("#prev-year").onclick = () => renderPicker(Number($("#year").textContent) - 1);
  $("#next-year").onclick = () => renderPicker(Number($("#year").textContent) + 1);
  picker.onclick = event => { if (event.target === picker) picker.close(); };

  const entry = $("#entry");
  const items = $("#items");
  bindPurchaseItems(() => $("#item-template").content.firstElementChild.cloneNode(true), 2);
  $("#add").onclick = () => {
    form.reset();
    items.replaceChildren();
    refreshItems();
    $("#form-error").hidden = true;
    const today = localToday();
    form.elements.paid_on.value = month === today.slice(0, 7) ? today : month + "-01";
    entry.showModal();
  };
  form.querySelectorAll(".close").forEach(button => {
    button.onclick = () => { if (!$("#save").disabled) entry.close(); };
  });
  entry.oncancel = event => { if ($("#save").disabled) event.preventDefault(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if ($("#save").disabled) return;
    const fields = Object.fromEntries(new FormData(form));
    fields.amount = dollars(fields.amount);
    if (items.childElementCount) fields.items = purchaseItems();
    $("#save").disabled = true;
    $("#form-error").hidden = true;
    try {
      await api("", "POST", fields);
      entry.close();
      await showMonth(fields.paid_on.slice(0, 7));
      notify("Expense saved");
    } catch (error) {
      $("#form-error").textContent = error instanceof TypeError
        ? "Could not confirm the save. Check the local server and your expense list." : error.message;
      $("#form-error").hidden = false;
    } finally {
      $("#save").disabled = false;
    }
  };

  window.addEventListener("pageshow", event => {
    if (event.persisted) showMonth(month);
  });
  showMonth(month);
}
