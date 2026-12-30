"use strict";

(() => {
  const page = $("#content"), dialog = $("#editor");
  const initial = () => {
    if (location.hash === "#bills") return { view: "bills", offset: 0 };
    if (location.hash.startsWith("#spending?")) {
      const dates = new URLSearchParams(location.hash.slice("#spending?".length));
      return { start: dates.get("start"), end: dates.get("end"), offset: 0 };
    }
    return { end: localToday(), offset: 0 };
  };
  let criteria = initial();
  let data;
  let revision = 0;
  const el = (tag, style, ...children) => {
    const node = element(tag, undefined, style);
    node.append(...children.flat().filter(v => v != null));
    return node;
  };
  const block = (style, ...items) => el("div", style, ...items);
  const label = (text, field) => el("label", "", text, field);
  const small = text => element("small", text);
  const strong = text => element("strong", text);
  const panel = (...content) => block("panel", ...content);
  const card = (name, ...content) => el("section", "card", element("h2", name), ...content);
  const row = (...content) => block("item", ...content);
  const caption = (a, b) => block("caption", strong(a), small(b));
  const metric = (a, b) => block("metric", small(a), strong(b));
  const detail = (heading, ...items) => el("details", "", el("summary", "", heading), ...items);
  const button = (name, fn, style = "secondary") => {
    const b = element("button", name, style);
    b.type = "button";
    b.onclick = async () => {
      b.disabled = true;
      try { await fn(); }
      catch (err) { notify(err.message); }
      finally { b.disabled = false; }
    };
    return b;
  };
  const eventSummary = r => [
    r.time || r.date,
    r.source_order ? "Source row " + r.source_order : "",
    r.sent_invoice ? "Invoice send recorded · " + r.sent_invoice : ""
  ].filter(Boolean).join(" · ");
  const view = key => button(key, () => open(key), "plain");
  const pretty = obj => element("pre", JSON.stringify(obj, null, 2), "source-values");
  const count = counts => Object.entries(counts).map(([k, v]) => v + " " + k).join(" · ");

  function reportLabels(line) {
    const field = key => !Object.hasOwn(line, key) ? "Not supplied"
      : line[key] === "" ? "Blank" : "“" + line[key] + "”";
    return [small(line.type), small("Reference · " + field("reference")), small("Payee · " + field("payee"))];
  }

  function changeReport(lines) {
    return detail("Change report · " + lines.length, lines.map((line, index) =>
      block("source-line", strong((index + 1) + ". " + line.change + " · " + line.date),
        reportLabels(line),
        row(small("Original amount"), strong(money(line.original))),
        row(small("Current amount"), strong(money(line.current))),
        row(small("Amount change"), strong(money(line.amount_change))))));
  }

  function reconciliationDetail(report, section) {
    const groups = { cleared_out: "Cleared decreases", cleared_in: "Cleared increases", outstanding: "Outstanding",
      later_cleared: "Later cleared", later_uncleared: "Later uncleared" };
    if (section === "card") {
      groups.cleared_out = "Cleared payments and credits";
      groups.cleared_in = "Cleared charges and cash advances";
    } else if (section === "bank") {
      groups.cleared_out = "Cleared payments";
      groups.cleared_in = "Cleared deposits";
    }
    const balance = (title, value) => row(small(title), strong(money(value)));
    const cleared = key => {
      const count = report.cleared_counts?.[key];
      return balance(count === undefined ? groups[key] : groups[key] + " (" + count + ")", report[key]);
    };
    return block("choices", strong("Register comparison"),
      balance("Opening", report.opening), cleared("cleared_out"), cleared("cleared_in"),
      Object.hasOwn(report, "outstanding") ? balance(groups.outstanding, report.outstanding)
        : row(small(groups.outstanding), strong("Not shown on report")),
      balance("Register at statement end", report.register),
      Object.hasOwn(report, "as_of")
        ? [balance(groups.later_cleared, report.later_cleared), balance(groups.later_uncleared, report.later_uncleared),
          balance("Register on " + report.as_of, report.later_register)]
        : row(small("Later activity"), strong("Not shown on report")),
      report.change_lines ? changeReport(report.change_lines) : null,
      detail("Original report lines · " + report.lines.length, report.lines.map((line, index) =>
        row(block("caption", strong((index + 1) + ". " + groups[line.group] + " · " + line.date),
          reportLabels(line)), strong(money(line.cents))))));
  }

  function observedTransaction(r) {
    return r.transaction ? row(small("Observed " + r.transaction.date + " · " + money(r.transaction.cents)),
      view(r.transaction.entry)) : null;
  }

  function receiptDetails(receipt) {
    const details = [];
    if (receipt.action_label) details.push(small("Displayed action · " + receipt.action_label));
    if (receipt.preview_ref) details.push(small("Preview reference · " + receipt.preview_ref));
    return details.concat(transactionDocuments(receipt));
  }

  function receiptComparison(title, visits, appearances, showPosition) {
    const group = detail(title);
    group.ontoggle = () => {
      if (!group.open || group.childElementCount > 1) return;
      for (const { visit: number, position } of appearances) {
        const visit = visits[number - 1];
        const receipt = visit.rows[position - visit.first];
        const label = "Visit " + number + (showPosition ? " · Position " + position : "");
        group.append(block("source-line",
          strong(label + " · " + receipt.date + " · " + money(receipt.cents)),
          small(receipt.description ? "Description · " + receipt.description : "Description not recorded"),
          ...receiptDetails(receipt),
          observedTransaction(receipt) || small("Purchase reference unchecked")));
      }
    };
    return group;
  }

  function changedPositions(visits, changes) {
    if (!changes.length) return null;
    return detail("Changed positions · " + changes.length,
      small("The same position showed different receipt dates, amounts, descriptions, actions, previews, purchases or purchase documents. Check the original links."),
      changes.map(({ position, visits: numbers }) => receiptComparison("Position " + position, visits,
        numbers.map(visit => ({ visit, position })), false)));
  }

  function repeatedPreviews(visits, repeats) {
    if (!repeats.length) return null;
    return detail("Previews at multiple positions · " + repeats.length,
      small("Check the original files and purchase links. A shared preview alone cannot identify a duplicate receipt."),
      repeats.map(({ preview_ref, appearances }) =>
        receiptComparison("Preview · " + preview_ref, visits, appearances, true)));
  }

  function reviewedReceipts(visits, changes, repeats) {
    const count = visits.reduce((total, visit) => total + visit.rows.length, 0);
    return panel(small("Page visits · " + visits.length + " · Row appearances · " + count),
      changedPositions(visits, changes),
      repeatedPreviews(visits, repeats),
      ...visits.map((visit, index) => {
        const group = detail("Visit " + (index + 1) + " · " + visit.first + "–" + visit.last +
          " of " + visit.total + " · " + visit.rows.length + " visible");
        group.ontoggle = () => {
          if (!group.open || group.childElementCount > 1) return;
          if (!visit.rows.length) group.append(small("No rows visible on this visit."));
          visit.rows.forEach((r, i) => group.append(block("source-line",
            strong((visit.first + i) + " · " + r.date + " · " + money(r.cents)),
            r.description ? small(r.description) : null,
            r.amount_text ? small("Displayed amount · " + r.amount_text) : null,
            small(r.link_label ? "Displayed link · " + r.link_label : "No link label shown"),
            ...receiptDetails(r),
            observedTransaction(r))));
        };
        return group;
      }));
  }

  function transactionDocuments(r) {
    const docs = r.transaction?.document_refs;
    if (!docs) return [];
    if (!docs.length) return [small("No documents observed on transaction")];
    return docs.map((ref, i) => small("Document " + (i + 1) + " · " + ref));
  }

  function statementList(record) {
    function category(name, rows) {
      if (!rows) return small(name + " · Not checked");
      if (!rows.length) return small(name + " · No statements listed");
      return detail(name + " · " + rows.length, rows.map((item, i) =>
        block("source-line", strong((i + 1) + " · " + (item.label || item.start + " through " + item.end)),
          item.label ? small("Period unknown") : null, small("Downloaded " + item.downloaded))));
    }
    return panel(caption(data.names[record.account] + " · " + record.account, "Captured " + record.date),
      category("Unreconciled", record.unreconciled), category("Reconciled", record.reconciled));
  }

  function attachmentList(list, expected) {
    const unnamed = list.filter(r => !r.name).length;
    const unlinked = list.filter(r => !r.link_label).length;
    const total = list.length === 1 ? "1 row" : list.length + " rows";
    const pages = [small(total + " · " + unnamed + " without names · " + unlinked + " without link labels")];
    if (expected != null) pages.push(small("Independent count · " + expected));
    for (let start = 0; start < list.length; start += 50) {
      const end = Math.min(start + 50, list.length);
      const group = detail(end === start + 1 ? "Row " + end : "Rows " + (start + 1) + "–" + end);
      group.ontoggle = () => {
        if (!group.open || group.childElementCount > 1) return;
        list.slice(start, end).forEach((r, i) => group.append(block("source-line",
          strong((start + i + 1) + " · " + (r.name || "Name unavailable")),
          small([r.uploaded, r.file_type, r.size].join(" · ")),
          small(r.link_label ? "Displayed link · " + r.link_label : "No link label shown"),
          r.thumbnail_shown == null ? null : small(r.thumbnail_shown ? "Thumbnail displayed" : "Thumbnail not displayed"),
          r.thumbnail_ref ? small("Thumbnail reference · " + r.thumbnail_ref) : null,
          r.preview_ref ? small("Preview reference · " + r.preview_ref) : null,
          ...transactionDocuments(r), observedTransaction(r))));
      };
      pages.push(group);
    }
    return panel(...pages);
  }

  function fields(record, checkedDetail = false, section) {
    const moneyFields = new Set(["cents", "opening", "closing", "rate"]);
    if (record.id?.startsWith?.("reconciliation:")) {
      moneyFields.add("changes");
      moneyFields.add("auto_adjustment");
    }
    const entries = [];
    for (const [k, v] of Object.entries(record)) {
      if (k === "id" || k === "sha256" || k === "format") continue;
      if (k === "detail" && checkedDetail) {
        entries.push(reconciliationDetail(v, section));
        continue;
      }
      const title = k[0].toUpperCase() + k.slice(1).replaceAll("_", " ");
      if (Array.isArray(v)) {
        entries.push(detail(title + " · " + v.length, v.map((part, i) => part && typeof part === "object"
          ? block("source-line", strong("Item " + (i + 1)), fields(part)) : row(String(part)))));
      } else if (v && typeof v === "object") {
        entries.push(detail(title, fields(v)));
      } else {
        const value = typeof v === "number" && moneyFields.has(k) ? money(v) : String(v ?? "Unknown");
        const name = typeof v === "string" && Object.hasOwn(data.names, v) ? data.names[v] : "";
        entries.push(row(small(k === "cents" ? "Amount" : title), strong(name ? name + " · " + value : value)));
      }
    }
    return entries;
  }

  function cashDetail(report) {
    return panel(
      row(caption(data.names[report.account] + " · " + report.account, report.start + " through " + report.date),
        strong("Income " + money(report.total)), button("Export source rows", () => exportCashDetail(report))),
      small("Full source report · " + report.row_count + " rows in original order. Income credits are positive. " +
        "These rows do not post to the books."),
      report.rows.map((line, i) => block("source-line",
        row(caption((i + 1) + ". " + line.date, [line.number, line.name].filter(Boolean).join(" · ")),
          caption(money(line.cents), "Balance " + money(line.balance))),
        line.description ? element("p", line.description) : null,
        line.split ? small("Split · " + data.names[line.split] + " · " + line.split) : null,
        row(small("Reported document"), view(line.document), small("Source entry"), view(line.entry)))));
  }

  async function open(key) {
    const item = await request("/api/history?ref=" + encodeURIComponent(key));
    const contents = item.versions.map((saved, index) => {
      const { version, recorded, record, checked_detail, account_section } = saved;
      const file = record.sha256 ? Object.assign(element("a", "Download " + record.filename), {
        href: "/api/history/file?version=" + version, download: ""
      }) : null;
      let values;
      if (key.startsWith("cash_detail:")) {
        values = [cashDetail(record)];
      } else if (key.startsWith("statement_list:")) {
        values = [statementList(record)];
      } else if (key.startsWith("attachment_list:")) {
        values = [small("Captured " + record.date), attachmentList(record.rows, record.row_count)];
      } else if (key.startsWith("reviewed_receipts:")) {
        values = [small("Captured " + record.date),
          reviewedReceipts(record.visits, saved.position_changes, saved.preview_repeats)];
      } else {
        values = fields(record, checked_detail, account_section);
      }
      const part = detail((index ? "Earlier" : "Current") + " · saved " + recorded + " UTC", file,
        ...values, detail("Original fields and checksums", pretty(record)));
      part.open = index === 0;
      return part;
    });
    const latest = item.versions[0];
    const time = key.startsWith("time:");
    const sheet = key.startsWith("timesheet:") ?
      panel(small("Timesheet observation · This row stays in History and cannot be billed.")) : null;
    const converted = time && latest.record.status === "converted";
    const hold = converted
      ? panel(small("Converted time · This charge stays in History and cannot be billed again."))
      : time && item.warnings.length
        ? panel(small("History only · Check the source before billing. This entry cannot be restored to Invoices.")) : null;
    const restore = time && latest.record.status === "unbilled" && !item.warnings.length
      ? item.restored ? small("Restored to Invoices · #" + item.restored) :
        panel(small("Make this work available for one local invoice. This does not issue an invoice."),
          button("Restore unbilled time", async () => {
            try {
              await request("/api/history/time", "POST", { ref: key, version: latest.version });
              await open(key);
            } catch (error) { dialog.querySelector(".source-dialog").prepend(element("p", error.message, "error")); }
          })) : null;
    const bill = key.startsWith("bill:") ? panel(small("Awaiting review · This source document has no effect on cash spending.")) : null;
    const receipt = key.startsWith("receipt:") && latest.record.status === "pending"
      ? item.receipt ? Object.assign(element("a", "Open Receipts · #" + item.receipt), { href: "/receipts" }) :
        panel(small("Copy these proposed details and the available document to Receipts. Spending stays unchanged."),
          button("Copy for receipt review", async () => {
            try {
              await request("/api/history/receipt", "POST", { version: latest.version });
              await open(key);
            } catch (error) { dialog.querySelector(".source-dialog").prepend(element("p", error.message, "error")); }
          })) : null;
    dialog.replaceChildren(block("source-dialog", block("between", element("h2", key),
      button("Close", () => dialog.close())), sheet, hold, restore, receipt, bill, ...item.warnings.map(t => element("p", t, "error")),
      item.related.length ? detail("Linked records · " + item.related.length, item.related.map(ref => {
        const event = item.linked_activity[ref];
        return event ? row(caption(event.action, eventSummary(event)), view(ref)) : view(ref);
      })) : "",
      ...contents));
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
  }

  function importer() {
    const importMiB = 16, compareMiB = 48;
    const file = Object.assign(element("input"), { type: "file", accept: ".json,application/json" });
    const results = block("source-results");
    const status = element("p", "", "error");
    status.setAttribute("role", "alert");
    let version = 0;
    file.onchange = () => { version++; results.replaceChildren(); status.textContent = ""; };
    async function run(action) {
      const current = ++version;
      results.replaceChildren();
      status.textContent = "";
      const chosen = file.files[0];
      const maxMiB = action === "compare" ? compareMiB : importMiB;
      if (!chosen || chosen.size > maxMiB * 1024 * 1024) {
        status.textContent = `Choose an OpenBooks history JSON file up to ${maxMiB} MiB.`;
        return;
      }
      const text = await chosen.text();
      async function send(endpoint, options = "") {
        const res = await fetch("/api/history/" + endpoint + options, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: text
        });
        const body = await res.json();
        if (!res.ok) throw Error(body.error || "Check the source package.");
        return body;
      }
      try {
        const dates = new URLSearchParams({ end: criteria.end || localToday() });
        if (criteria.start) dates.set("start", criteria.start);
        const plan = await send(action, "?" + dates);
        if (current !== version) return;
        const review = Object.entries(plan.warnings);
        const summary = plan.agrees ? "Supplied copy agrees · coverage still needs independent verification" :
          action === "compare" ? "Differences or unresolved evidence" : "Preview";
        results.append(row(caption(summary, count(plan.counts))));
        const value = v => v == null ? "Missing" : money(v);
        if (plan.differences.length) results.append(detail("Report differences · " + plan.differences.length +
          " · " + (criteria.start || "First available") + " through " + dates.get("end"),
          plan.differences.map(d => row(caption(d.field, "Stored " + value(d.stored) + " · Source " + value(d.expected))))));
        if (review.length) results.append(detail("Needs review · " + review.length,
          review.map(([key, notes]) => row(caption(key, notes.join(" · "))))));
        const changed = plan.items.filter(r => !["new", "unchanged"].includes(r.state));
        for (const group of [changed, plan.items.filter(r => r.state === "new"), plan.items.filter(r => r.state === "unchanged")]) {
          if (group.length) results.append(detail(group === changed ? "Review differences" : group[0].state + " records",
            group.map(r => block("panel", caption(r.id, [r.state, r.problem, ...(r.fields || [])].filter(Boolean).join(" · ")),
              r.differences ? pretty(r.differences) : null))));
        }
        if (plan.ready && (plan.counts.new || plan.counts.changed)) {
          const accept = Object.assign(element("input"), { type: "checkbox" });
          if (plan.counts.changed) results.append(panel(label(" I reviewed the changes and want to keep both versions ", accept)));
          results.append(panel(button("Save to history", async () => {
            if (version !== current) return;
            if (plan.counts.changed && !accept.checked) { status.textContent = "Review and accept the changes first."; return; }
            try {
              await send("save", "?token=" + plan.token + (accept.checked ? "&accept=1" : ""));
              await load();
              notify("History saved locally");
            } catch (err) { status.textContent = err.message; }
          }, "primary")));
        }
      } catch (err) { if (current === version) status.textContent = err.message; }
    }
    const box = detail("Import or compare a local copy",
      panel(small("Use the OpenBooks history format. Compare expects an independent, complete inventory for this source."),
        small(`Preview and Save accept up to 10,000 records and ${importMiB} MiB. Compare accepts up to 30,000 records and ${compareMiB} MiB.`)),
      row(label("History package", file), button("Preview", () => run("preview"), "primary"),
        button("Compare", () => run("compare"))), status, results);
    box.className = "card";
    box.open = !data.source;
    return box;
  }

  function filters() {
    const fields = {};
    const input = (name, type) => fields[name] = Object.assign(element("input"), { type, value: criteria[name] || "" });
    const select = (name, options) => {
      const control = fields[name] = el("select", "", new Option("All", ""), options.map(([k, v]) => new Option(v, k)));
      control.value = criteria[name] || "";
      return control;
    };
    const accounts = Object.entries(data.names).filter(([k]) => k.startsWith("account:")).map(([k,v]) => [k, v + " · " + k]);
    const apply = button("Search records", () => {
      criteria = { offset: 0 };
      for (const [key, field] of Object.entries(fields)) if (field.value) criteria[key] = field.value;
      return load();
    }, "primary");
    const controls = block("filters", label("Record type", select("type", data.types.map(t => [t, t.replaceAll("_", " ")]))),
      label("Account", select("account", accounts)), label("Reference, name or text", input("q", "search")),
      label("From", input("start", "date")), label("Through", input("end", "date")), label("Status", input("status", "text")));
    controls.onkeydown = e => { if (e.key === "Enter") apply.click(); };
    return card("Find records", controls, row(small(count(data.counts) || "No records in this selection"),
      button("Clear", () => { criteria = { end: localToday(), offset: 0 }; return load(); }), apply));
  }

  function exportReport(report) {
    const provisional = Object.keys(report.review).length > 0;
    const rows = [[provisional ? "Provisional cash report" : "Cash basis", criteria.start || "First available", criteria.end || localToday()],
      ["Account", "Name", "Section", "Opening cents", "Debit cents", "Credit cents", "Year carry cents", "Ending cents"],
      ...report.accounts.map(a => [a.id, a.name, a.section, a.opening, a.debit, a.credit, a.carry, a.ending]),
      ["Review reference", "Reason"], ...Object.entries(report.review),
      ["Year start", "Retained earnings", "Signed carry cents", "Original closing entry"],
      ...report.boundaries.map(b => [b.date, b.account, b.cents, b.entry || "Calculated"]),
      ["Invoice", "Adjustment", "Date", "From", "To", "Amount cents", "Reversing payment", "Reversed on"],
      ...report.adjustments.map(a => [a.invoice, a.id, a.date, a.unapplied, a.income, a.cents, a.reversed_by || "", a.reversed_on || ""]),
      ["Payment", "Invoice", "Received", "Applied", "Unapplied account", "Amount cents"],
      ...report.allocations.map(a => [a.payment, a.invoice, a.received, a.applied || "", a.unapplied || "", a.cents]),
      ["Account", "Cash report date", "Movement", "Signed cents", "Balance cents", "Source entry"]];
    for (const account of report.accounts) {
      for (const line of account.activity) {
        rows.push([account.id, line.date, movementLabel(line), line.cents, line.balance, line.entry || "Calculated"]);
      }
    }
    rows.push(
      ["Section", "Total cents"], ...Object.entries(report.totals),
      ["Customer", "Net receivable cents"], ...Object.entries(report.balances),
      ["Invoice or payment", "Customer", "Due or received", "Aging", "Cents",
        "Transaction date", "Reference", "Original cents", "Customer name"],
      ...report.aging.map(r => [r.id, r.customer, r.due || "", r.group, r.cents,
        r.date, r.reference || "", r.original_cents, r.customer_name]));
    downloadCSV(rows, "OpenBooks-history.csv");
  }

  function exportCashDetail(report) {
    downloadCSV([["Source report", "Account", "From", "Through", "Row", "Date", "Document", "Number",
      "Name", "Description", "Split account", "Income cents", "Running balance cents", "Source entry"],
      ...report.rows.map((r, i) => [report.id, report.account, report.start, report.date, i + 1, r.date,
        r.document, r.number || "", r.name || "", r.description || "", r.split || "", r.cents, r.balance, r.entry])],
      "OpenBooks-cash-detail.csv");
  }

  function downloadCSV(rows, filename) {
    const csv = rows.map(r => r.map(v => {
      const prefix = typeof v === "string" && /^\s*[=+@-]/.test(v) ? "'" : "";
      return '"' + prefix + String(v).replaceAll('"', '""') + '"';
    }).join(",")).join("\r\n");
    const link = element("a");
    link.download = filename;
    link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function duration(minutes) {
    return Math.floor(minutes / 60) + ":" + String(minutes % 60).padStart(2, "0");
  }

  function timesheetNote(item) {
    const missing = item.gap ? "Missing " + (item.gap.includes("–") ? "rows " : "row ") + item.gap : "";
    return [missing, item.minutes == null ? "Missing duration" : ""].filter(Boolean).join(" · ");
  }

  function exportTimesheet(sheet) {
    const rows = [["Report", "Source row", "Reference", "Date", "Customer", "Description",
      "Minutes", "Running minutes", "Check"]];
    for (const item of sheet.items) {
      rows.push([sheet.report, item.row, item.id, item.date, item.customer, item.description,
        item.minutes ?? "", item.running ?? "", timesheetNote(item)]);
    }
    rows.push([sheet.report, "", "", "", "", "Report total", sheet.total_minutes ?? "", "",
      sheet.total_minutes == null ? "Incomplete" : ""]);
    downloadCSV(rows, "OpenBooks-timesheet.csv");
  }

  function timesheetPages(sheet) {
    const pages = block("sheet-pages");
    const size = 100;
    const show = offset => {
      const items = sheet.items.slice(offset, offset + size);
      const range = "Entries " + (offset + 1) + "–" + (offset + items.length) + " of " + sheet.items.length;
      const body = items.map(item => {
        const ref = button(item.row, () => open(item.id), "plain");
        ref.setAttribute("aria-label", "Open source row " + item.row);
        const note = timesheetNote(item);
        return el("tr", "", el("td", "", ref),
          el("td", "", strong(item.date), small([item.customer, item.description].filter(Boolean).join(" · ")),
            note ? element("small", note, "error") : null),
          element("td", item.minutes == null ? "Unknown" : duration(item.minutes)),
          element("td", item.running == null ? "—" : duration(item.running)));
      });
      const table = el("table", "", el("thead", "", el("tr", "",
        ["Row", "Activity", "Duration", "Running total"].map(x => element("th", x)))), el("tbody", "", body));
      table.setAttribute("aria-label", sheet.report + " in original row order");
      const status = small(range);
      status.setAttribute("role", "status");
      pages.replaceChildren(row(status, offset ? button("Previous", () => show(offset - size)) : null,
        offset + size < sheet.items.length ? button("Next", () => show(offset + size)) : null), table);
    };
    show(0);
    return pages;
  }

  function timesheets() {
    const picker = el("select", "", new Option("Choose a report", ""),
      data.timesheets.map(name => new Option(name, name)));
    const result = block("sheet-result");
    let version = 0;
    picker.onchange = async () => {
      const current = ++version;
      const name = picker.value;
      result.replaceChildren();
      if (!name) return;
      result.append(panel(small("Loading report…")));
      try {
        const sheet = await request("/api/history?timesheet=" + encodeURIComponent(name));
        if (version !== current) return;
        const incomplete = sheet.total_minutes == null;
        const total = caption(incomplete ? "Incomplete report" : "Report total · " + duration(sheet.total_minutes),
          incomplete ? "Running totals stop at the first missing row or duration." : "Hours and minutes · All imported rows");
        result.replaceChildren(row(total, button("Export timesheet", () => exportTimesheet(sheet))),
          timesheetPages(sheet));
      } catch (err) {
        if (version === current) result.replaceChildren(panel(element("p", err.message, "error")));
      }
    };
    const box = detail("Timesheet report", panel(label("Source report", picker),
      small("Includes all dates in one imported report. Record filters do not apply. Select a row number to inspect the original.")), result);
    box.className = "card timesheet";
    return box;
  }

  function spendingComparison(c) {
    const lines = (parts, label) => parts.map(p => row(
      caption(data.names[p.account], label + " · " + (p.cents > 0 ? "Debit" : "Credit")),
      view(p.account), strong(money(Math.abs(p.cents)))));
    const comparison = detail("Compare spending · " + money(c.difference) + " difference",
      block("metrics", metric("History expenses", money(c.historical)),
        metric("Working spending", money(c.working)), metric("History minus working", money(c.difference))),
      row(caption("Funded through equity", "Expense debits less reversals"), strong(money(c.funded))),
      c.entries.length ? c.entries.map(e => detail(
        caption(e.description, e.date + " · " + e.id + " · " + money(e.cents)), row(view(e.id)),
        lines(e.costs, "Expense"), lines(e.equity, "Equity"))) :
        panel(small("No entries funded entirely through equity in these dates.")),
      row(caption("Remaining difference", "After subtracting the equity entries"), strong(money(c.remaining))),
      panel(small("This compares amounts across the same dates. Check coverage and overlapping purchases separately. " +
        "Mixed funding stays in the remaining difference. Viewing this report never posts a payment.")));
    comparison.className = "spending-comparison";
    return comparison;
  }

  function movementLabel(line) {
    if (line.cents === 0) return "No change";
    const side = line.cents > 0 ? "Debit" : "Credit";
    return line.carry ? "Year carry · " + side : side;
  }

  function accountActivity(a) {
    const group = detail(caption(a.name + " · " + a.id + " · " + a.section,
      "Opening " + money(a.opening) + " · Debits " + money(a.debit) + " · Credits " + money(a.credit) +
      (a.carry ? " · Year carry " + money(a.carry) : "") + " · Ending " + money(a.ending)));
    group.ontoggle = () => {
      if (!group.open || group.childElementCount > 1) return;
      group.append(row(view(a.id), small("Cash report dates can differ from the original entry date.")));
      for (const source of a.cash_details || []) {
        group.append(row(caption("Full source report · " + source.row_count + " rows",
          source.start + " through " + source.date), data.warnings[source.id] ? small("Review") : null,
          view(source.id)));
      }
      for (const line of a.activity) {
        group.append(row(caption(line.date, movementLabel(line) + " " + money(Math.abs(line.cents))),
          line.entry ? view(line.entry) : small("Calculated"), strong("Balance " + money(line.balance))));
      }
    };
    return group;
  }

  function invoiceLists(report) {
    const { items, open_groups: groups, review } = report;
    const end = criteria.end || localToday();
    const note = () => panel(small("Balances include all saved payments, even after " + end +
      ". For balances on that date, use Customer aging."));
    const due = item => item.due ? "Due " + item.due : "Due date unknown";
    const terms = item => item.terms == null ? "Terms unknown" : item.terms || "No terms";
    const savedStatus = item => Object.entries(item.source_status)
      .map(([field, value]) => field + " · " + (value || "Blank")).join("  •  ");
    const amount = item => strong("Open " + money(item.balance));
    const issues = entries => entries.length ? panel(strong("Review · excluded from totals"),
      entries.map(item => row(view(item.id), small(item.date + " · " + item.reason)))) : null;
    const inRange = review.filter(item => !criteria.start || item.date >= criteria.start);
    const list = detail("Invoice list by date · " + (criteria.start || "First available") + " through " + end,
      note(), issues(inRange),
      row(strong("Invoices " + money(report.amount)), amount(report)),
      items.map(item => {
        const status = savedStatus(item);
        return row(caption(item.number + " · " + data.names[item.customer], item.date + " · " + due(item)),
          block("caption", small(terms(item)), small(item.memo == null ? "Memo unknown" : item.memo || "No memo"),
            status ? small("Source · " + status) : null),
          view(item.id), strong(money(item.cents)), amount(item));
      }));
    const original = cents => small("Original " + money(cents));
    const opened = detail("Open invoices · issued through " + end,
      note(), issues(review),
      row(caption("Open invoices only", "Running balances restart per customer. Check credits in Customer aging."),
        original(report.open_original), strong("Total open " + money(report.open_balance))),
      groups.map(group => panel(row(strong(data.names[group.customer]), view(group.customer),
        original(group.original), amount(group)),
        group.items.map(item => row(caption(item.number, item.date + " · " + due(item)),
          small(terms(item)), view(item.id),
          original(item.cents), amount(item), strong("Running " + money(item.running)))))));
    opened.className = "open-invoices";
    return [list, opened];
  }

  function receivedPayments(groups) {
    const section = detail("Invoices and received payments");
    section.className = "received";
    const heading = group => {
      const subgroups = group.children?.length || 0;
      const count = group.items.length + subgroups;
      return row(caption(group.name, count + (count === 1 ? " row" : " rows") +
        (subgroups ? " including subgroup headings" : "")), view(group.customer));
    };
    const lines = group => group.items.map(item => row(
      caption(item.date + " · " + item.kind, item.number == null ? "Number unknown" : item.number || "No number"),
      small(item.memo == null ? "Memo unknown" : item.memo || "No memo"), view(item.id), strong(money(item.cents))));
    section.ontoggle = () => {
      if (!section.open || section.childElementCount > 1) return;
      section.append(panel(small("Payments received in these dates and their linked invoices, even outside the period. " +
        "Each document shows its full amount once. See Payment allocations for the portions applied.")));
      if (!groups.length) section.append(small("No saved payments received in these dates."));
      for (const group of groups) {
        section.append(panel(heading(group), lines(group),
          group.children.map(child => panel(heading(child), lines(child)))));
      }
    };
    return section;
  }

  function depositDetail({ groups, review }) {
    if (!groups.length && !review.length) return null;
    const count = groups.reduce((n, group) => n + group.items.length, 0);
    const section = detail("Deposit detail · " + count + " paired · " + review.length + " to review");
    section.ontoggle = () => {
      if (!section.open || section.childElementCount > 1) return;
      section.append(panel(small("Count the bank line once. Deposit offsets repeat the amount. Payment offsets show a credit. " +
        "Check settlement and fees separately.")));
      if (review.length) section.append(panel(strong("Review original entries"),
        small("Missing, inconsistent or unsupported lines. These entries are outside the pairs below."),
        review.map(key => row(view(key)))));
      for (const group of groups) {
        section.append(row(caption(group.name, group.items.length + " paired"), view(group.account)));
        for (const item of group.items) {
          section.append(panel(row(strong(item.date + " · " + item.kind), view(item.id)),
            item.lines.map((line, i) => row(
              caption((i ? "Offset" : "Bank") + " · " + line.account, line.cleared || "No clearing label"),
              caption(line.name || "No name", "Number " + (line.number || "—")),
              small(line.description || "No description"), strong(money(line.display_cents))))));
        }
      }
    };
    return section;
  }

  function report(r) {
    const titles = { income: "Income", expense: "Expenses", operating: "Operating profit", other_income: "Other income",
      other_expense: "Other expenses", profit: "Net profit", assets: "Assets", liabilities: "Liabilities",
      equity: "Equity with results", debits: "Ending debits", credits: "Ending credits" };
    const review = Object.entries(r.review);
    const comparison = spendingComparison(data.spending_comparison);
    const title = review.length ? "Provisional cash reports · " + review.length + " to review" : "Cash reports";
    const details = detail(title + " · " + (criteria.start || "First available") + " through " + (criteria.end || localToday()),
      row(small("All source accounts in the selected dates. Other search filters apply only to the list. Check coverage before relying on totals."),
        button("Export reports", () => exportReport(r))),
      review.length ? panel(element("p", "Some entries lack verified links. Cash totals may be incomplete.", "error"),
        detail("Review exclusions", review.map(([key, reason]) => row(view(key), small(reason))))) : null,
      comparison,
      block("metrics", Object.entries(titles).map(([k, title]) => metric(title, money(r.totals[k] || 0)))),
      r.adjustments.length ? detail("Invoice income adjustments · " + r.adjustments.length, r.adjustments.map(a =>
        row(view(a.invoice), caption(a.id, a.date), view(a.unapplied), small("to"), view(a.income), strong(money(a.cents)),
          a.reversed_by ? small("Reversed " + a.reversed_on) : null, a.reversed_by ? view(a.reversed_by) : null))) : null,
      r.allocations.length ? detail("Payment allocations · " + r.allocations.length, r.allocations.map(a =>
        row(view(a.payment), a.invoice ? view(a.invoice) : small("Unallocated"),
          caption("Received " + a.received, a.applied ? "Applied " + a.applied : "Application unavailable"),
          a.unapplied ? view(a.unapplied) : null, strong(money(a.cents))))) : null,
      r.boundaries.length ? detail("Retained earnings · year openings", r.boundaries.map(b =>
        row(caption(b.date, "Signed carry"), view(b.account), b.entry ? view(b.entry) : small("Calculated"),
          strong(money(b.cents))))) : null,
      ...invoiceLists(data.invoice_lists),
      receivedPayments(data.received_payments),
      depositDetail(data.deposit_detail),
      detail("Account activity · debit positive", r.accounts.map(accountActivity)),
      detail("Customer aging · " + r.aging.length,
        Object.entries(r.balances).map(([key, cents]) => row(
          caption(data.names[key] + " · " + key, "Net receivable"), strong(money(cents)))),
        r.aging.map(a => row(caption(a.customer_name + " · " + a.customer,
          (a.cents < 0 ? "Credit received " + a.due : a.due ? "Due " + a.due : "Due date unknown") +
          " · " + a.group),
          caption((a.reference ? a.reference + " · " : "") + a.date, "Original " + money(a.original_cents)),
          view(a.id), strong("Open " + money(a.cents))))));
    details.className = "card";
    if (location.hash.startsWith("#spending?")) details.open = comparison.open = true;
    return details;
  }

  function reconciliation(r) {
    const amount = value => value == null ? "unknown" : money(value);
    const files = r.attachments_listed == null ? "Attachments unknown" :
      r.attachments_listed ? "Attachments listed" : "No attachments listed";
    return row(caption(r.label + " · Ending " + r.date,
      ["Reconciled on " + r.reconciled_on, "Changes " + amount(r.changes),
        "Auto adjustment " + amount(r.auto_adjustment), files].join(" · ")),
      small(r.has_detail ? "Report detail" : "Summary only"), strong(money(r.closing)), view(r.id));
  }

  async function load() {
    const active = ++revision;
    page.setAttribute("aria-busy", "true");
    try {
      const fresh = await request("/api/history?" + new URLSearchParams(criteria));
      if (active !== revision) return;
      data = fresh;
      $("#demo").hidden = !data.demo;
      $("#intro").textContent = (data.source || "Source history") + " · Records here never post to the current books. Verify coverage separately.";
      const bills = criteria.view === "bills";
      $("#actions").replaceChildren(Object.assign(element("a", bills ? "All history" : "Pending bills · " + data.bill_count),
        { href: bills ? "#all" : "#bills" }));
      $("main h1").textContent = bills ? "Pending bills" : "History";
      if (bills) $("#intro").textContent = "Vendor bills awaiting review · All dates. These records do not create expenses or payments.";
      const items = data.items.map(r => r.id.startsWith("reconciliation:") ? reconciliation(r)
        : row(caption(r.label, (bills
        ? [r.party || "Unknown vendor", r.date ? "Billed " + r.date : "Date unknown", r.due ? "Due " + r.due : "Due date unknown",
          r.category, r.source] : [eventSummary(r), r.party, r.status]).filter(Boolean).join(" · ")),
        data.warnings[r.id] ? small("Review") : "", r.cents != null ? strong(money(r.cents)) : "", view(r.id)));
      const move = delta => { criteria.offset += delta; return load(); };
      page.replaceChildren(importer());
      if (data.source) {
        if (!bills) {
          page.append(filters(), report(data.report));
          if (data.timesheets.length) page.append(timesheets());
        }
        page.append(card((bills ? "For review · " : "Source records · ") + data.total,
          items.length ? items : panel(bills ? "No pending bills in this history. Import a package containing bill records."
            : "No records matched. Check dates and source coverage."),
          row(criteria.offset ? button("Previous", () => move(-100)) : "",
            criteria.offset + 100 < data.total ? button("Next", () => move(100)) : "")));
      }
    } catch (err) {
      if (active !== revision) return;
      page.replaceChildren(panel(err.message), button("Reset search", () => { criteria = initial(); return load(); }));
    } finally { if (active === revision) page.removeAttribute("aria-busy"); }
  }
  window.addEventListener("hashchange", () => {
    if (dialog.open) dialog.close();
    criteria = initial();
    load();
  });
  load();
})();
