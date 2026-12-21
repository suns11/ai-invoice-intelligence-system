import hashlib
import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Document, Job, ProcessingEvent, ValidationIssue
from app.security import require_api_key
from app.services import repository, search as search_service
from app.services.file_checks import ALLOWED_EXTENSIONS, file_type_for
from app.services.pipeline import upload_path
from app.services.queue import job_queue
from app.services.reconciliation import recompute_review_flags
from app.services.serializers import document_summaries, invoice_out, issue_out

router = APIRouter(prefix="/documents", tags=["Documents"], dependencies=[Depends(require_api_key)])


def _filters(status: str | None, needs_review: bool | None, file_type: str | None, supplier: str | None, customer: str | None,
             invoice_number: str | None, date_from: str | None, date_to: str | None, min_total: float | None, max_total: float | None) -> dict:
    return dict(status=status, needs_review=needs_review, file_type=file_type, supplier=supplier, customer=customer,
                invoice_number=invoice_number, date_from=date_from, date_to=date_to, min_total=min_total, max_total=max_total)


# --------------------------------------------------------------------------- upload
async def _save_stream(file: UploadFile, dest) -> tuple[int, str]:
    size, sha = 0, hashlib.sha256()
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > settings.max_upload_bytes:
                raise ValueError(f"File is larger than the {settings.MAX_UPLOAD_MB} MB limit")
            sha.update(chunk)
            out.write(chunk)
    return size, sha.hexdigest()


