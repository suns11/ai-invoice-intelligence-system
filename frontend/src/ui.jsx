import React from "react";

const LABEL = { queued: "Queued", processing: "Processing", completed: "Done", needs_review: "Needs review", failed: "Failed" };
export const Badge = ({ status }) => <span className={`badge b-${status}`}>{LABEL[status] || status}</span>;

export const money = (v, cur) => (v === null || v === undefined ? "—" : new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v) + (cur ? " " + cur : ""));
export const bytes = (n) => (n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");
export const ms = (n) => (n == null ? "—" : n < 1000 ? n + " ms" : (n / 1000).toFixed(1) + " s");

export function Progress({ value, status }) {
  return <div className="bar" role="progressbar" aria-valuenow={value} aria-valuemin="0" aria-valuemax="100"><div className={`fill f-${status}`} style={{ width: `${value}%` }} /></div>;
}

export const Empty = ({ title, hint }) => <div className="empty"><strong>{title}</strong><span>{hint}</span></div>;
export const ErrorNote = ({ error }) => (error ? <div className="note err" role="alert">{error}</div> : null);

export function usePolling(fn, delay, active = true, deps = []) {
  React.useEffect(() => {
    if (!active) return;
    let stop = false;
    const tick = async () => { try { await fn(); } catch {} if (!stop) timer = setTimeout(tick, delay); };
    let timer = setTimeout(tick, delay);
    return () => { stop = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, delay, ...deps]);
}

const ISSUE = { MISSING_FIELD: "Missing information", DUPLICATE_INVOICE: "Possible duplicate", CROSS_MISMATCH: "Files do not match", NO_INVOICE_DETECTED: "No invoice found", INVALID_DATE: "Invalid date" };
export const issueName = (code) => ISSUE[code] || (code.charAt(0) + code.slice(1).toLowerCase()).replace(/_/g, " ");

const COLS = ["invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "shipping", "discount", "other_charges", "total"];
// Text starting with = + - @ is prefixed so spreadsheet apps do not run it as a formula.
const cellText = (v) => { let s = v == null ? "" : String(v); if (typeof v === "string" && /^[=+\-@\t\r]/.test(s)) s = "'" + s; return `"${s.replace(/"/g, '""')}"`; };
export function downloadCsv(filename, invoices) {
  const rows = [[...COLS, "item_description", "item_quantity", "item_unit_price", "item_amount"]];
  invoices.forEach((inv) => (inv.line_items?.length ? inv.line_items : [{}]).forEach((l) => rows.push([...COLS.map((c) => inv[c]), l.description, l.quantity, l.unit_price, l.amount])));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + rows.map((r) => r.map(cellText).join(",")).join("\r\n")], { type: "text/csv" }));
  a.download = filename.replace(/\.[^.]+$/, "") + "-extracted.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
