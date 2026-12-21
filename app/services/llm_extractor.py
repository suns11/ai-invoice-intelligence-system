"""Task 2 - LLM extraction through Gemini (provider can be swapped by re-implementing call_llm)."""
from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from pathlib import Path

from app.config import settings
from app.schemas.invoice import InvoiceData, LineItem
from app.utils.text import normalize_date

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "invoice_extraction.md"


class LLMError(RuntimeError):
    pass


def llm_available() -> bool:
    return bool(settings.GEMINI_API_KEY)


@lru_cache(maxsize=1)
def _client():
    from google import genai
    return genai.Client(api_key=settings.GEMINI_API_KEY)


@lru_cache(maxsize=1)
def _prompt_template() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


_NULLABLE = lambda t: {"type": [t, "null"]}  # noqa: E731
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "invoice_number": _NULLABLE("string"), "invoice_date": _NULLABLE("string"), "due_date": _NULLABLE("string"),
        "supplier_name": _NULLABLE("string"), "customer_name": _NULLABLE("string"), "currency": _NULLABLE("string"),
        "subtotal": _NULLABLE("number"), "tax": _NULLABLE("number"), "shipping": _NULLABLE("number"),
        "discount": _NULLABLE("number"), "other_charges": _NULLABLE("number"), "total": _NULLABLE("number"),
        "line_items": {"type": "array", "items": {"type": "object", "properties": {
            "description": _NULLABLE("string"), "quantity": _NULLABLE("number"),
            "unit_price": _NULLABLE("number"), "amount": _NULLABLE("number")}}},
        "field_confidence": {"type": "object", "additionalProperties": {"type": "number"}},
        "missing_fields": {"type": "array", "items": {"type": "string"}},
    },
}


def call_llm(prompt: str) -> str:
    """One raw model call. Returns the JSON text."""
    client = _client()
    if hasattr(client, "interactions"):          # same API your original gemini_service.py used
        resp = client.interactions.create(
            model=settings.GEMINI_MODEL, input=prompt,
            response_format={"type": "text", "mime_type": "application/json", "schema": RESPONSE_SCHEMA},
        )
        return resp.output_text
    resp = client.models.generate_content(
        model=settings.GEMINI_MODEL, contents=prompt, config={"response_mime_type": "application/json"},
    )
    return resp.text


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_llm_json(raw: str) -> InvoiceData:
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMError(f"Model returned invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise LLMError("Model JSON is not an object")
    inv = InvoiceData()
    inv.invoice_number = (str(data["invoice_number"]).strip() or None) if data.get("invoice_number") not in (None, "") else None
    supplier = data.get("supplier_name") or data.get("vendor_name")
    inv.supplier_name = str(supplier).strip() if supplier else None
    inv.customer_name = str(data["customer_name"]).strip() if data.get("customer_name") else None
    for f in ("invoice_date", "due_date"):
        v = data.get(f)
        if v:
            iso, amb = normalize_date(str(v))
            setattr(inv, f, iso if iso and not amb else None)
    cur = data.get("currency")
    inv.currency = str(cur).strip().upper()[:3] if cur and re.fullmatch(r"[A-Za-z]{3}", str(cur).strip()) else None
    for f in ("subtotal", "tax", "shipping", "discount", "other_charges", "total"):
        setattr(inv, f, _num(data.get(f)))
    items = []
    for it in data.get("line_items") or []:
        if isinstance(it, dict):
            items.append(LineItem(description=(str(it["description"]).strip() if it.get("description") else None),
                                  quantity=_num(it.get("quantity")), unit_price=_num(it.get("unit_price")), amount=_num(it.get("amount"))))
    inv.line_items = items
    conf = data.get("field_confidence") or {}
    inv.field_confidence = {k: max(0.0, min(1.0, float(v))) for k, v in conf.items() if _num(v) is not None}
    for f in inv.model_fields_set | {"invoice_number", "supplier_name", "customer_name", "currency", "subtotal", "tax", "shipping", "total", "invoice_date"}:
        if getattr(inv, f, None) not in (None, "", []) and f in {"invoice_number", "supplier_name", "customer_name", "currency", "subtotal", "tax", "shipping", "discount", "other_charges", "total", "invoice_date", "due_date"}:
            inv.field_confidence.setdefault(f, 0.75)   # model did not rate it -> moderate confidence
    inv.compute_missing()
    return inv


def extract_with_llm(text: str) -> InvoiceData:
    prompt = _prompt_template().replace("{document_text}", text)
    last: Exception | None = None
    for attempt in range(settings.LLM_RETRIES):
        try:
            inv = parse_llm_json(call_llm(prompt))

            # Recover an explicitly printed shipping charge if the LLM omits it.
            if inv.shipping is None:
                match = re.search(
                    r"(?im)^\s*(?:shipping|delivery|freight|handling|postage|transport)\s*[:\-]?\s*(?:USD\s*)?\$?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*$",
                    text,
                )
                if match:
                    inv.shipping = float(match.group(1).replace(",", ""))
                    inv.field_confidence["shipping"] = 0.99
                    inv.compute_missing()

            return inv
        except Exception as e:  # network, quota, bad JSON ...
            last = e
            time.sleep(min(8, 2 ** attempt))
    raise LLMError(f"AI extraction failed after {settings.LLM_RETRIES} attempts: {last}")