@router.post("/upload", summary="Upload one or many documents (processed in the background)")
@router.post("/upload-multiple", include_in_schema=False)
async def upload_documents(files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    if not files:
        raise HTTPException(400, "No files selected")
    if len(files) > settings.MAX_FILES_PER_REQUEST:
        raise HTTPException(413, f"At most {settings.MAX_FILES_PER_REQUEST} files per request")
    results, to_queue = [], []
    for file in files:
        name = os.path.basename((file.filename or "uploaded_file").replace("\\", "/"))[:255] or "uploaded_file"
        ext = os.path.splitext(name)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            results.append({"filename": name, "accepted": False, "error": f"Unsupported file format '{ext or 'none'}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"})
            await file.close()
            continue
        doc_id = str(uuid.uuid4())
        dest = upload_path(doc_id, ext)
        try:
            size, sha = await _save_stream(file, dest)
        except ValueError as e:
            dest.unlink(missing_ok=True)
            results.append({"filename": name, "accepted": False, "error": str(e)})
            continue
        except Exception:
            dest.unlink(missing_ok=True)
            results.append({"filename": name, "accepted": False, "error": "File upload failed"})
            continue
        finally:
            await file.close()
        dup = db.scalar(select(Document.id).where(Document.sha256 == sha, Document.status != "failed").limit(1))
        db.add(Document(id=doc_id, filename=name, file_type=file_type_for(ext), extension=ext, size_bytes=size, sha256=sha, status="queued", stage="queued", progress=0))
        db.add(ProcessingEvent(document_id=doc_id, stage="upload", status="ok", message=f"Received {size} bytes"))
        to_queue.append(doc_id)
        results.append({"filename": name, "accepted": True, "document_id": doc_id, "status": "queued",
                        "status_url": f"/documents/{doc_id}/status", "identical_file_already_uploaded": dup})
    db.commit()  # the worker must see the rows
    for doc_id in to_queue:
        job_queue.enqueue(doc_id)
    body = {"total": len(files), "accepted": len(to_queue), "rejected": len(files) - len(to_queue), "results": results}
    return JSONResponse(body, status_code=202 if to_queue else 400)


# ---------------------------------------------------------------------------- list / search
@router.get("", summary="List documents with filters")
def list_documents(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
    status: str | None = None, needs_review: bool | None = None, file_type: str | None = None,
    supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
    date_from: str | None = None, date_to: str | None = None, min_total: float | None = None, max_total: float | None = None,
    q: str | None = Query(None, description="Quick filter on filename"), db: Session = Depends(get_db),
):
    f = _filters(status, needs_review, file_type, supplier, customer, invoice_number, date_from, date_to, min_total, max_total)
    stmt = search_service.apply_filters(select(Document), f)
    if q:
        stmt = stmt.where(Document.filename.ilike(search_service._like(q), escape="\\"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(stmt.order_by(Document.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "items": document_summaries(db, list(docs))}


@router.get("/search", summary="Keyword, semantic or hybrid search")
def search_documents(
    q: str = Query(..., min_length=1, max_length=300), mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
    limit: int = Query(20, ge=1, le=100),
    status: str | None = None, needs_review: bool | None = None, file_type: str | None = None,
    supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
    date_from: str | None = None, date_to: str | None = None, min_total: float | None = None, max_total: float | None = None,
    db: Session = Depends(get_db),
):
    f = _filters(status, needs_review, file_type, supplier, customer, invoice_number, date_from, date_to, min_total, max_total)
    hits = search_service.search(db, q, mode, f, limit)
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_([h["document_id"] for h in hits])))} if hits else {}
    summaries = {s["id"]: s for s in document_summaries(db, list(docs.values()))}
    results = [{**h, "document": summaries[h["document_id"]]} for h in hits if h["document_id"] in summaries]
    return {"query": q, "mode": mode, "total": len(results), "results": results}


@router.post("/reprocess-failed", summary="Re-queue every failed document")
def reprocess_all_failed(db: Session = Depends(get_db)):
    ids = list(db.scalars(select(Document.id).where((Document.status == "failed") | (Document.extraction_mode == "rules_fallback"))))
    queued = []
    for doc_id in ids:
        if upload_path(doc_id, db.get(Document, doc_id).extension).exists():
            _reset_for_reprocess(db, doc_id)
            queued.append(doc_id)
    db.commit()
    for doc_id in queued:
        job_queue.enqueue(doc_id)
    return {"requeued": len(queued), "document_ids": queued, "skipped_missing_file": len(ids) - len(queued)}


# ----------------------------------------------------------------------------- one document
def _get_or_404(db: Session, doc_id: str) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    return doc


def _reset_for_reprocess(db: Session, doc_id: str) -> None:
    doc = db.get(Document, doc_id)
    touched = repository.purge_document_results(db, doc)
    doc.status, doc.stage, doc.progress, doc.error, doc.needs_review = "queued", "queued", 0, None, False
    db.add(ProcessingEvent(document_id=doc_id, stage="reprocess", status="ok", message="Re-queued for processing"))
    db.flush()
    recompute_review_flags(db, touched)


@router.get("/{document_id}/status", summary="Lightweight processing status (poll this)")
def document_status(document_id: str, db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    return {"document_id": d.id, "filename": d.filename, "status": d.status, "stage": d.stage, "progress": d.progress,
            "error": d.error, "needs_review": d.needs_review, "processing_ms": d.processing_ms,
            "created_at": d.created_at.isoformat() if d.created_at else None}


@router.get("/{document_id}", summary="Extracted results, validation issues and metadata")
def get_document(document_id: str, db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    issues_by_inv: dict[int | None, list[ValidationIssue]] = {}
    for i in db.scalars(select(ValidationIssue).where(ValidationIssue.document_id == d.id).order_by(ValidationIssue.id)):
        issues_by_inv.setdefault(i.invoice_id, []).append(i)
    summary = document_summaries(db, [d])[0]
    return {**summary, "sha256": d.sha256, "extension": d.extension,
            "invoices": [invoice_out(inv, issues_by_inv.get(inv.id, [])) for inv in d.invoices],
            "document_issues": [issue_out(i) for i in issues_by_inv.get(None, [])]}


@router.get("/{document_id}/text", summary="Extracted raw text (paged)")
def get_text(document_id: str, offset: int = Query(0, ge=0), limit: int = Query(20000, ge=1, le=200000), db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    text = d.extracted_text or ""
    return {"document_id": d.id, "total_chars": len(text), "offset": offset, "text": text[offset:offset + limit]}


@router.get("/{document_id}/events", summary="Processing history")
def get_events(document_id: str, db: Session = Depends(get_db)):
    _get_or_404(db, document_id)
    rows = db.scalars(select(ProcessingEvent).where(ProcessingEvent.document_id == document_id).order_by(ProcessingEvent.id))
    return [{"id": e.id, "stage": e.stage, "status": e.status, "message": e.message, "duration_ms": e.duration_ms,
             "created_at": e.created_at.isoformat()} for e in rows]


@router.get("/{document_id}/file", summary="Download the original file")
def download_file(document_id: str, db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    path = upload_path(d.id, d.extension)
    if not path.exists():
        raise HTTPException(404, "Original file not found")
    is_preview = d.filename.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"))
    if is_preview:
        return FileResponse(path, headers={"Content-Disposition": f'inline; filename="{d.filename}"'})
    return FileResponse(path, filename=d.filename)


@router.post("/{document_id}/reprocess", summary="Reprocess a failed (or any, with force=true) document")
def reprocess(document_id: str, force: bool = False, db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    if d.status in ("queued", "processing"):
        raise HTTPException(409, "Document is already being processed")
    if d.status != "failed" and d.extraction_mode != "rules_fallback" and not force:
        raise HTTPException(400, "Only failed documents can be reprocessed (use force=true to override; manual corrections will be lost)")
    if not upload_path(d.id, d.extension).exists():
        raise HTTPException(404, "Original uploaded file not found")
    _reset_for_reprocess(db, document_id)
    db.commit()
    job_queue.enqueue(document_id)
    return {"document_id": document_id, "status": "queued", "status_url": f"/documents/{document_id}/status"}


@router.delete("/{document_id}", summary="Delete a document and all derived data")
def delete_document(document_id: str, db: Session = Depends(get_db)):
    d = _get_or_404(db, document_id)
    if d.status == "processing":
        raise HTTPException(409, "Document is being processed")
    from app.services.reconciliation import clear_links
    touched = clear_links(db, [i.id for i in d.invoices])
    path = upload_path(d.id, d.extension)
    db.execute(delete(Job).where(Job.document_id == d.id))
    db.delete(d)
    db.flush()
    recompute_review_flags(db, touched)
    path.unlink(missing_ok=True)
    return {"deleted": document_id}
