import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, Empty, ErrorNote, Progress, bytes, money, ms, usePolling } from "../ui.jsx";

const EMPTY = { status: "", needs_review: "", file_type: "", supplier: "", invoice_number: "", date_from: "", date_to: "", min_total: "", max_total: "" };

export default function Documents({ go }) {
  const [f, setF] = useState(EMPTY);
  const [page, setPage] = useState(1);
  const [data, setData] = useState({ items: [], total: 0, page_size: 20 });
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await api.list({ ...f, page, page_size: 20 })); setError(""); } catch (e) { setError(e.message); }
  }, [f, page]);
  useEffect(() => { load(); }, [load]);
  const busy = data.items.some((d) => ["queued", "processing"].includes(d.status));
  usePolling(load, 2500, busy, [load]);
  const set = (k) => (e) => { setPage(1); setF({ ...f, [k]: e.target.type === "checkbox" ? (e.target.checked ? "true" : "") : e.target.value }); };
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));

  return (
    <section>
      <header className="page-head row">
        <div><h1>Documents</h1><p>{data.total} document{data.total === 1 ? "" : "s"}</p></div>
        <button onClick={async () => { try { const r = await api.reprocessFailed(); setError(r.requeued ? "" : "No failed documents to retry."); load(); } catch (e) { setError(e.message); } }}>Retry all failed</button>
      </header>
      <div className="row-gap quick" role="group" aria-label="Quick filter">
        {[["", "All"], ["needs_review", "Needs review"], ["completed", "Done"], ["failed", "Failed"]].map(([v, l]) => <button key={l} className={f.status === v ? "primary" : ""} aria-pressed={f.status === v} onClick={() => { setPage(1); setF({ ...f, status: v }); }}>{l}</button>)}
      </div>
      <div className="filters">
        <label>Status<select value={f.status} onChange={set("status")}><option value="">Any</option><option value="completed">Done</option><option value="needs_review">Needs review</option><option value="failed">Failed</option><option value="processing">Processing</option><option value="queued">Queued</option></select></label>
        <label>Type<select value={f.file_type} onChange={set("file_type")}><option value="">Any</option><option value="pdf">PDF</option><option value="image">Image</option><option value="spreadsheet">Spreadsheet</option></select></label>
        <label>Supplier<input value={f.supplier} onChange={set("supplier")} placeholder="Name contains…" /></label>
        <label>Invoice no.<input value={f.invoice_number} onChange={set("invoice_number")} /></label>
        <label>From<input type="date" value={f.date_from} onChange={set("date_from")} /></label>
        <label>To<input type="date" value={f.date_to} onChange={set("date_to")} /></label>
        <label>Min total<input type="number" value={f.min_total} onChange={set("min_total")} /></label>
        <label>Max total<input type="number" value={f.max_total} onChange={set("max_total")} /></label>
        <label className="check"><input type="checkbox" checked={f.needs_review === "true"} onChange={set("needs_review")} /> Only needing review</label>
        <button className="link" onClick={() => { setF(EMPTY); setPage(1); }}>Clear</button>
      </div>
      <ErrorNote error={error} />
      {data.items.length === 0 ? <Empty title="No documents match" hint="Upload files or loosen the filters." /> : (
        <div className="table-wrap"><table>
          <thead><tr><th>File</th><th>Invoice</th><th>Supplier</th><th className="num">Total</th><th>Status</th><th>Issues</th><th className="num">Time</th></tr></thead>
          <tbody>{data.items.map((d) => (
            <tr key={d.id} onClick={() => go("doc/" + d.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && go("doc/" + d.id)}>
              <td><div className="strong">{d.filename}</div><div className="muted">{d.file_type} · {bytes(d.size_bytes)}{d.page_count ? ` · ${d.page_count} p` : ""}</div></td>
              <td>{d.primary?.invoice_number || "—"}{d.invoice_count > 1 && <span className="muted"> +{d.invoice_count - 1} more</span>}</td>
              <td>{d.primary?.supplier_name || "—"}</td>
              <td className="num">{money(d.primary?.total, d.primary?.currency)}</td>
              <td><Badge status={d.status} />{["queued", "processing"].includes(d.status) && <Progress value={d.progress} status={d.status} />}</td>
              <td>{d.issues.errors > 0 && <span className="pill err">{d.issues.errors} error{d.issues.errors > 1 ? "s" : ""}</span>} {d.issues.warnings > 0 && <span className="pill warn">{d.issues.warnings} warning{d.issues.warnings > 1 ? "s" : ""}</span>}</td>
              <td className="num muted">{ms(d.processing_ms)}</td>
            </tr>))}</tbody>
        </table></div>
      )}
      <div className="pager"><button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {pages}</span><button disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></div>
    </section>
  );
}
