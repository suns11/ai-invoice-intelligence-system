from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Document, Invoice, ValidationIssue


def issue_out(i: ValidationIssue) -> dict:
    return {"id": i.id, "invoice_id": i.invoice_id, "code": i.code, "severity": i.severity, "field": i.field,
            "message": i.message, "details": i.details or {}, "related_invoice_id": i.related_invoice_id}


def invoice_out(inv: Invoice, issues: list[ValidationIssue]) -> dict:
    return {
        "id": inv.id, "document_id": inv.document_id, "seq": inv.seq, "page_start": inv.page_start, "page_end": inv.page_end,
        "source": inv.source, "invoice_number": inv.invoice_number, "invoice_date": inv.invoice_date, "due_date": inv.due_date,
        "supplier_name": inv.supplier_name, "customer_name": inv.customer_name, "currency": inv.currency,
        "subtotal": inv.subtotal, "tax": inv.tax,
        "shipping": inv.shipping, "discount": inv.discount,
        "other_charges": inv.other_charges,
        "total": inv.total, "line_items": inv.line_items or [],
        "field_confidence": inv.field_confidence or {}, "missing_fields": inv.missing_fields or [], "notes": inv.notes or [],
        "needs_review": inv.needs_review, "review_status": inv.review_status,
        "issues": [issue_out(i) for i in issues],
    }


def issue_counts(session: Session, doc_ids: list[str]) -> dict[str, dict]:
    if not doc_ids:
        return {}
    rows = session.execute(
        select(ValidationIssue.document_id,
               func.sum(case((ValidationIssue.severity == "error", 1), else_=0)),
               func.sum(case((ValidationIssue.severity == "warning", 1), else_=0)))
        .where(ValidationIssue.document_id.in_(doc_ids)).group_by(ValidationIssue.document_id)).all()
    return {d: {"errors": int(e or 0), "warnings": int(w or 0)} for d, e, w in rows}


def document_summaries(session: Session, docs: list[Document]) -> list[dict]:
    ids = [d.id for d in docs]
    counts = issue_counts(session, ids)
    first: dict[str, Invoice] = {}
    n_inv: dict[str, int] = {}
    if ids:
        for inv in session.scalars(select(Invoice).where(Invoice.document_id.in_(ids)).order_by(Invoice.seq)):
            n_inv[inv.document_id] = n_inv.get(inv.document_id, 0) + 1
            first.setdefault(inv.document_id, inv)
    out = []
    for d in docs:
        f = first.get(d.id)
        out.append({
            "id": d.id, "filename": d.filename, "file_type": d.file_type, "size_bytes": d.size_bytes, "status": d.status,
            "stage": d.stage, "progress": d.progress, "error": d.error, "needs_review": d.needs_review,
            "page_count": d.page_count, "ocr_confidence": d.ocr_confidence, "extraction_mode": d.extraction_mode,
            "created_at": d.created_at.isoformat() if d.created_at else None, "processing_ms": d.processing_ms,
            "invoice_count": n_inv.get(d.id, 0),
            "issues": counts.get(d.id, {"errors": 0, "warnings": 0}),
            "primary": None if f is None else {"invoice_number": f.invoice_number, "supplier_name": f.supplier_name,
                                                 "customer_name": f.customer_name, "invoice_date": f.invoice_date,
                                                 "total": f.total, "currency": f.currency},
        })
    return out
