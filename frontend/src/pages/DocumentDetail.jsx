import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, ErrorNote, Progress, bytes, ms, usePolling, issueName, downloadCsv } from "../ui.jsx";

const TEXT_FIELDS = [["invoice_number", "Invoice number"], ["invoice_date", "Invoice date", "date"], ["due_date", "Due date", "date"], ["supplier_name", "Supplier"], ["customer_name", "Customer"], ["currency", "Currency"]];
const NUM_FIELDS = [
  ["subtotal", "Subtotal"],
  ["tax", "Tax"],
  ["shipping", "Shipping"],
  ["discount", "Discount"],
  ["other_charges", "Other charges"],
  ["total", "Total"]
];

function Confidence({ value }) {
  if (value === undefined) return null;
  const cls = value >= 0.85 ? "hi" : value >= 0.6 ? "mid" : "lo";
  return <span className={`conf ${cls}`} title={`Extraction confidence ${Math.round(value * 100)}%`}>{Math.round(value * 100)}%</span>;
}

function InvoiceCard({ inv, reload, setError }) {
  const [draft, setDraft] = useState(() => toDraft(inv));
  const [saving, setSaving] = useState(false);
  useEffect(() => setDraft(toDraft(inv)), [inv]);
  function toDraft(i) { return { ...Object.fromEntries([...TEXT_FIELDS, ...NUM_FIELDS].map(([k]) => [k, i[k] ?? ""])), line_items: (i.line_items || []).map((l) => ({ ...l })) }; }
  const byField = {};
  inv.issues.forEach((i) => { if (i.field) (byField[i.field] ||= []).push(i); });
  const num = (v) => (v === "" || v === null ? null : Number(v));
  const dirty = JSON.stringify(draft) !== JSON.stringify(toDraft(inv));

  async function save() {
    setSaving(true); setError("");
    const orig = toDraft(inv), body = {};
    for (const [k] of TEXT_FIELDS) if (draft[k] !== orig[k]) body[k] = draft[k];
    for (const [k] of NUM_FIELDS) if (draft[k] !== orig[k]) body[k] = num(draft[k]);
    if (JSON.stringify(draft.line_items) !== JSON.stringify(orig.line_items))
      body.line_items = draft.line_items.map((l) => ({ description: l.description || null, quantity: num(l.quantity), unit_price: num(l.unit_price), amount: num(l.amount) }));
    try { await api.correct(inv.id, body); await reload(); } catch (e) { setError(e.message); } finally { setSaving(false); }
  }
  const approve = async () => { try { await api.approve(inv.id); await reload(); } catch (e) { setError(e.message); } };
  const setLine = (i, k, v) => setDraft({ ...draft, line_items: draft.line_items.map((l, n) => (n === i ? { ...l, [k]: v } : l)) });

  return (
    <article className={`invoice ${inv.needs_review ? "flag" : ""}`}>
      <header>
        <h3>{inv.invoice_number || "Invoice without number"}{inv.page_start && <span className="muted"> · page {inv.page_start}{inv.page_end !== inv.page_start ? `–${inv.page_end}` : ""}</span>}</h3>
        <div className="row-gap">
          <span className="muted">via {inv.source.replace("_", " ")}</span>
          {inv.review_status !== "pending" && <span className="pill ok">{inv.review_status}</span>}
          {inv.needs_review ? <Badge status="needs_review" /> : <Badge status="completed" />}
        </div>
      </header>
      <div className="fields">
        {[...TEXT_FIELDS, ...NUM_FIELDS].map(([k, label, type]) => (
          <label key={k} className={byField[k]?.some((i) => i.severity === "error") ? "bad" : byField[k] ? "warnf" : ""}>
            <span>{label} <Confidence value={inv.field_confidence?.[k]} /></span>
            <input type={type === "date" ? "text" : NUM_FIELDS.some(([n]) => n === k) ? "number" : "text"} step="0.01" placeholder={type === "date" ? "YYYY-MM-DD" : "Not found"}
              value={draft[k]} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
            {byField[k]?.map((i) => <small key={i.id}>{i.message}</small>)}
          </label>
        ))}
      </div>
      <h4>Line items</h4>
      {draft.line_items.length === 0 ? <p className="muted">No line items were found.</p> : (
        <div className="table-wrap"><table className="lines"><thead><tr><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th></tr></thead>
          <tbody>{draft.line_items.map((l, i) => (
            <tr key={i}>
              <td><input value={l.description ?? ""} onChange={(e) => setLine(i, "description", e.target.value)} /></td>
              {["quantity", "unit_price", "amount"].map((k) => <td key={k}><input className="num" type="number" step="0.01" value={l[k] ?? ""} onChange={(e) => setLine(i, k, e.target.value)} /></td>)}
            </tr>))}</tbody></table></div>
      )}
      {inv.issues.length > 0 && (
        <div className="issues"><h4>Validation: {["error", "warning", "info"].map((s) => [inv.issues.filter((i) => i.severity === s).length, s]).filter(([n]) => n).map(([n, s]) => `${n} ${s}${n > 1 && s !== "info" ? "s" : ""}`).join(", ")}</h4>
          <ul>{[...inv.issues].sort((a, b) => ["error", "warning", "info"].indexOf(a.severity) - ["error", "warning", "info"].indexOf(b.severity)).map((i) => <li key={i.id} className={i.severity}><strong>{issueName(i.code)}.</strong> {i.message}{i.details?.other_document_id && <> <a href={`#/doc/${i.details.other_document_id}`}>open other document</a></>}</li>)}</ul></div>
      )}
      {inv.notes.length > 0 && <ul className="notes">{inv.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
      <footer>
        <button className="primary" disabled={!dirty || saving} onClick={save}>{saving ? "Saving…" : "Save corrections"}</button>
        <button disabled={dirty || inv.review_status === "approved" || !inv.needs_review} onClick={approve} title="Accept this record as it is">Approve as is</button>
        {dirty && <button className="link" onClick={() => setDraft(toDraft(inv))}>Discard changes</button>}
      </footer>
    </article>
  );
}

export default function DocumentDetail({ id, go }) {
  const [doc, setDoc] = useState(null);
  const [tab, setTab] = useState("results");
  const [text, setText] = useState(null);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState("");
  const reload = useCallback(async () => { try { setDoc(await api.get(id)); } catch (e) { setError(e.message); } }, [id]);
  useEffect(() => { setDoc(null); reload(); }, [reload]);
  useEffect(() => { if (tab === "text" && text === null) api.text(id).then((t) => setText(t)).catch((e) => setError(e.message)); if (tab === "history") api.events(id).then(setEvents).catch((e) => setError(e.message)); }, [tab, id, doc?.status]);
  const live = doc && ["queued", "processing"].includes(doc.status);
  usePolling(reload, 1500, !!live, [id]);

  if (!doc) return <section><ErrorNote error={error} />{!error && <p className="muted">Loading…</p>}</section>;
  const isPdf = doc.extension === ".pdf", isImg = doc.file_type === "image" && ![".tif", ".tiff"].includes(doc.extension);
  const remove = async () => { if (confirm("Delete this document and everything extracted from it?")) { try { await api.remove(id); go("documents"); } catch (e) { setError(e.message); } } };

  return (
    <section>
      <button className="link back" onClick={() => go("documents")}>← All documents</button>
      <header className="page-head row">
        <div><h1>{doc.filename}</h1>
          <p className="meta"><Badge status={doc.status} /> {doc.file_type} · {bytes(doc.size_bytes)}{doc.page_count ? ` · ${doc.page_count} ${doc.file_type === "spreadsheet" ? "sheet(s)" : "page(s)"}` : ""} · {ms(doc.processing_ms)}
            {doc.extraction_mode && <> · extracted by {doc.extraction_mode.replace("_", " ")}</>}{doc.ocr_confidence != null && <> · OCR confidence {Math.round(doc.ocr_confidence)}%</>}</p></div>
        <div className="row-gap">
          <a className="btn" href={api.fileUrl(id)} target="_blank" rel="noreferrer">Original file</a>
          {(doc.status === "failed" || doc.extraction_mode === "rules_fallback") && <button className="primary" onClick={async () => { try { await api.reprocess(id); reload(); } catch (e) { setError(e.message); } }}>Reprocess</button>}
          {!live && doc.status !== "failed" && <button onClick={async () => { if (confirm("Reprocessing replaces the extracted data and any manual corrections. Continue?")) { try { await api.reprocess(id, true); reload(); } catch (e) { setError(e.message); } } }}>Reprocess</button>}
          {doc.invoices.length > 0 && <button onClick={() => downloadCsv(doc.filename, doc.invoices)}>Download CSV</button>}
          <button className="danger" onClick={remove}>Delete</button>
        </div>
      </header>
      <ErrorNote error={error} />
      {live && <div className="note"><Progress value={doc.progress} status={doc.status} /> <span className="muted">{doc.stage?.replace(/_/g, " ")} · {doc.progress}%</span></div>}
      {doc.status === "failed" && <div className="note err"><strong>Processing failed.</strong> {doc.error}</div>}
      {doc.document_issues.map((i) => <div key={i.id} className="note err"><strong>{issueName(i.code)}.</strong> {i.message}</div>)}
      <div className="tabs" role="tablist">{[["results", "Extracted data"], ["text", "Raw text"], ["history", "Processing history"]].map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "results" && (
        <div className={`split ${isPdf || isImg ? "with-preview" : ""}`}>
          <div>{doc.invoices.length === 0 && !live && doc.status !== "failed" && <p className="muted">No invoice was detected in this file.</p>}
            {doc.invoices.map((inv) => <InvoiceCard key={inv.id} inv={inv} reload={reload} setError={setError} />)}</div>
          {isPdf && <iframe className="preview" title="Original document" src={api.fileUrl(id)} />}
          {isImg && <div className="preview"><img src={api.fileUrl(id)} alt="Original document" /></div>}
        </div>)}
      {tab === "text" && <pre className="rawtext">{text ? text.text || "(no text)" : "Loading…"}{text && text.total_chars > text.text.length ? `\n\n… showing first ${text.text.length} of ${text.total_chars} characters` : ""}</pre>}
      {tab === "history" && <table className="events"><thead><tr><th>When</th><th>Stage</th><th>Result</th><th className="num">Time</th></tr></thead><tbody>{events.map((e) => <tr key={e.id}><td>{new Date(e.created_at + "Z").toLocaleTimeString()}</td><td>{e.stage.replace(/_/g, " ")}</td><td className={e.status}>{e.status}{e.message ? ` — ${e.message}` : ""}</td><td className="num">{ms(e.duration_ms)}</td></tr>)}</tbody></table>}
    </section>
  );
}
