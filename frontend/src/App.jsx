import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import Upload from "./pages/Upload.jsx";
import Documents from "./pages/Documents.jsx";
import DocumentDetail from "./pages/DocumentDetail.jsx";
import Search from "./pages/Search.jsx";
import Dashboard from "./pages/Dashboard.jsx";

const NAV = [["upload", "Upload"], ["documents", "Documents"], ["search", "Search"], ["dashboard", "Overview"]];
const parse = () => { const h = location.hash.replace(/^#\/?/, "").split("/"); return { page: h[0] || "upload", id: h[1] }; };

export default function App() {
  const [route, setRoute] = useState(parse());
  useEffect(() => { const f = () => setRoute(parse()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  const [warn, setWarn] = useState("");
  useEffect(() => {
    // Check again every 10 s so the warning clears once the server or OCR is ready.
    const check = () => api.health().then((h) => setWarn(h.ocr_available ? "" : "OCR is not ready, so scanned files and images cannot be read. Install Tesseract" + (h.ocr_missing_languages?.length ? ` language data: ${h.ocr_missing_languages.join(", ")}` : " or set TESSERACT_CMD") + ".")).catch(() => setWarn("Cannot reach the server. Start the backend; this message clears by itself."));
    check();
    const timer = setInterval(check, 10000);
    return () => clearInterval(timer);
  }, []);
  const go = (p) => { location.hash = "#/" + p; };
  const active = route.page === "doc" ? "documents" : route.page;
  return (
    <div className="shell">
      <aside className="rail">
        <div className="brand"><span className="mark">Ledger</span><small>Document intelligence</small></div>
        <nav>{NAV.map(([k, l]) => <a key={k} href={`#/${k}`} className={active === k ? "on" : ""}>{l}</a>)}</nav>
      </aside>
      <main>
        {warn && <div className="note err" role="alert">{warn}</div>}
        {route.page === "upload" && <Upload go={go} />}
        {route.page === "documents" && <Documents go={go} />}
        {route.page === "doc" && <DocumentDetail id={route.id} go={go} />}
        {route.page === "search" && <Search go={go} />}
        {route.page === "dashboard" && <Dashboard go={go} />}
      </main>
    </div>
  );
}