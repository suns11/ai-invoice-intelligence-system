"""End-to-end processing of one document: extract text -> extract fields -> validate -> reconcile -> index."""
from __future__ import annotations

import re

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import update

from app.config import settings
from app.db import session_scope
from app.models import Document, Embedding, utcnow, ValidationIssue
from app.schemas.invoice import InvoiceData
from app.services import reconciliation
from app.services.document_processor import ExtractedContent, extract_content
from app.services.embeddings import chunk_text, embed_texts
from app.services.extractor import extract_segment
from app.services.llm_extractor import llm_available
from app.services.repository import add_event, create_invoice, validate_and_store
from app.services.segmentation import segment_pages


def upload_path(doc_id: str, extension: str) -> Path:
    return settings.UPLOAD_DIR / f"{doc_id}{extension}"


def set_progress(doc_id: str, stage: str, progress: int) -> None:
    with session_scope() as s:   # UPDATE only - do not load the (large) extracted_text column
        s.execute(update(Document).where(Document.id == doc_id).values(stage=stage, progress=min(100, progress)))


_INVOICE_WORDS = re.compile(r"\b(invoice|receipt|bill(ed)?\s+to|cash\s+memo|amount\s+due)\b|চালান|ইনভয়েস", re.I)


def _looks_like_invoice(d: InvoiceData, text: str = "") -> bool:
    """An amount alone is not enough: require invoice wording or several invoice fields."""
    if all(v is None for v in (d.invoice_number, d.total, d.subtotal)):
        return False
    fields = (d.invoice_number, d.invoice_date, d.supplier_name, d.customer_name, d.subtotal, d.tax, d.total, d.line_items or None)
    found = sum(v is not None for v in fields)
    if d.invoice_number and (d.total is not None or d.subtotal is not None):
        return True
    return found >= 3 or (found >= 1 and bool(_INVOICE_WORDS.search(text)))


def _form_text(text: str) -> str:
    """Turn spreadsheet rows ("Supplier | Acme | |") into the "Supplier: Acme" shape the extractor reads."""
    out = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("|") if c.strip()]
        if len(cells) == 2 and not any(ch.isdigit() for ch in cells[0]):
            out.append(f"{cells[0].rstrip(':')}: {cells[1]}")
        else:
            out.append("   ".join(cells))
    return "\n".join(out)


def _extract_all(content: ExtractedContent, doc_id: str) -> list[tuple[InvoiceData, str, int | None, int | None]]:
    """Returns [(invoice, source, page_start, page_end)]."""
    results: list[tuple[InvoiceData, str, int | None, int | None]] = []
    if content.kind == "spreadsheet":
        from app.services.tabular import parse_spreadsheet_invoices

        parsed, unstructured_sheets = parse_spreadsheet_invoices(content.sheets or [])
        # Invoice summary rows and separate line-item sheets are combined into
        # one invoice by invoice number. Do not create a fake invoice per item row.
        results.extend((inv, "table", None, None) for inv in parsed)

        sheet_positions = {name: idx for idx, (name, _) in enumerate(content.sheets or [])}
        for name, _df in unstructured_sheets:
            idx = sheet_positions[name]
            text = _form_text(content.pages[idx][1])
            inv, src = extract_segment(text)
            if _looks_like_invoice(inv, text):
                results.append((inv, src, idx + 1, idx + 1))
        return results

    segments = segment_pages(content.pages)
    use_pool = len(segments) > 3 and llm_available() and settings.EXTRACTOR != "rules"
    done = 0

    def work(seg):
        return seg, extract_segment(seg.text)

    if use_pool:
        with ThreadPoolExecutor(max_workers=settings.LLM_CONCURRENCY) as pool:
            for seg, (inv, src) in pool.map(work, segments):
                done += 1
                if done % 5 == 0:
                    set_progress(doc_id, "extracting_fields", 45 + int(35 * done / len(segments)))
                if _looks_like_invoice(inv, seg.text):
                    results.append((inv, src, seg.page_start, seg.page_end))
    else:
        for seg in segments:
            inv, src = extract_segment(seg.text)
            done += 1
            if done % 20 == 0:
                set_progress(doc_id, "extracting_fields", 45 + int(35 * done / len(segments)))
            if _looks_like_invoice(inv, seg.text):
                results.append((inv, src, seg.page_start, seg.page_end))
    return results


