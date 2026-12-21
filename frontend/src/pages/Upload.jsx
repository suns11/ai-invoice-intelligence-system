import React, { useRef, useState } from "react";
import { api } from "../api.js";
import { Badge, ErrorNote, Progress, bytes, usePolling } from "../ui.jsx";

const OK = [".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"];

export default function Upload({ go }) {
  const [items, setItems] = useState([]);
  const [error, setError] = useState("");
  const [drag, setDrag] = useState(false);
  const input = useRef();

  async function send(fileList) {
    setError("");
    const files = [...fileList];
    const bad = files.filter((f) => !OK.some((e) => f.name.toLowerCase().endsWith(e)));
    const good = files.filter((f) => !bad.includes(f));
    const rejected = bad.map((f) => ({ key: crypto.randomUUID(), name: f.name, size: f.size, status: "failed", progress: 100, error: "Unsupported format. Use PDF, JPG, PNG, TIFF, XLSX, XLS or CSV." }));
    const pending = good.map((f) => ({ key: crypto.randomUUID(), name: f.name, size: f.size, status: "uploading", progress: 0 }));
    setItems((cur) => [...pending, ...rejected, ...cur]);
    if (!good.length) return;
    try {
      const res = await api.upload(good);
      setItems((cur) => cur.map((it) => {
        const idx = pending.findIndex((p) => p.key === it.key);
        if (idx < 0) return it;
        const r = res.results[idx];
        return r.accepted ? { ...it, id: r.document_id, status: "queued", progress: 0 } : { ...it, status: "failed", progress: 100, error: r.error };
      }));
    } catch (e) {
      setError(e.message);
      setItems((cur) => cur.map((it) => (pending.some((p) => p.key === it.key) ? { ...it, status: "failed", progress: 100, error: e.message } : it)));
    }
  }

  const active = items.some((i) => i.id && ["queued", "processing"].includes(i.status));
  usePolling(async () => {
    const live = items.filter((i) => i.id && ["queued", "processing"].includes(i.status));
    const upd = await Promise.all(live.map((i) => api.status(i.id).catch(() => null)));
    setItems((cur) => cur.map((it) => { const s = upd[live.findIndex((l) => l.key === it.key)]; return s ? { ...it, status: s.status, progress: s.progress, stage: s.stage, error: s.error } : it; }));
  }, 1200, active, [items.length]);

  async function retry(it) {
    try { await api.reprocess(it.id); setItems((c) => c.map((x) => (x.key === it.key ? { ...x, status: "queued", progress: 0, error: null } : x))); } catch (e) { setError(e.message); }
  }

  return (
    <section>
      <header className="page-head"><h1>Upload documents</h1><p>Invoices, receipts, scans and spreadsheets. Several files at once are fine — they are processed in the background.</p></header>
      <ol className="steps">
        <li><b>Add files</b><span>Drop them below. They are read automatically.</span></li>
        <li><b>Check results</b><span>Open a file and fix anything marked.</span></li>
        <li><b>Save or export</b><span>Approve the record or download it as CSV.</span></li>
      </ol>
      <div className={`drop ${drag ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }}>
        <p><strong>Drop files here</strong> or</p>
        <button className="primary" onClick={() => input.current.click()}>Choose files</button>
        <input ref={input} type="file" multiple hidden accept={OK.join(",")} onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
        <small>PDF · JPG · PNG · TIFF · XLSX · XLS · CSV — up to 50 MB each</small>
      </div>
      <ErrorNote error={error} />
      {items.length === 0 ? null : (
        <>
        <p className="muted" role="status">{items.filter((i) => i.status === "completed").length} done, {items.filter((i) => i.status === "needs_review").length} need review, {items.filter((i) => i.status === "failed").length} failed</p>
        <ul className="queue">
          {items.map((it) => (
            <li key={it.key}>
              <div className="q-main">
                <span className="q-name">{it.name}</span><span className="muted">{bytes(it.size)}</span>
                <Badge status={it.status === "uploading" ? "processing" : it.status} />
              </div>
              <Progress value={it.status === "uploading" ? 5 : it.progress} status={it.status} />
              <div className="q-foot">
                <span className="muted">{it.status === "uploading" ? "Uploading…" : it.error ? it.error : it.stage ? it.stage.replace(/_/g, " ") : ""}</span>
                <span className="actions">
                  {it.id && ["completed", "needs_review"].includes(it.status) && <button className="link" onClick={() => go("doc/" + it.id)}>Review results</button>}
                  {it.id && it.status === "failed" && <button className="link" onClick={() => retry(it)}>Retry</button>}
                </span>
              </div>
            </li>
          ))}
        </ul>
        </>
      )}
    </section>
  );
}
