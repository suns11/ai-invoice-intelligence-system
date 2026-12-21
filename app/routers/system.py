import numpy as np
from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Correction, Document, Invoice, Reconciliation, ValidationIssue
from app.security import require_api_key
from app.services import reconciliation
from app.services.embeddings import active_provider
from app.services.llm_extractor import llm_available
from app.services.ocr import ocr_status
from app.services.queue import job_queue

router = APIRouter(tags=["System"])


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    ocr = ocr_status()
    return {"status": "healthy", "database": "ok", "queue": job_queue.stats(),
            "ocr_available": ocr["available"], "ocr_missing_languages": ocr["missing_languages"], "ocr": ocr,
            "llm_configured": llm_available(), "extractor_mode": settings.EXTRACTOR, "embedding_provider": active_provider(),
            "auth_enabled": bool(settings.API_KEY)}


@router.get("/stats", dependencies=[Depends(require_api_key)], summary="Dashboard / evaluation metrics")
def stats(db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    finished = sum(by_status.get(k, 0) for k in ("completed", "needs_review", "failed"))
    ok = by_status.get("completed", 0) + by_status.get("needs_review", 0)
    times = [t for (t,) in db.execute(select(Document.processing_ms).where(Document.processing_ms.is_not(None)))]
    arr = np.asarray(times) if times else None
    per_type = {ft: {"documents": n, "avg_ms": round(float(avg or 0))} for ft, n, avg in
                db.execute(select(Document.file_type, func.count(), func.avg(Document.processing_ms)).group_by(Document.file_type))}
    top_issues = db.execute(select(ValidationIssue.code, func.count()).group_by(ValidationIssue.code).order_by(func.count().desc()).limit(10)).all()
    return {
        "documents": {"total": sum(by_status.values()), "by_status": by_status},
        "success_rate": round(ok / finished, 4) if finished else None,
        "failure_rate": round(by_status.get("failed", 0) / finished, 4) if finished else None,
        "processing_ms": None if arr is None else {"avg": round(float(arr.mean())), "p50": round(float(np.percentile(arr, 50))), "p95": round(float(np.percentile(arr, 95))), "max": int(arr.max())},
        "by_file_type": per_type,
        "invoices": {"total": db.scalar(select(func.count()).select_from(Invoice)),
                     "needs_review": db.scalar(select(func.count()).select_from(Invoice).where(Invoice.needs_review == True))},  # noqa: E712
        "manual_corrections": db.scalar(select(func.count()).select_from(Correction)),
        "top_issues": [{"code": c, "count": n} for c, n in top_issues],
        "queue": job_queue.stats(),
    }


@router.get("/reconciliations", dependencies=[Depends(require_api_key)], summary="Cross-document verification results (PDF-PDF, PDF-Excel)")
def list_reconciliations(status: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Reconciliation).order_by(Reconciliation.id.desc()).limit(500)
    if status:
        stmt = stmt.where(Reconciliation.status == status)
    out = []
    for r in db.scalars(stmt):
        a, b = db.get(Invoice, r.invoice_a_id), db.get(Invoice, r.invoice_b_id)
        da, dbb = db.get(Document, r.document_a_id), db.get(Document, r.document_b_id)
        if not (a and b and da and dbb):
            continue
        out.append({"id": r.id, "kind": r.kind, "status": r.status, "invoice_number": a.invoice_number, "differences": r.differences,
                    "a": {"invoice_id": a.id, "document_id": da.id, "filename": da.filename, "total": a.total},
                    "b": {"invoice_id": b.id, "document_id": dbb.id, "filename": dbb.filename, "total": b.total}})
    return {"total": len(out), "results": out}


@router.post("/reconciliations/rebuild", dependencies=[Depends(require_api_key)], summary="Recompute duplicates and cross-checks for all invoices")
def rebuild(db: Session = Depends(get_db)):
    db.execute(delete(Reconciliation))
    db.execute(delete(ValidationIssue).where(ValidationIssue.code.in_(("DUPLICATE_INVOICE", "CROSS_MISMATCH"))))
    db.flush()
    touched: set[str] = set()
    for inv in db.scalars(select(Invoice).order_by(Invoice.id)).all():
        touched |= reconciliation.reconcile_invoice(db, inv)
        touched.add(inv.document_id)
    reconciliation.recompute_review_flags(db, touched)
    return {"documents_updated": len(touched), "pairs": db.scalar(select(func.count()).select_from(Reconciliation))}
