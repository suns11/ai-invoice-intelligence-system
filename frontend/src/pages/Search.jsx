import React, { useState } from "react";
import { api } from "../api.js";
import { Badge, Empty, ErrorNote, money } from "../ui.jsx";

export default function Search({ go }) {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [supplier, setSupplier] = useState("");
  const [needs, setNeeds] = useState(false);
  const [res, setRes] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(e) {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy(true); setError("");
    try { setRes(await api.search({ q, mode, supplier, needs_review: needs ? "true" : "" })); } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  return (
    <section>
      <header className="page-head"><h1>Search</h1><p>Find processed documents by invoice number, supplier, or by what they were about.</p></header>
      <form className="searchbar" onSubmit={run}>
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. INV-2026-00042, Northwind, office chairs delivery" aria-label="Search query" />
        <button className="primary" disabled={busy}>{busy ? "Searching…" : "Search"}</button>
      </form>
      <div className="filters compact">
        <div className="seg" role="radiogroup" aria-label="Search mode">{[["hybrid", "Hybrid"], ["keyword", "Keyword"], ["semantic", "Semantic"]].map(([k, l]) => <button type="button" key={k} role="radio" aria-checked={mode === k} className={mode === k ? "on" : ""} onClick={() => setMode(k)}>{l}</button>)}</div>
        <label>Supplier<input value={supplier} onChange={(e) => setSupplier(e.target.value)} placeholder="Filter by supplier" /></label>
        <label className="check"><input type="checkbox" checked={needs} onChange={(e) => setNeeds(e.target.checked)} /> Only needing review</label>
      </div>
      <ErrorNote error={error} />
      {res && (res.results.length === 0 ? <Empty title={`Nothing found for “${res.query}”`} hint="Try fewer words, or switch to semantic search for fuzzy matches." /> : (
        <ul className="results">{res.results.map((r) => (
          <li key={r.document_id} onClick={() => go("doc/" + r.document_id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && go("doc/" + r.document_id)}>
            <div className="r-head"><strong>{r.document.filename}</strong><Badge status={r.document.status} /><span className="score" title="keyword / semantic">{Math.round(r.score * 100)}% match</span></div>
            <div className="muted">{r.document.primary?.invoice_number || "no invoice number"} · {r.document.primary?.supplier_name || "unknown supplier"} · {money(r.document.primary?.total, r.document.primary?.currency)}</div>
            <p className="snip">{r.snippet}</p>
          </li>))}</ul>))}
    </section>
  );
}
