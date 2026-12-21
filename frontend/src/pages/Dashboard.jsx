import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { ErrorNote, ms, usePolling, issueName } from "../ui.jsx";

const pct = (v) => (v == null ? "—" : (v * 100).toFixed(1) + "%");

export default function Dashboard({ go }) {
  const [s, setS] = useState(null);
  const [rec, setRec] = useState([]);
  const [error, setError] = useState("");
  const load = async () => { try { setS(await api.stats()); setRec((await api.reconciliations()).results); setError(""); } catch (e) { setError(e.message); } };
  useEffect(() => { load(); }, []);
  usePolling(load, 5000, true, []);
  if (!s) return <section><ErrorNote error={error} />{!error && <p className="muted">Loading…</p>}</section>;
  const st = s.documents.by_status, total = s.documents.total || 1;
  return (
    <section>
      <header className="page-head"><h1>Overview</h1><p>Live numbers from the processing pipeline.</p></header>
      <ErrorNote error={error} />
      <dl className="kpis">
        <div><dt>Documents</dt><dd>{s.documents.total}</dd></div>
        <div><dt>Success rate</dt><dd>{pct(s.success_rate)}</dd></div>
        <div><dt>Failure rate</dt><dd>{pct(s.failure_rate)}</dd></div>
        <div><dt>Invoices needing review</dt><dd>{s.invoices.needs_review}<small> of {s.invoices.total}</small></dd></div>
        <div><dt>Median / p95 time</dt><dd>{s.processing_ms ? `${ms(s.processing_ms.p50)} / ${ms(s.processing_ms.p95)}` : "—"}</dd></div>
        <div><dt>Manual corrections</dt><dd>{s.manual_corrections}</dd></div>
      </dl>
      <div className="two">
        <div><h2>By status</h2>{Object.entries(st).map(([k, v]) => <div className="hbar" key={k}><span>{k.replace("_", " ")}</span><div><i className={`f-${k}`} style={{ width: `${(100 * v) / total}%` }} /></div><b>{v}</b></div>)}</div>
        <div><h2>Most common issues</h2>{s.top_issues.length === 0 ? <p className="muted">No issues recorded.</p> : <ul className="plain">{s.top_issues.map((i) => <li key={i.code}><span>{issueName(i.code)}</span><b>{i.count}</b></li>)}</ul>}
          <p className="muted">Queue: {s.queue.workers} workers · {s.queue.queued} waiting · {s.queue.running} running</p></div>
      </div>
      <h2>Cross-document checks</h2>
      {rec.length === 0 ? <p className="muted">When the same invoice number appears in two files (PDF ↔ PDF or PDF ↔ Excel) the comparison shows up here.</p> : (
        <div className="table-wrap"><table><thead><tr><th>Invoice</th><th>Compared</th><th>Result</th><th>Differences</th></tr></thead>
          <tbody>{rec.map((r) => <tr key={r.id}><td>{r.invoice_number}</td>
            <td><a href={`#/doc/${r.a.document_id}`}>{r.a.filename}</a> ↔ <a href={`#/doc/${r.b.document_id}`}>{r.b.filename}</a></td>
            <td><span className={`pill ${r.status === "match" ? "ok" : "err"}`}>{r.status}</span></td>
            <td>{r.differences.map((d) => `${d.field}: ${d.a} vs ${d.b}`).join("; ") || "—"}</td></tr>)}</tbody></table></div>)}
    </section>
  );
}
