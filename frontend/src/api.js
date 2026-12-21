export const API = import.meta.env.VITE_API_URL || "http://127.0.0.1:8100";
const KEY = import.meta.env.VITE_API_KEY;

async function request(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (KEY) headers["X-API-Key"] = KEY;
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts = { ...opts, body: JSON.stringify(opts.json) }; }
  let res;
  try { res = await fetch(API + path, { ...opts, headers }); }
  catch { throw new Error("Cannot reach the server. Is the backend running at " + API + "?"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !(data && data.results)) {
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join(", ") : "Request failed (" + res.status + ")");
  }
  return data;
}

const qs = (o) => { const p = new URLSearchParams(); Object.entries(o).forEach(([k, v]) => { if (v !== "" && v !== null && v !== undefined) p.set(k, v); }); const s = p.toString(); return s ? "?" + s : ""; };

export const api = {
  health: () => request("/health"),
  upload: (files) => { const fd = new FormData(); files.forEach((f) => fd.append("files", f)); return request("/documents/upload", { method: "POST", body: fd }); },
  status: (id) => request(`/documents/${id}/status`),
  list: (f) => request("/documents" + qs(f)),
  get: (id) => request(`/documents/${id}`),
  text: (id) => request(`/documents/${id}/text`),
  events: (id) => request(`/documents/${id}/events`),
  reprocess: (id, force) => request(`/documents/${id}/reprocess${force ? "?force=true" : ""}`, { method: "POST" }),
  reprocessFailed: () => request("/documents/reprocess-failed", { method: "POST" }),
  remove: (id) => request(`/documents/${id}`, { method: "DELETE" }),
  correct: (iid, body) => request(`/invoices/${iid}/correct`, { method: "PUT", json: body }),
  approve: (iid) => request(`/invoices/${iid}/approve`, { method: "POST" }),
  corrections: (iid) => request(`/invoices/${iid}/corrections`),
  search: (f) => request("/documents/search" + qs(f)),
  stats: () => request("/stats"),
  reconciliations: () => request("/reconciliations"),
  fileUrl: (id) => `${API}/documents/${id}/file`,
};
