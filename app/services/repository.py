"""Database helpers shared by the pipeline and the API."""
from __future__ import annotations

import time
from contextlib import contextmanager

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Document, Embedding, Invoice, ProcessingEvent, ValidationIssue
from app.schemas.invoice import InvoiceData
from app.services import reconciliation
from app.services.validator import requires_review, validate_invoice


def add_event(session: Session, doc_id: str, stage: str, status: str, message: str | None = None, duration_ms: int | None = None) -> None:
    session.add(ProcessingEvent(document_id=doc_id, stage=stage, status=status, message=message, duration_ms=duration_ms))


@contextmanager
def timed(session: Session, doc_id: str, stage: str):
    start = time.perf_counter()
    try:
        yield
    except Exception as e:
        add_event(session, doc_id, stage, "error", str(e)[:500], int((time.perf_counter() - start) * 1000))
        raise
    else:
        add_event(session, doc_id, stage, "ok", None, int((time.perf_counter() - start) * 1000))


def store_validation(session: Session, inv: Invoice, issues: list[dict]) -> None:
    session.execute(delete(ValidationIssue).where(ValidationIssue.invoice_id == inv.id))
    for i in issues:
        session.add(ValidationIssue(document_id=inv.document_id, invoice_id=inv.id, code=i["code"], severity=i["severity"],
                                    field=i.get("field"), message=i["message"], details=i.get("details", {})))
    session.flush()


def create_invoice(session: Session, doc_id: str, seq: int, data: InvoiceData, source: str,
                   page_start: int | None = None, page_end: int | None = None) -> Invoice:
    inv = Invoice(
        document_id=doc_id, seq=seq, page_start=page_start, page_end=page_end, source=source,
        invoice_number=data.invoice_number, invoice_date=data.invoice_date, due_date=data.due_date,
        supplier_name=data.supplier_name, customer_name=data.customer_name, currency=data.currency,
        subtotal=data.subtotal, tax=data.tax,
        shipping=data.shipping, discount=data.discount,
        other_charges=data.other_charges, total=data.total,
        line_items=[li.model_dump() for li in data.line_items], field_confidence=data.field_confidence,
        missing_fields=data.missing_fields, notes=data.notes,
    )
    reconciliation.invoice_keys(inv)
    session.add(inv)
    session.flush()
    return inv


def validate_and_store(session: Session, inv: Invoice) -> None:
    issues = validate_invoice(reconciliation.invoice_to_dict(inv))
    store_validation(session, inv, issues)
    inv.needs_review = requires_review(issues, inv.review_status)


def refresh_after_edit(session: Session, inv: Invoice) -> None:
    """Re-run own validation + duplicate/cross checks after a manual correction."""
    reconciliation.invoice_keys(inv)
    touched = reconciliation.clear_links(session, [inv.id])
    session.execute(delete(ValidationIssue).where(ValidationIssue.invoice_id == inv.id))
    session.flush()
    validate_and_store(session, inv)
    touched |= reconciliation.reconcile_invoice(session, inv)
    touched.add(inv.document_id)
    reconciliation.recompute_review_flags(session, touched)


def purge_document_results(session: Session, doc: Document) -> set[str]:
    """Used by reprocessing: drop invoices/issues/embeddings/links of one document, keep the document row + history."""
    ids = [i.id for i in doc.invoices]
    touched = reconciliation.clear_links(session, ids)
    session.execute(delete(ValidationIssue).where(ValidationIssue.document_id == doc.id))
    session.execute(delete(Embedding).where(Embedding.document_id == doc.id))
    session.execute(delete(Invoice).where(Invoice.document_id == doc.id))
    session.flush()
    session.expire(doc, ["invoices"])
    return touched


def get_invoice_issues(session: Session, invoice_id: int) -> list[ValidationIssue]:
    return list(session.scalars(select(ValidationIssue).where(ValidationIssue.invoice_id == invoice_id).order_by(ValidationIssue.id)))
