"""Split a long multi-page document into per-invoice segments (a 1000-page PDF holds many invoices)."""
from __future__ import annotations

from dataclasses import dataclass

from app.config import settings
from app.services.rules_extractor import find_invoice_number
from app.utils.text import normalize_key


@dataclass
class Segment:
    page_start: int
    page_end: int
    text: str


def segment_pages(pages: list[tuple[int, str]]) -> list[Segment]:
    segments: list[dict] = []
    current_key: str | None = None
    for num, text in pages:
        if not text.strip():
            continue
        number, _ = find_invoice_number(text)
        key = normalize_key(number)
        starts_new = bool(segments) and key is not None and key != current_key
        if not segments or starts_new:
            segments.append({"start": num, "end": num, "parts": [text]})
            current_key = key
        else:
            segments[-1]["end"] = num
            segments[-1]["parts"].append(text)
            current_key = current_key or key
    return [Segment(s["start"], s["end"], "\n".join(s["parts"])) for s in segments]


def clip_for_llm(text: str) -> tuple[str, bool]:
    """Keep head + tail (header details and totals live at the edges) when a segment is huge."""
    limit = settings.LLM_MAX_CHARS
    if len(text) <= limit:
        return text, False
    head = int(limit * 0.6)
    return text[:head] + "\n...[middle of document omitted]...\n" + text[-(limit - head):], True
