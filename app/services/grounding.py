"""Anti-hallucination guard: every value returned by the LLM must be traceable to the source text."""
from __future__ import annotations

import re

from app.schemas.invoice import InvoiceData, NUMERIC_FIELDS
from app.utils.text import money_variants, normalize_key, normalize_text


def _contains_number(text: str, value: float) -> bool:
    for v in money_variants(value):
        if re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d]|[.,]\d)", text):
            return True
    return False


def _name_in_text(name: str, text_norm: str) -> bool:
    tokens = [t for t in normalize_text(name).split() if len(t) > 1]
    if not tokens:
        return False
    hit = sum(1 for t in tokens if t in text_norm)
    return hit / len(tokens) >= 0.7


def ground_invoice(inv: InvoiceData, text: str) -> InvoiceData:
    """Null-out (and note) anything that is not present in the document text; lower confidence of weak matches."""
    text_key = normalize_key(text) or ""
    text_norm = normalize_text(text)

    def drop(field: str, reason: str):
        setattr(inv, field, None)
        inv.field_confidence.pop(field, None)
        inv.notes.append(f"'{field}' removed: {reason}")

    if inv.invoice_number:
        k = normalize_key(inv.invoice_number)
        if not k or k not in text_key:
            drop("invoice_number", "value not found in document text")
    for f in ("supplier_name", "customer_name"):
        v = getattr(inv, f)
        if v and not _name_in_text(v, text_norm):
            drop(f, "name not found in document text")
    for f in NUMERIC_FIELDS:
        v = getattr(inv, f)
        if v is not None and not _contains_number(text, v):
            drop(f, "amount not found in document text (possibly calculated, not read)")
    kept = []
    for it in inv.line_items:
        if it.amount is not None and not _contains_number(text, it.amount):
            inv.notes.append(f"line item '{(it.description or '')[:40]}' amount {it.amount} not found in text - item dropped")
            continue
        kept.append(it)
    inv.line_items = kept
    if inv.invoice_date:
        year = inv.invoice_date[:4]
        if year not in text:
            drop("invoice_date", "year not found in document text")
    if inv.currency:
        c = inv.currency.upper()
        sym_ok = any(s in text for s in "$€£৳₹") or re.search(r"\b(Tk|Rs)\b", text)
        if not re.search(rf"\b{c}\b", text) and not sym_ok:
            inv.field_confidence["currency"] = min(inv.field_confidence.get("currency", 0.5), 0.3)
    inv.compute_missing()
    return inv
