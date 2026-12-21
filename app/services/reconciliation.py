"""Duplicate detection + cross-document verification (PDF<->PDF, PDF<->Excel)."""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Document, Invoice, Reconciliation, ValidationIssue
from app.services.validator import requires_review
from app.utils.text import normalize_key, normalize_text

COMPARE_FIELDS = ["total", "subtotal", "tax", "shipping", "discount", "other_charges",
                  "invoice_date", "currency", "supplier_name", "customer_name"]
MONEY_TOL = 0.02


def invoice_keys(inv: Invoice) -> None:
    inv.invoice_key = normalize_key(inv.invoice_number)
    inv.supplier_key = normalize_key(inv.supplier_name)


def invoice_to_dict(inv: Invoice) -> dict:
    return {
        "invoice_number": inv.invoice_number, "invoice_date": inv.invoice_date, "due_date": inv.due_date,
        "supplier_name": inv.supplier_name, "customer_name": inv.customer_name, "currency": inv.currency,
        "subtotal": inv.subtotal, "tax": inv.tax, "shipping": inv.shipping,
          "discount": inv.discount, "other_charges": inv.other_charges, "total": inv.total,
        "line_items": inv.line_items or [], "field_confidence": inv.field_confidence or {},
    }


def _category(doc: Document) -> str:
    return "excel" if doc.file_type == "spreadsheet" else "pdf"



def _duplicate_match_basis(a: Invoice, b: Invoice) -> str | None:
    """Return why two records are considered the same invoice, else None.

    Same invoice number + same known supplier is the normal key. If supplier
    identity is missing on either side, require independent date and total
    agreement instead of treating the shared number alone as conclusive.
    """
    if not a.invoice_key or a.invoice_key != b.invoice_key:
        return None
    if a.supplier_key and b.supplier_key:
        na, nb = normalize_text(a.supplier_name), normalize_text(b.supplier_name)
        if na != nb and na not in nb and nb not in na:
            return None
        return "invoice_number+supplier"

    # Missing supplier: only a high-specificity fallback may create a duplicate.
    if not a.invoice_date or not b.invoice_date or a.invoice_date != b.invoice_date:
        return None
    if a.total is None or b.total is None or abs(a.total - b.total) > MONEY_TOL:
        return None
    if a.currency and b.currency and a.currency.upper() != b.currency.upper():
        return None
    return "invoice_number+date+total"

def _differences(a: Invoice, b: Invoice) -> list[dict]:
    diffs = []
    for f in COMPARE_FIELDS:
        va, vb = getattr(a, f), getattr(b, f)
        if va is None or vb is None:
            continue  # cannot compare what one side does not have
        if f in ("total", "subtotal", "tax", "shipping", "discount", "other_charges"):
            same = abs(va - vb) <= MONEY_TOL
        elif f in ("supplier_name", "customer_name"):
            na, nb = normalize_text(va), normalize_text(vb)
            same = na == nb or na in nb or nb in na
        else:
            same = str(va).strip().upper() == str(vb).strip().upper()
        if not same:
            diffs.append({"field": f, "a": va, "b": vb})
    return diffs


def clear_links(session: Session, invoice_ids: list[int]) -> set[str]:
    """Remove cross-document artefacts that involve these invoices. Returns ids of OTHER documents that were touched."""
    if not invoice_ids:
        return set()
    touched: set[str] = set()
    for iss in session.scalars(select(ValidationIssue).where(ValidationIssue.related_invoice_id.in_(invoice_ids))).all():
        touched.add(iss.document_id)
        session.delete(iss)
    for rec in session.scalars(select(Reconciliation).where(or_(Reconciliation.invoice_a_id.in_(invoice_ids), Reconciliation.invoice_b_id.in_(invoice_ids)))).all():
        session.delete(rec)
    session.flush()
    return touched


