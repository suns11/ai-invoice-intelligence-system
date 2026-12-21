"""Task 5 - keyword filtering + semantic / hybrid search."""
from __future__ import annotations

import re

import numpy as np
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app.models import Document, Embedding, Invoice
from app.services.embeddings import active_provider, embed_query

MIN_SEMANTIC = {"local": 0.12, "gemini": 0.55}


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"


def apply_filters(stmt, f: dict):
    """f keys: status, needs_review, file_type, supplier, customer, invoice_number, date_from, date_to, min_total, max_total"""
    if f.get("status"):
        stmt = stmt.where(Document.status == f["status"])
    if f.get("needs_review") is not None:
        stmt = stmt.where(Document.needs_review == f["needs_review"])
    if f.get("file_type"):
        stmt = stmt.where(Document.file_type == f["file_type"])
    conds = []
    if f.get("supplier"):
        conds.append(Invoice.supplier_name.ilike(_like(f["supplier"]), escape="\\"))
    if f.get("customer"):
        conds.append(Invoice.customer_name.ilike(_like(f["customer"]), escape="\\"))
    if f.get("invoice_number"):
        conds.append(Invoice.invoice_number.ilike(_like(f["invoice_number"]), escape="\\"))
    if f.get("date_from"):
        conds.append(Invoice.invoice_date >= f["date_from"])
    if f.get("date_to"):
        conds.append(Invoice.invoice_date <= f["date_to"])
    if f.get("min_total") is not None:
        conds.append(Invoice.total >= f["min_total"])
    if f.get("max_total") is not None:
        conds.append(Invoice.total <= f["max_total"])
    if conds:
        stmt = stmt.where(exists().where(and_(Invoice.document_id == Document.id, *conds)))
    return stmt


def _snippet(text: str, terms: list[str], width: int = 160) -> str:
    low = text.casefold()
    for t in terms:
        pos = low.find(t.casefold())
        if pos >= 0:
            start = max(0, pos - width // 2)
            return ("…" if start else "") + re.sub(r"\s+", " ", text[start:start + width]).strip() + "…"
    return re.sub(r"\s+", " ", text[:width]).strip()


def keyword_scores(session: Session, query: str, candidate_ids: set[str] | None) -> dict[str, float]:
    terms = [t for t in re.findall(r"[\w\-./#]+", query) if len(t) >= 2][:8]
    scores: dict[str, float] = {}
    if not terms:
        return scores
    for t in terms:
        like = _like(t)
        buckets = [
            (3.0, select(Document.id).where(Document.filename.ilike(like, escape="\\"))),
            (4.0, select(Invoice.document_id).where(or_(Invoice.invoice_number.ilike(like, escape="\\"),
                                                         Invoice.supplier_name.ilike(like, escape="\\"),
                                                         Invoice.customer_name.ilike(like, escape="\\")))),
            (1.0, select(Document.id).where(Document.extracted_text.ilike(like, escape="\\"))),
        ]
        hit_this_term: dict[str, float] = {}
        for weight, stmt in buckets:
            for did in session.scalars(stmt.distinct()):
                if candidate_ids is None or did in candidate_ids:
                    hit_this_term[did] = max(hit_this_term.get(did, 0), weight)
        for did, w in hit_this_term.items():
            scores[did] = scores.get(did, 0) + w
    top = max(scores.values(), default=1.0)
    return {k: v / (4.0 * len(terms)) if top else 0 for k, v in scores.items()}   # 0..1


def semantic_scores(session: Session, query: str, candidate_ids: set[str] | None, min_score: float | None = None) -> tuple[dict[str, float], dict[str, str]]:
    provider = active_provider()
    qv = np.asarray(embed_query(query, provider), dtype=np.float32)
    threshold = MIN_SEMANTIC[provider] if min_score is None else min_score
    best: dict[str, float] = {}
    best_text: dict[str, str] = {}
    stmt = select(Embedding.document_id, Embedding.text, Embedding.vector).where(Embedding.provider == provider)
    if candidate_ids is not None:
        if not candidate_ids:
            return {}, {}
        stmt = stmt.where(Embedding.document_id.in_(candidate_ids))
    batch_docs, batch_text, batch_vecs = [], [], []

    def flush():
        if not batch_vecs:
            return
        sims = np.asarray(batch_vecs, dtype=np.float32) @ qv
        for d, t, sim in zip(batch_docs, batch_text, sims):
            if sim > best.get(d, -1):
                best[d], best_text[d] = float(sim), t
        batch_docs.clear(); batch_text.clear(); batch_vecs.clear()

    for did, text, vec in session.execute(stmt.execution_options(yield_per=2000)):
        batch_docs.append(did); batch_text.append(text); batch_vecs.append(vec)
        if len(batch_vecs) >= 2000:
            flush()
    flush()
    return {d: s for d, s in best.items() if s >= threshold}, best_text


def search(session: Session, query: str, mode: str, filters: dict, limit: int = 20) -> list[dict]:
    candidate_ids: set[str] | None = None
    if any(v not in (None, "") for v in filters.values()):
        candidate_ids = set(session.scalars(apply_filters(select(Document.id), filters)))
    terms = [t for t in re.findall(r"[\w\-./#]+", query) if len(t) >= 2]

    kw = keyword_scores(session, query, candidate_ids) if mode in ("keyword", "hybrid") else {}
    sem, sem_text = semantic_scores(session, query, candidate_ids) if mode in ("semantic", "hybrid") else ({}, {})

    combined: dict[str, dict] = {}
    for did in set(kw) | set(sem):
        k, s = kw.get(did, 0.0), max(0.0, sem.get(did, 0.0))
        score = k if mode == "keyword" else s if mode == "semantic" else 0.55 * k + 0.45 * s + (0.1 if k and s else 0)
        combined[did] = {"score": round(min(score, 1.0), 4), "keyword_score": round(k, 4), "semantic_score": round(s, 4)}
    ranked = sorted(combined.items(), key=lambda kv: kv[1]["score"], reverse=True)[:limit]
    out = []
    for did, sc in ranked:
        doc = session.get(Document, did)
        if doc is None:
            continue
        text = sem_text.get(did) or doc.extracted_text or ""
        out.append({"document_id": did, **sc, "snippet": _snippet(text, terms)})
    return out
