"""Regression tests for bugs found while running the real sample files end-to-end."""
import pandas as pd

from app.services.document_processor import extract_content
from app.services.rules_extractor import extract_invoice_rules
from app.services.tabular import parse_spreadsheet_invoices

RECEIPT = """CEDAR & PINE HARDWARE
123 Main Street, Anytown, USA
(555) 012-3456
Receipt #: 0419   Reg. 03
06/03/2026   2:14 PM
Cashier: 12
PAINT ROLLER KIT   $14.99
PAINTER'S TAPE 2 @ $5.49   $10.98
DROP CLOTH 9x12   $8.99
SUBTOTAL   $34.96
SALES TAX 7%   $2.45
TOTAL   $40.00
VISA CREDIT   **** 4821
"""


def test_receipt_without_table_header_gets_line_items():
    inv = extract_invoice_rules(RECEIPT)
    assert [li.amount for li in inv.line_items] == [14.99, 10.98, 8.99]
    tape = inv.line_items[1]
    assert (tape.description, tape.quantity, tape.unit_price) == ("PAINTER'S TAPE", 2.0, 5.49)


def test_size_like_9x12_is_not_read_as_quantity_times_price():
    inv = extract_invoice_rules(RECEIPT)
    cloth = inv.line_items[2]
    assert cloth.description == "DROP CLOTH 9x12" and cloth.quantity is None and cloth.unit_price is None


def test_receipt_printed_total_is_kept_and_mismatch_is_left_for_validation():
    inv = extract_invoice_rules(RECEIPT)
    assert (inv.subtotal, inv.tax, inv.total) == (34.96, 2.45, 40.0)   # printed values, never "corrected"


def test_uppercase_business_header_is_not_low_confidence():
    inv = extract_invoice_rules(RECEIPT)
    assert inv.supplier_name == "CEDAR & PINE HARDWARE"
    assert inv.field_confidence["supplier_name"] >= 0.6


def _two_sheet_workbook():
    headers = pd.DataFrame([
        ["Invoice Number", "Invoice Date", "Supplier", "Customer", "Subtotal", "Tax", "Total", "Currency"],
        ["INV-1", "2026-12-01", "ABC Ltd", "Shams", 1200, 180, 1380, "BDT"],
        ["INV-2", "2026-12-03", "Office Mart", "Shams", 2500, 375, 2875, "BDT"],
    ])
    lines = pd.DataFrame([
        ["Invoice Number", "Description", "Quantity", "Unit Price", "Line Total"],
        ["INV-1", "Paper", 5, 200, 1000],
        ["INV-1", "Pens", 2, 100, 200],
        ["INV-2", "Ink", 2, 1000, 2000],
        ["INV-2", "Stapler", 5, 100, 500],
    ])
    return [("Invoices", headers), ("Line Items", lines)]


def test_line_item_sheet_is_attached_to_header_invoices_not_reported_as_extra_invoices():
    invoices, rest = parse_spreadsheet_invoices(_two_sheet_workbook())
    assert [i.invoice_number for i in invoices] == ["INV-1", "INV-2"] and rest == []
    assert [len(i.line_items) for i in invoices] == [2, 2]
    assert all(i.supplier_name and i.total for i in invoices)
    assert all("line_items" not in i.missing_fields for i in invoices)


def test_lines_without_a_header_row_are_kept_so_validation_can_flag_them():
    headers, lines = _two_sheet_workbook()
    lines[1].drop(lines[1].index[3:], inplace=True)          # INV-2 lines removed from the line sheet
    extra = pd.DataFrame([["INV-9", "Orphan", 1, 5, 5]], columns=lines[1].columns)
    lines = ("Line Items", pd.concat([lines[1], extra], ignore_index=True))
    invoices, _ = parse_spreadsheet_invoices([headers, lines])
    assert "INV-9" in [i.invoice_number for i in invoices]


def test_real_sample_workbook_is_three_invoices():
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "samples" / "invoices_two_sheets.xlsx"
    if not path.exists():
        return
    invoices, _ = parse_spreadsheet_invoices(extract_content(path).sheets)
    assert len(invoices) == 3 and all(len(i.line_items) == 2 for i in invoices)


