"""Chooses between the rules extractor and the LLM for one segment and applies the anti-hallucination guard."""
from __future__ import annotations

from app.config import settings
from app.schemas.invoice import InvoiceData
from app.services.grounding import ground_invoice
from app.services.llm_extractor import LLMError, extract_with_llm, llm_available
from app.services.rules_extractor import extract_invoice_rules, is_confident
from app.services.segmentation import clip_for_llm


def _merge(primary: InvoiceData, fallback: InvoiceData) -> InvoiceData:
    """Merge confidently labelled raw-text values into the LLM result."""
    fields = (
        "invoice_number", "invoice_date", "due_date",
        "supplier_name", "customer_name", "currency",
        "subtotal", "tax", "shipping", "discount",
        "other_charges", "total",
    )

    amount_fields = {
        "subtotal", "tax", "shipping", "discount",
        "other_charges", "total",
    }

    for field in fields:
        rule_value = getattr(fallback, field, None)
        llm_value = getattr(primary, field, None)
        confidence = fallback.field_confidence.get(field, 0)

        if rule_value is None or confidence < 0.85:
            continue

        # Prefer an explicitly labelled raw-text amount over an LLM zero
        # when the rule extractor found a non-zero printed amount.
        if field in amount_fields:
            # Explicitly labelled printed amounts are the source of truth.
            # Never let a model-generated number replace a value read from the document.
            setattr(primary, field, rule_value)
            primary.field_confidence[field] = confidence
        elif llm_value is None:
            setattr(primary, field, rule_value)
            primary.field_confidence[field] = confidence

    if not primary.line_items and fallback.line_items:
        primary.line_items = fallback.line_items
        primary.field_confidence["line_items"] = fallback.field_confidence.get("line_items", 0.7)

    primary.compute_missing()
    return primary


def extract_segment(text: str) -> tuple[InvoiceData, str]:
    """Returns (invoice, source) where source is rules | llm | rules_fallback."""
    mode = settings.EXTRACTOR
    rules = extract_invoice_rules(text)

    if mode == "rules":
        return rules, "rules"
    if not llm_available():
        if mode == "llm":
            rules.notes.append("LLM is not configured (GEMINI_API_KEY missing) - rule-based extraction was used")
            return rules, "rules_fallback"
        return rules, "rules"               # auto mode without a key = offline mode
    if mode == "auto" and is_confident(rules):
        return rules, "rules"               # fast path: labelled fields found and the maths adds up

    clipped, was_clipped = clip_for_llm(text)
    try:
        inv = extract_with_llm(clipped)
    except LLMError as e:
        rules.notes.append(str(e) + " - rule-based extraction was used")
        return rules, "rules_fallback"
    if was_clipped:
        inv.notes.append("Very long document: only the beginning and end were sent to the AI")
    inv = ground_invoice(inv, text)
    return _merge(inv, rules), "llm"