def reconcile_invoice(session: Session, inv: Invoice) -> set[str]:
    """Compare `inv` with every other invoice sharing the same invoice number (and supplier when both are known)."""
    touched: set[str] = set()
    if not inv.invoice_key:
        return touched
    q = select(Invoice).where(Invoice.invoice_key == inv.invoice_key, Invoice.id != inv.id)
    mine = session.get(Document, inv.document_id)
    for other in session.scalars(q).all():
        match_basis = _duplicate_match_basis(inv, other)
        if match_basis is None:
            continue  # invoice number alone is insufficient when supplier is unknown/different
        theirs = session.get(Document, other.document_id)
        diffs = _differences(inv, other)
        same_doc = inv.document_id == other.document_id
        cat_a, cat_b = _category(mine), _category(theirs)
        cross = (not same_doc) and cat_a != cat_b
        kind = f"{cat_a}-{cat_b}" if cat_a == cat_b else "pdf-excel"
        a_id, b_id = sorted((inv.id, other.id))
        if session.scalar(select(Reconciliation.id).where(Reconciliation.invoice_a_id == a_id, Reconciliation.invoice_b_id == b_id)):
            continue  # pair already handled (e.g. when the other invoice of the same document was processed)
        a_inv, b_inv = (inv, other) if inv.id == a_id else (other, inv)
        session.add(Reconciliation(invoice_a_id=a_id, invoice_b_id=b_id, document_a_id=a_inv.document_id,
                                   document_b_id=b_inv.document_id, kind=kind,
                                   status="mismatch" if diffs else "match", differences=diffs))
        # one issue on each side so whichever record is opened shows the problem
        for subject, peer, peer_doc in ((inv, other, theirs), (other, inv, mine)):
            if cross:
                if diffs:
                    session.add(ValidationIssue(
                        document_id=subject.document_id, invoice_id=subject.id, related_invoice_id=peer.id,
                        code="CROSS_MISMATCH", severity="error", field=diffs[0]["field"],
                        message=f"Does not match {peer_doc.filename}: " + "; ".join(f"{d['field']} {d['a'] if subject is inv else d['b']} vs {d['b'] if subject is inv else d['a']}" for d in diffs[:4]),
                        details={"other_document_id": peer.document_id, "other_filename": peer_doc.filename, "differences": diffs,
                                 "match_basis": match_basis}))
                # exact match across PDF and Excel = verified; nothing to flag
            else:
                session.add(ValidationIssue(
                    document_id=subject.document_id, invoice_id=subject.id, related_invoice_id=peer.id,
                    code="DUPLICATE_INVOICE", severity="error", field="invoice_number",
                    message=f"Duplicate of invoice {peer.invoice_number} in {peer_doc.filename}"
                            + (" (values differ: " + ", ".join(d["field"] for d in diffs) + ")" if diffs else " (identical values)"),
                    details={"other_document_id": peer.document_id, "other_filename": peer_doc.filename, "differences": diffs,
                                 "match_basis": match_basis}))
        touched.add(other.document_id)
    session.flush()
    return touched


def recompute_review_flags(session: Session, document_ids: set[str]) -> None:
    for doc_id in document_ids:
        doc = session.get(Document, doc_id)
        if doc is None or doc.status in ("queued", "processing", "failed"):
            continue
        any_review = False
        for inv in doc.invoices:
            issues = session.scalars(select(ValidationIssue).where(ValidationIssue.invoice_id == inv.id)).all()
            inv.needs_review = requires_review([{"severity": i.severity, "code": i.code} for i in issues], inv.review_status)
            any_review = any_review or inv.needs_review
        if not doc.invoices:
            # A readable file that simply is not an invoice (e.g. a README
            # screenshot) is completed with a visible warning, not sent to
            # manual invoice review.
            doc_issues = session.scalars(
                select(ValidationIssue).where(
                    ValidationIssue.document_id == doc_id,
                    ValidationIssue.invoice_id.is_(None),
                )
            ).all()
            any_review = requires_review(
                [{"severity": i.severity, "code": i.code} for i in doc_issues],
                "pending",
            ) if doc_issues else True
        doc.needs_review = any_review
        doc.status = "needs_review" if any_review else "completed"
