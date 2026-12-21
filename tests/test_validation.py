"""Task 3: every validation rule."""
from datetime import date

from app.services.validator import requires_review, validate_invoice

GOOD = {"invoice_number": "A-1", "invoice_date": "2026-01-10", "due_date": "2026-02-09", "supplier_name": "Acme Ltd",
        "customer_name": "Bob Co", "currency": "USD", "subtotal": 100.0, "tax": 10.0, "total": 110.0,
        "line_items": [{"description": "x", "quantity": 2, "unit_price": 50.0, "amount": 100.0}], "field_confidence": {}}


def codes(inv, **over):
    return {i["code"] for i in validate_invoice({**inv, **over}, today=date(2026, 6, 1))}


def test_clean_invoice_has_no_issues():
    assert validate_invoice(GOOD, today=date(2026, 6, 1)) == []
    assert not requires_review([])


def test_missing_required_and_optional_fields():
    issues = validate_invoice({**GOOD, "invoice_number": None, "customer_name": None}, today=date(2026, 6, 1))
    by_field = {i["field"]: i["severity"] for i in issues if i["code"] == "MISSING_FIELD"}
    assert by_field == {"invoice_number": "error", "customer_name": "warning"}
    assert requires_review(issues)


def test_optional_missing_alone_does_not_force_review():
    issues = validate_invoice({**GOOD, "customer_name": None, "line_items": []}, today=date(2026, 6, 1))
    assert issues and not requires_review(issues)


def test_total_mismatch():
    assert "TOTAL_MISMATCH" in codes(GOOD, total=120.0)
    assert "TOTAL_MISMATCH" not in codes(GOOD, total=110.01)  # inside rounding tolerance


def test_line_item_math_and_subtotal():
    bad_line = [{"description": "x", "quantity": 2, "unit_price": 50.0, "amount": 90.0}]
    c = codes(GOOD, line_items=bad_line)
    assert {"LINE_ITEM_MATH", "LINES_SUBTOTAL_MISMATCH"} <= c


def test_negative_and_invalid_numbers():
    assert "NEGATIVE_AMOUNT" in codes(GOOD, tax=-5.0)
    assert "INVALID_NUMBER" in codes(GOOD, total=float("nan"))
    assert "ZERO_TOTAL" in codes(GOOD, total=0.0, subtotal=0.0, tax=0.0, line_items=[])


def test_dates():
    assert "INVALID_DATE" in codes(GOOD, invoice_date="2026-13-45")
    assert "FUTURE_DATE" in codes(GOOD, invoice_date="2027-01-01")
    assert "DUE_BEFORE_INVOICE" in codes(GOOD, due_date="2025-12-01")


def test_currency_and_tax():
    assert "UNKNOWN_CURRENCY" in codes(GOOD, currency="ZZZ")
    assert "TAX_TOO_HIGH" in codes(GOOD, tax=500.0, total=600.0)
    assert "TAX_NOT_FOUND" in codes(GOOD, tax=None, total=120.0)


def test_low_confidence_forces_review():
    issues = validate_invoice({**GOOD, "field_confidence": {"total": 0.3}}, today=date(2026, 6, 1))
    assert [i["code"] for i in issues] == ["LOW_CONFIDENCE"] and requires_review(issues)


def test_approved_status_clears_review():
    issues = validate_invoice({**GOOD, "total": 999.0}, today=date(2026, 6, 1))
    assert requires_review(issues, "pending") and not requires_review(issues, "approved")



def test_shipping_discount_and_other_charges_reconcile_without_changing_printed_values():
    inv = {**GOOD, "subtotal": 197.0, "tax": 15.76, "shipping": 7.0,
           "discount": 0.0, "other_charges": 0.0, "total": 219.76}
    assert "TOTAL_MISMATCH" not in codes(inv)
    assert "TOTAL_MISMATCH" in codes({**inv, "shipping": 0.0})


def test_no_invoice_detected_warning_does_not_require_invoice_review():
    issue = [{"code": "NO_INVOICE_DETECTED", "severity": "warning"}]
    assert not requires_review(issue)