def _index(session, doc: Document, text: str) -> None:
    summaries = []
    for inv in doc.invoices:
        summaries.append(
            f"Invoice {inv.invoice_number or 'unknown'} from {inv.supplier_name or 'unknown supplier'} to {inv.customer_name or 'unknown customer'} "
            f"dated {inv.invoice_date or 'unknown'} total {inv.total if inv.total is not None else 'unknown'} {inv.currency or ''}. "
            + "; ".join((li.get("description") or "") for li in (inv.line_items or [])[:8]))
    summaries = summaries[: settings.MAX_CHUNKS_PER_DOC // 2]
    chunks = chunk_text(text, limit=settings.MAX_CHUNKS_PER_DOC - len(summaries))
    texts = summaries + chunks
    if not texts:
        return
    provider, vectors = embed_texts(texts)
    for i, (t, v) in enumerate(zip(texts, vectors)):
        session.add(Embedding(document_id=doc.id, chunk_index=i, kind="summary" if i < len(summaries) else "text", text=t[:4000], provider=provider, vector=v))


def run_pipeline(doc_id: str) -> bool:
    """Never raises. Returns True when the document finished (status completed / needs_review)."""
    started = time.perf_counter()
    try:
        with session_scope() as s:
            doc = s.get(Document, doc_id)
            if doc is None:
                return False
            doc.status, doc.stage, doc.progress, doc.error = "processing", "reading_file", 3, None
            doc.started_at, doc.finished_at = utcnow(), None
            path = upload_path(doc_id, doc.extension)
            add_event(s, doc_id, "start", "ok", f"Processing {doc.filename}")
        if not path.exists():
            raise FileNotFoundError("Original uploaded file is missing from storage")

        # ---- 1. text extraction (digital text / OCR / spreadsheet parsing)
        t0, last = time.perf_counter(), [0]

        def on_progress(done: int, total: int) -> None:
            pct = 5 + int(40 * done / max(1, total))
            if pct != last[0]:
                last[0] = pct
                set_progress(doc_id, "extracting_text", pct)

        content = extract_content(path, on_progress)
        text = content.text
        if not text.strip():
            raise ValueError("No readable text found in document")
        with session_scope() as s:
            doc = s.get(Document, doc_id)
            doc.page_count, doc.ocr_confidence = content.page_count, content.ocr_confidence
            doc.extracted_text = text[: settings.MAX_STORED_TEXT_CHARS]
            doc.stage, doc.progress = "extracting_fields", 45
            msg = f"{content.page_count} page(s)/sheet(s)" + (f", OCR on {content.ocr_pages}" if content.ocr_pages else "")
            if content.ocr_confidence is not None:
                msg += f", mean OCR confidence {content.ocr_confidence:.0f}%"
            add_event(s, doc_id, "extract_text", "warning" if content.notes else "ok", "; ".join([msg] + content.notes)[:1000], int((time.perf_counter() - t0) * 1000))

        # ---- 2. field extraction
        t0 = time.perf_counter()
        extracted = _extract_all(content, doc_id)
        sources = {src for _, src, _, _ in extracted}
        mode = "rules_fallback" if "rules_fallback" in sources else (sources.pop() if len(sources) == 1 else ("mixed" if sources else "rules"))

        # ---- 3. persist + validate + reconcile
        with session_scope() as s:
            doc = s.get(Document, doc_id)
            doc.extraction_mode, doc.stage, doc.progress = mode, "validating", 82
            add_event(s, doc_id, "extract_fields", "ok" if extracted else "warning",
                      f"{len(extracted)} invoice(s) found, mode={mode}", int((time.perf_counter() - t0) * 1000))
            t1 = time.perf_counter()
            invoices = []
            for seq, (data, src, ps, pe) in enumerate(extracted, start=1):
                inv = create_invoice(s, doc_id, seq, data, src, ps, pe)
                validate_and_store(s, inv)
                invoices.append(inv)
            touched: set[str] = {doc_id}
            for inv in invoices:
                touched |= reconciliation.reconcile_invoice(s, inv)
            if not invoices:
                s.add(ValidationIssue(document_id=doc_id, invoice_id=None, code="NO_INVOICE_DETECTED", severity="warning", field=None,
                                      message="No invoice data (invoice number or amounts) could be found in this document", details={}))
            s.flush()
            s.expire(doc, ["invoices"])
            # status must not be 'processing' for the review-flag recompute to apply
            doc.status = "completed"
            reconciliation.recompute_review_flags(s, touched)
            add_event(s, doc_id, "validate", "ok", f"{sum(1 for i in invoices if i.needs_review)} of {len(invoices)} invoice(s) need review",
                      int((time.perf_counter() - t1) * 1000))
            doc.stage, doc.progress = "indexing", 92

        # ---- 4. search index (failure here must not fail the document)
        t2 = time.perf_counter()
        try:
            with session_scope() as s:
                doc = s.get(Document, doc_id)
                _index(s, doc, text)
                add_event(s, doc_id, "index", "ok", None, int((time.perf_counter() - t2) * 1000))
        except Exception as e:
            with session_scope() as s:
                add_event(s, doc_id, "index", "warning", f"Search indexing failed: {e}"[:500])

        with session_scope() as s:
            doc = s.get(Document, doc_id)
            doc.stage, doc.progress, doc.finished_at = "done", 100, utcnow()
            doc.processing_ms = int((time.perf_counter() - started) * 1000)
            add_event(s, doc_id, "done", "ok", f"Finished with status {doc.status}", doc.processing_ms)
        return True
    except Exception as e:
        with session_scope() as s:
            doc = s.get(Document, doc_id)
            if doc is not None:
                doc.status, doc.stage, doc.progress = "failed", "failed", 100
                doc.error = str(e)[:1000]
                doc.needs_review = False
                doc.finished_at = utcnow()
                doc.processing_ms = int((time.perf_counter() - started) * 1000)
                add_event(s, doc_id, "failed", "error", str(e)[:500], doc.processing_ms)
        return False