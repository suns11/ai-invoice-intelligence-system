from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Correction, Invoice
from app.schemas.invoice import InvoiceCorrectionRequest
from app.security import require_api_key
from app.services import repository
from app.services.reconciliation import recompute_review_flags
from app.services.serializers import invoice_out
from app.utils.text import is_valid_iso_date, normalize_date

router = APIRouter(prefix="/invoices", tags=["Invoices"], dependencies=[Depends(require_api_key)])

EDITABLE = ["invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "shipping", "discount", "other_charges", "total", "line_items"]


def _get(db: Session, invoice_id: int) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    return inv


@router.get("/{invoice_id}")
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    return invoice_out(inv, repository.get_invoice_issues(db, inv.id))


@router.put("/{invoice_id}/correct", summary="Manually correct fields; the invoice is re-validated automatically")
def correct_invoice(invoice_id: int, body: InvoiceCorrectionRequest, db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    changes = {k: getattr(body, k) for k in body.model_fields_set if k in EDITABLE}
    if not changes:
        raise HTTPException(400, "No editable fields were provided")
    conf = dict(inv.field_confidence or {})
    for field, new in changes.items():
        if field == "line_items":
            new_val = [li.model_dump() if hasattr(li, "model_dump") else li for li in (new or [])]
        elif isinstance(new, str):
            new_val = new.strip() or None
            if new_val and field in ("invoice_date", "due_date") and not is_valid_iso_date(new_val):
                iso, _ = normalize_date(new_val)
                new_val = iso or new_val          # keep raw text if unparseable - the validator reports INVALID_DATE
            if new_val and field == "currency":
                new_val = new_val.upper()
        else:
            new_val = new
        old_val = getattr(inv, field)
        if old_val != new_val:
            db.add(Correction(invoice_id=inv.id, document_id=inv.document_id, field=field,
                              old_value=None if old_val is None else str(old_val), new_value=None if new_val is None else str(new_val)))
            setattr(inv, field, new_val)
        conf[field] = 1.0    # a human confirmed it
    inv.field_confidence = conf
    inv.review_status = "corrected"
    inv.missing_fields = [f for f in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
                          if getattr(inv, f) in (None, "")] + ([] if inv.line_items else ["line_items"])
    db.flush()
    repository.refresh_after_edit(db, inv)
    db.flush()
    db.refresh(inv)
    return {"message": "Invoice corrected and re-validated", "invoice": invoice_out(inv, repository.get_invoice_issues(db, inv.id))}


@router.post("/{invoice_id}/approve", summary="Mark a reviewed invoice as accepted (clears the review flag)")
def approve_invoice(invoice_id: int, db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    inv.review_status = "approved"
    db.flush()
    recompute_review_flags(db, {inv.document_id})
    db.flush()
    db.refresh(inv)
    return {"message": "Invoice approved", "invoice": invoice_out(inv, repository.get_invoice_issues(db, inv.id))}


@router.get("/{invoice_id}/corrections", summary="Audit trail of manual corrections")
def corrections(invoice_id: int, db: Session = Depends(get_db)):
    _get(db, invoice_id)
    rows = db.scalars(select(Correction).where(Correction.invoice_id == invoice_id).order_by(Correction.id))
    return [{"id": c.id, "field": c.field, "old_value": c.old_value, "new_value": c.new_value, "created_at": c.created_at.isoformat()} for c in rows]
