"""Task 2: rules extractor, tabular parser, LLM parsing, grounding, orchestration."""
import json

import pandas as pd
import pytest

from app.config import settings
from app.schemas.invoice import InvoiceData
from app.services import extractor, llm_extractor
from app.services.document_processor import extract_content
from app.services.grounding import ground_invoice
from app.services.rules_extractor import extract_invoice_rules, is_confident
from app.services.segmentation import segment_pages
from app.services.tabular import parse_sheet, parse_spreadsheet_invoices
from evaluation import synth

FIELDS = ["invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]


@pytest.mark.parametrize("template", ["A", "B", "C"])
def test_rules_extract_all_templates(tmp, make_inv, template):
    inv = make_inv(template)
    text = extract_content(synth.build_pdf([inv], tmp / "x.pdf")).text
    got = extract_invoice_rules(text)
    for f in FIELDS:
        assert getattr(got, f) == inv[f], f
    assert [li.amount for li in got.line_items] == [li["amount"] for li in inv["line_items"]]
    assert is_confident(got)


def test_missing_values_are_none_not_invented():
    got = extract_invoice_rules("Some random memo\nBuy milk and eggs")
    assert got.invoice_number is None and got.total is None and got.supplier_name in (None, "Some random memo")
    assert "invoice_number" in got.missing_fields and "total" in got.missing_fields
    assert not is_confident(got)


def test_european_number_format():
    got = extract_invoice_rules("Muster GmbH\nInvoice No: R-2026-77\nDate: 2026-05-02\nSubtotal 1.000,00\nVAT 19% 190,00\nTotal EUR 1.190,00")
    assert (got.subtotal, got.tax, got.total, got.currency) == (1000.0, 190.0, 1190.0, "EUR")


def test_ambiguous_date_gets_low_confidence():
    got = extract_invoice_rules("Acme Ltd\nInvoice No: 55-1\nDate: 03/04/2026\nTotal 10.00")
    assert got.field_confidence["invoice_date"] < 0.6


def test_tabular_register_and_line_mode():
    reg = pd.DataFrame([["Invoice No", "Vendor", "Date", "Net", "VAT", "Total"],
                        ["A-1", "Acme Ltd", "2026-01-05", "100", "10", "110"],
                        ["A-2", "Acme Ltd", "2026-01-06", "50", "5", "55"],
                        ["Total", "", "", "150", "15", "165"]])
    invs = parse_sheet("s", reg)
    assert [i.invoice_number for i in invs] == ["A-1", "A-2"] and invs[0].total == 110 and invs[0].supplier_name == "Acme Ltd"
    lines = pd.DataFrame([["Invoice Number", "Description", "Qty", "Unit Price", "Line Total", "Invoice Total"],
                          ["B-1", "Pen", "2", "1.50", "3.00", "8.00"], ["B-1", "Book", "1", "5.00", "5.00", "8.00"]])
    inv = parse_sheet("s", lines)[0]
    assert len(inv.line_items) == 2 and inv.total == 8.0 and inv.line_items[0].amount == 3.0
    assert parse_sheet("notes", pd.DataFrame([["hello", "world"]])) is None


def test_segmentation_splits_by_invoice_number():
    pages = [(1, "Invoice No: A-100\nTotal 5.00"), (2, "continued items ... 5.00"), (3, "Invoice No: A-101\nTotal 7.00"), (4, "")]
    segs = segment_pages(pages)
    assert [(s.page_start, s.page_end) for s in segs] == [(1, 2), (3, 3)]


# ---------------------------------------------------------------------------- LLM path (mocked)
GOOD = {"invoice_number": "INV-9", "invoice_date": "2026-02-03", "supplier_name": "Acme Ltd", "customer_name": "Bob Co",
        "currency": "USD", "subtotal": 10.0, "tax": 1.0, "total": 11.0,
        "line_items": [{"description": "Pen", "quantity": 1, "unit_price": 10.0, "amount": 10.0}],
        "field_confidence": {"invoice_number": 0.99, "total": 0.95}}
SRC = "Acme Ltd\nInvoice INV-9\nDate 2026-02-03\nBill To: Bob Co\nPen 1 10.00 10.00\nSubtotal 10.00\nTax 1.00\nTotal USD 11.00"


def test_parse_llm_json_handles_fences_and_bad_values():
    inv = llm_extractor.parse_llm_json("```json\n" + json.dumps({**GOOD, "total": "n/a", "currency": "dollars"}) + "\n```")
    assert inv.total is None and inv.currency is None and inv.invoice_number == "INV-9"
    with pytest.raises(llm_extractor.LLMError):
        llm_extractor.parse_llm_json("not json at all")


def test_grounding_removes_hallucinated_values():
    inv = llm_extractor.parse_llm_json(json.dumps({**GOOD, "invoice_number": "INV-777", "total": 999.99, "supplier_name": "Totally Other Corp"}))
    inv = ground_invoice(inv, SRC)
    assert inv.invoice_number is None and inv.total is None and inv.supplier_name is None
    assert inv.customer_name == "Bob Co" and inv.subtotal == 10.0
    assert any("invoice_number" in n for n in inv.notes)


def test_llm_retry_then_success(monkeypatch):
    calls = {"n": 0}

    def flaky(prompt):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("503")
        return json.dumps(GOOD)

    monkeypatch.setattr(llm_extractor, "call_llm", flaky)
    monkeypatch.setattr(llm_extractor.time, "sleep", lambda s: None)
    assert llm_extractor.extract_with_llm(SRC).invoice_number == "INV-9" and calls["n"] == 3


def test_llm_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setattr(settings, "EXTRACTOR", "llm")
    monkeypatch.setattr(extractor, "llm_available", lambda: True)
    monkeypatch.setattr(llm_extractor.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm_extractor, "call_llm", lambda p: (_ for _ in ()).throw(RuntimeError("quota")))
    inv, source = extractor.extract_segment(SRC)
    assert source == "rules_fallback" and any("AI extraction failed" in n for n in inv.notes)


def test_auto_mode_skips_llm_when_rules_confident_and_uses_it_otherwise(monkeypatch, make_inv, tmp):
    called = []
    monkeypatch.setattr(settings, "EXTRACTOR", "auto")
    monkeypatch.setattr(extractor, "llm_available", lambda: True)
    monkeypatch.setattr(extractor, "extract_with_llm", lambda t: called.append(1) or llm_extractor.parse_llm_json(json.dumps(GOOD)))
    confident = extract_content(synth.build_pdf([make_inv("A")], tmp / "c.pdf")).text
    assert extractor.extract_segment(confident)[1] == "rules" and not called
    inv, source = extractor.extract_segment(SRC.replace("Date 2026-02-03", ""))
    assert source == "llm" and called



def test_spreadsheet_summary_and_line_sheets_merge_into_single_invoices():
    summary = pd.DataFrame([
        ["Invoice Number", "Invoice Date", "Supplier", "Customer", "Subtotal", "Tax", "Total", "Currency"],
        ["INV-1001", "2026-12-01", "ABC Supplies Ltd.", "Shams Traders", 1200, 180, 1380, "BDT"],
        ["INV-1002", "2026-12-03", "Office Mart", "Shams Traders", 2500, 375, 2875, "BDT"],
    ])
    lines = pd.DataFrame([
        ["Invoice Number", "Description", "Quantity", "Unit Price", "Line Total"],
        ["INV-1001", "A4 Paper", 5, 200, 1000],
        ["INV-1001", "Pens", 2, 100, 200],
        ["INV-1002", "Printer Ink", 2, 1000, 2000],
        ["INV-1002", "Stapler", 5, 100, 500],
    ])
    invoices, rest = parse_spreadsheet_invoices([("Invoices", summary), ("Line Items", lines)])
    assert rest == []
    assert len(invoices) == 2
    assert [len(inv.line_items) for inv in invoices] == [2, 2]
    assert [inv.invoice_number for inv in invoices] == ["INV-1001", "INV-1002"]
    assert invoices[0].subtotal == 1200 and invoices[0].total == 1380


def test_raw_printed_amounts_override_different_llm_amounts(monkeypatch):
    from app.services.extractor import _merge
    primary = InvoiceData(subtotal=197.0, tax=15.76, shipping=0.0, total=212.76,
                          field_confidence={"subtotal": 0.99, "tax": 0.99, "shipping": 0.5, "total": 0.99})
    fallback = extract_invoice_rules(
        "NORTHSTAR OFFICE SUPPLIES\nInvoice No: NS-2026-1042\n"
        "Invoice Date: 2026-12-10\nBill To: Greenfield Design Studio\n"
        "Subtotal $197.00\nSales Tax (8%) $15.76\nShipping $7.00\nTOTAL DUE $219.76"
    )
    merged = _merge(primary, fallback)
    assert (merged.subtotal, merged.tax, merged.shipping, merged.total) == (197.0, 15.76, 7.0, 219.76)



def test_receipt_without_table_header_extracts_item_amounts():
    receipt = (
        "CEDAR & PINE HARDWARE\n"
        "Receipt #: 0418\n"
        "06/03/2026\n"
        "PAINT ROLLER KIT   $14.99\n"
        "PAINTER'S TAPE 2 @ $5.49   $10.98\n"
        "DROP CLOTH 9x12   $8.99\n"
        "SUBTOTAL   $34.96\n"
        "SALES TAX 7%   $2.45\n"
        "TOTAL   $37.41"
    )
    inv = extract_invoice_rules(receipt)
    assert inv.supplier_name == "CEDAR & PINE HARDWARE"
    assert inv.field_confidence["supplier_name"] >= 0.75
    assert [item.amount for item in inv.line_items] == [14.99, 10.98, 8.99]


def test_csv_description_total_column_is_preserved_as_invoice_total():
    # A generic Total header alongside Description is ambiguous. Without a
    # quantity × unit-price match it must not be silently reclassified as a line amount.
    frame = pd.DataFrame([
        ["Invoice Number", "Supplier", "Description", "Total"],
        ["CSV-100", "Acme Ltd", "Consulting service", "125.00"],
    ])
    invoices = parse_sheet("CSV", frame)
    assert len(invoices) == 1
    assert invoices[0].total == 125.0
    assert invoices[0].line_items[0].description == "Consulting service"
    assert invoices[0].line_items[0].amount is None


def test_csv_repeated_invoice_total_and_line_amount_are_separated():
    frame = pd.DataFrame([
        ["Invoice Number", "Supplier", "Description", "Qty", "Unit Price", "Total"],
        ["CSV-101", "Acme Ltd", "Pen", "2", "1.50", "8.00"],
        ["CSV-101", "Acme Ltd", "Book", "1", "5.00", "8.00"],
    ])
    invoices = parse_sheet("CSV", frame)
    assert len(invoices) == 1
    assert invoices[0].total == 8.0
    assert len(invoices[0].line_items) == 2
    assert [item.amount for item in invoices[0].line_items] == [None, None]


def test_csv_generic_total_that_matches_quantity_times_price_is_line_amount():
    frame = pd.DataFrame([
        ["Invoice Number", "Supplier", "Description", "Qty", "Unit Price", "Total"],
        ["CSV-102", "Acme Ltd", "Pen", "2", "1.50", "3.00"],
    ])
    invoices = parse_sheet("CSV", frame)
    assert invoices[0].total is None
    assert invoices[0].line_items[0].amount == 3.0
