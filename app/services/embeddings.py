"""Task 5 - semantic search vectors.

Providers
- gemini : real semantic embeddings (needs GEMINI_API_KEY, EMBEDDING_PROVIDER=gemini)
- local  : offline hashing vectoriser (word + character n-grams). Works without any API, gives fuzzy/typo-tolerant
           matching, but it is NOT a true semantic model. Use gemini (or pgvector + a real model) in production.
"""
from __future__ import annotations

import hashlib
import re

import numpy as np

from app.config import settings

LOCAL_DIM = 512


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.casefold())
    feats = list(words)
    feats += [f"{a}_{b}" for a, b in zip(words, words[1:])]
    for w in words:
        if len(w) >= 4:
            feats += [f"#{w[i:i + 3]}" for i in range(len(w) - 2)]
    return feats


def _local_embed(text: str) -> list[float]:
    vec = np.zeros(LOCAL_DIM, dtype=np.float32)
    for tok in _tokens(text):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % LOCAL_DIM] += 1.0 if (h >> 20) & 1 else -1.0
    norm = np.linalg.norm(vec)
    return (vec / norm).tolist() if norm else vec.tolist()


def _gemini_embed(texts: list[str]) -> list[list[float]]:
    from app.services.llm_extractor import _client
    out: list[list[float]] = []
    for i in range(0, len(texts), 50):
        resp = _client().models.embed_content(model=settings.GEMINI_EMBEDDING_MODEL, contents=texts[i:i + 50])
        for e in resp.embeddings:
            v = np.asarray(e.values, dtype=np.float32)
            n = np.linalg.norm(v)
            out.append((v / n if n else v).tolist())
    return out


def active_provider() -> str:
    if settings.EMBEDDING_PROVIDER == "gemini" and settings.GEMINI_API_KEY:
        return "gemini"
    return "local"


def embed_texts(texts: list[str]) -> tuple[str, list[list[float]]]:
    provider = active_provider()
    if provider == "gemini":
        try:
            return "gemini", _gemini_embed(texts)
        except Exception:
            pass  # fall back so indexing never blocks document processing
    return "local", [_local_embed(t) for t in texts]


def embed_query(text: str, provider: str) -> list[float]:
    if provider == "gemini":
        try:
            return _gemini_embed([text])[0]
        except Exception:
            return _local_embed(text)
    return _local_embed(text)


def chunk_text(text: str, size: int | None = None, limit: int | None = None) -> list[str]:
    size, limit = size or settings.CHUNK_CHARS, limit or settings.MAX_CHUNKS_PER_DOC
    text = re.sub(r"[ \t]+", " ", text)
    chunks, buf = [], ""
    for line in text.splitlines():
        if len(buf) + len(line) + 1 > size and buf:
            chunks.append(buf.strip())
            buf = ""
        buf += line + "\n"
    if buf.strip():
        chunks.append(buf.strip())
    if len(chunks) > limit:  # evenly sample very long documents instead of truncating the tail
        step = len(chunks) / limit
        chunks = [chunks[int(i * step)] for i in range(limit)]
    return chunks