def test_pipeline_end_to_end_two_sheet_workbook(tmp):
    """The pipeline itself (not just the parser) must merge the sheets."""
    from app.services.document_processor import extract_content
    from app.services.pipeline import _extract_all
    path = tmp / "wb.xlsx"
    with pd.ExcelWriter(path) as xw:
        for name, df in _two_sheet_workbook():
            df.to_excel(xw, sheet_name=name, header=False, index=False)
    found = _extract_all(extract_content(path), "doc-test")
    assert [i.invoice_number for i, *_ in found] == ["INV-1", "INV-2"]
    assert all(len(i.line_items) == 2 for i, *_ in found)


def test_line_item_named_like_a_summary_row_stays_a_line_item():
    text = """Maple Leaf Packaging Ltd
Invoice Number   BL-1
Invoice Date:   July 23, 2026   Billed To:
Description   Qty   Unit Price   Amount
Printer toner   10   130.85   1,308.50
Delivery charge   3   180.65   541.95
Discount coupon   2   10.00   20.00
USB-C cable   18   225.31   4,055.58
Subtotal   5,926.03
GST (15%)   888.90
Amount Due   6,814.93
"""
    inv = extract_invoice_rules(text)
    assert [li.description for li in inv.line_items] == ["Printer toner", "Delivery charge", "Discount coupon", "USB-C cable"]
    assert inv.shipping is None and inv.discount is None
    assert (inv.subtotal, inv.tax, inv.total) == (5926.03, 888.9, 6814.93)


def test_tax_id_with_misread_label_is_not_added_to_tax():
    text = """Greenfield Foods Inc
Tax Rey   123-456-789
Invoice Number   BL-2026-01035
Description   Qty   Unit Price   Amount
Cleaning service   6   342.18   2,053.08
Subtotal   2,053.08
GST (5%)   102.65
Amount Due   2,155.73
"""
    inv = extract_invoice_rules(text)
    assert inv.tax == 102.65


def test_non_invoice_gate_rejects_a_lone_amount():
    from app.services.pipeline import _looks_like_invoice
    from app.schemas.invoice import InvoiceData
    assert not _looks_like_invoice(InvoiceData(total=19.99))
    assert not _looks_like_invoice(InvoiceData(subtotal=10.0))


def test_non_invoice_gate_accepts_invoice_identifier_and_total():
    from app.services.pipeline import _looks_like_invoice
    from app.schemas.invoice import InvoiceData
    assert _looks_like_invoice(InvoiceData(invoice_number="INV-1", total=19.99))


def test_duplicate_match_requires_supplier_or_date_and_total_fallback():
    from types import SimpleNamespace
    from app.services.reconciliation import _duplicate_match_basis

    def inv(supplier=None, date=None, total=None):
        x = SimpleNamespace(invoice_key="INV100", supplier_key=None, supplier_name=supplier,
                            invoice_date=date, total=total, currency="BDT")
        if supplier:
            from app.utils.text import normalize_key
            x.supplier_key = normalize_key(supplier)
        return x

    assert _duplicate_match_basis(inv("Acme Ltd"), inv("Acme Ltd")) == "invoice_number+supplier"
    assert _duplicate_match_basis(inv("Acme Ltd"), inv("Other Ltd")) is None
    assert _duplicate_match_basis(inv(), inv()) is None
    assert _duplicate_match_basis(inv(None, "2026-12-01", 100), inv(None, "2026-12-01", 100)) == "invoice_number+date+total"
    assert _duplicate_match_basis(inv(None, "2026-12-01", 100), inv(None, "2026-12-02", 100)) is None


def test_health_reports_real_tesseract_availability(client, monkeypatch):
    from app.routers import system
    monkeypatch.setattr(system, "ocr_status", lambda: {"available": True, "missing_languages": [], "version": "5.4.0", "error": None})
    payload = client.get("/health").json()
    assert payload["ocr_available"] is True
    assert payload["ocr"]["version"] == "5.4.0"
