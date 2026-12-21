"""Task 3 - validation rules. Pure functions: easy to unit-test, no database access."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from app.config import settings
from app.utils.text import is_valid_iso_date

KNOWN_CURRENCIES = {
    "USD", "EUR", "GBP", "BDT", "INR", "CAD", "AUD", "JPY", "CNY", "AED", "SGD", "CHF", "SAR", "PKR", "MYR", "THB",
    "NZD", "SEK", "NOK", "DKK", "HKD", "KRW", "ZAR", "BRL", "MXN", "TRY", "RUB", "PLN", "CZK", "IDR", "PHP", "VND", "LKR", "NPR",
}
REQUIRED_ERROR = ["invoice_number", "invoice_date", "supplier_name", "total"]
REQUIRED_WARN = ["customer_name", "currency", "subtotal", "tax"]
MONEY_FIELDS = ["subtotal", "tax", "shipping", "discount", "other_charges", "total"]
REVIEW_WARNING_CODES = {"LOW_CONFIDENCE"}   # warnings that still force a human look
TOLERANCE = 0.02


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def validate_invoice(inv: dict, today: date | None = None) -> list[dict]:
    today = today or date.today()
    issues: list[dict] = []

    def add(code, severity, field, message, **details):
        issues.append({"code": code, "severity": severity, "field": field, "message": message, "details": details})

    # 1. missing fields ------------------------------------------------------
    for f in REQUIRED_ERROR:
        if inv.get(f) in (None, ""):
            add("MISSING_FIELD", "error", f, f"Required field '{f}' is missing")
    for f in REQUIRED_WARN:
        if inv.get(f) in (None, ""):
            add("MISSING_FIELD", "warning", f, f"Field '{f}' was not found in the document")
    items = inv.get("line_items") or []
    if not items:
        add("MISSING_LINE_ITEMS", "warning", "line_items", "No line items were extracted")

    # 2. numeric sanity --------------------------------------------------------
    for f in MONEY_FIELDS:
        v = inv.get(f)
        if v is None:
            continue
        if _num(v) is None or math.isnan(v) or math.isinf(v):
            add("INVALID_NUMBER", "error", f, f"'{f}' is not a valid number: {v!r}")
        elif v < 0:
            add("NEGATIVE_AMOUNT", "error", f, f"'{f}' is negative ({v})")
        elif v > 1e12:
            add("INVALID_NUMBER", "error", f, f"'{f}' is unrealistically large ({v})")
    if _num(inv.get("total")) == 0:
        add("ZERO_TOTAL", "warning", "total", "Invoice total is zero")
    for i, it in enumerate(items):
        for k in ("quantity", "unit_price", "amount"):
            v = it.get(k)
            if v is not None and (_num(v) is None or v < 0):
                add("NEGATIVE_AMOUNT", "error", "line_items", f"Line {i + 1}: '{k}' is invalid ({v})", line=i + 1)

    # 3. dates ---------------------------------------------------------------
    for f in ("invoice_date", "due_date"):
        v = inv.get(f)
        if v and not is_valid_iso_date(v):
            add("INVALID_DATE", "error", f, f"'{f}' is not a valid date: {v!r}")
    if is_valid_iso_date(inv.get("invoice_date")):
        d = datetime.strptime(inv["invoice_date"], "%Y-%m-%d").date()
        if d > today + timedelta(days=1):
            add("FUTURE_DATE", "warning", "invoice_date", f"Invoice date {d} is in the future")
        if d.year < 1990:
            add("INVALID_DATE", "warning", "invoice_date", f"Invoice date {d} looks too old")
        if is_valid_iso_date(inv.get("due_date")) and datetime.strptime(inv["due_date"], "%Y-%m-%d").date() < d:
            add("DUE_BEFORE_INVOICE", "warning", "due_date", "Due date is before the invoice date")

    # 4. currency --------------------------------------------------------------
    cur = inv.get("currency")
    if cur and cur.upper() not in KNOWN_CURRENCIES:
        add("UNKNOWN_CURRENCY", "warning", "currency", f"Currency '{cur}' is not a recognised ISO code")

    # 5. line items arithmetic ------------------------------------------------
    amounts = []
    for i, it in enumerate(items):
        q, p, a = _num(it.get("quantity")), _num(it.get("unit_price")), _num(it.get("amount"))
        if a is not None:
            amounts.append(a)
        if q is not None and p is not None and a is not None:
            expected = round(q * p, 2)
            if abs(expected - a) > max(TOLERANCE, 0.0005 * abs(a)):
                add("LINE_ITEM_MATH", "error", "line_items",
                    f"Line {i + 1}: {q:g} × {p:.2f} = {expected:.2f}, but amount is {a:.2f}",
                    line=i + 1, expected=expected, found=a)

    subtotal, tax, total = _num(inv.get("subtotal")), _num(inv.get("tax")), _num(inv.get("total"))
    lines_sum = round(sum(amounts), 2) if amounts else None
    if lines_sum is not None and subtotal is not None and abs(lines_sum - subtotal) > TOLERANCE:
        add("LINES_SUBTOTAL_MISMATCH", "error", "subtotal",
            f"Line items add up to {lines_sum:.2f} but subtotal is {subtotal:.2f}", expected=lines_sum, found=subtotal)
    elif lines_sum is not None and subtotal is None and total is not None:
        expected_total = round(lines_sum + (tax or 0), 2)
        if abs(expected_total - total) > TOLERANCE:
            add("LINES_TOTAL_MISMATCH", "error", "total",
                f"Line items (+ tax) give {expected_total:.2f} but total is {total:.2f}", expected=expected_total, found=total)

    # 6. subtotal + tax + shipping = total ---------------------------------------
    shipping = _num(inv.get("shipping")) or 0.0
    discount = _num(inv.get("discount")) or 0.0
    other_charges = _num(inv.get("other_charges")) or 0.0
    if subtotal is not None and tax is not None and total is not None:
        expected = round(subtotal + tax + shipping + other_charges - discount, 2)
        if abs(expected - total) > TOLERANCE:
            add("TOTAL_MISMATCH", "error", "total",
                f"Subtotal {subtotal:.2f} + tax {tax:.2f} + shipping {shipping:.2f} + other charges {other_charges:.2f} - discount {discount:.2f} = {expected:.2f}, but total is {total:.2f}", expected=expected, found=total)
    elif subtotal is not None and total is not None and tax is None and abs(subtotal + shipping + other_charges - discount - total) > TOLERANCE:
        expected_without_tax = round(subtotal + shipping + other_charges - discount, 2)
        add("TAX_NOT_FOUND", "warning", "tax",
            f"Total ({total:.2f}) differs from subtotal plus shipping and other charges minus discount ({expected_without_tax:.2f}) but no tax amount was found",
            difference=round(total - expected_without_tax, 2))
    if subtotal and tax is not None and subtotal > 0 and tax > subtotal:
        add("TAX_TOO_HIGH", "warning", "tax", "Tax is larger than the subtotal")

    # 7. extraction confidence --------------------------------------------------
    for f, c in (inv.get("field_confidence") or {}).items():
        if inv.get(f) not in (None, "", []) and c < settings.LOW_CONFIDENCE:
            add("LOW_CONFIDENCE", "warning", f, f"Low confidence ({c:.0%}) for '{f}' - please verify", confidence=c)
    return issues


def requires_review(issues: list[dict], review_status: str = "pending") -> bool:
    """A record needs manual review when it has an unresolved error (or a review-forcing warning)."""
    if review_status == "approved":
        return False
    return any(i["severity"] == "error" or i["code"] in REVIEW_WARNING_CODES for i in issues)
