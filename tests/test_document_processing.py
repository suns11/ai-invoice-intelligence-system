"""Task 1: PDF text, OCR, spreadsheets, corrupted input."""
import fitz
import pytest
from PIL import Image

from app.services.document_processor import extract_content, extract_pdf
from evaluation import synth
from tests.conftest import needs_tesseract


def test_digital_pdf_multi_page(tmp, make_inv):
    invs = [make_inv("A"), make_inv("B"), make_inv("C")]
    path = synth.build_pdf(invs, tmp / "multi.pdf")
    res = extract_content(path)
    assert res.page_count == 3 and len(res.pages) == 3 and res.ocr_pages == 0
    for inv, (_, text) in zip(invs, res.pages):
        assert inv["invoice_number"] in text
    assert "Subtotal" in res.pages[0][1] or "Net Total" in res.pages[0][1]


def test_pdf_label_and_value_stay_on_one_line(tmp, make_inv):
    inv = make_inv("A")
    text = extract_pdf(str(synth.build_pdf([inv], tmp / "a.pdf"))).text
    line = next(l for l in text.splitlines() if l.startswith("Total"))
    assert f"{inv['total']:,.2f}" in line


@needs_tesseract
def test_scanned_pdf_uses_ocr(tmp, make_inv):
    inv = make_inv("A")
    digital = synth.build_pdf([inv], tmp / "d.pdf")
    scanned = synth.to_scanned_pdf(digital, tmp / "s.pdf", dpi=150)
    res = extract_pdf(str(scanned))
    assert res.ocr_pages == 1 and res.ocr_confidence and res.ocr_confidence > 60
    assert inv["invoice_number"].replace("-", "") in res.text.replace("-", "").replace(" ", "")


@needs_tesseract
def test_png_and_poor_quality_jpg(tmp, make_inv, rng):
    inv = make_inv("A")
    digital = synth.build_pdf([inv], tmp / "d.pdf")
    png = synth.to_png(digital, tmp / "a.png")
    assert inv["supplier_name"].split()[0] in extract_content(png).text
    poor = synth.degrade(synth.render_pages(digital)[0], rng)
    poor.save(tmp / "poor.jpg", quality=40)
    res = extract_content(tmp / "poor.jpg")
    assert res.text.strip() and res.page_count == 1


@needs_tesseract
def test_multi_frame_tiff(tmp, make_inv):
    pages = synth.render_pages(synth.build_pdf([make_inv("A"), make_inv("B")], tmp / "d.pdf"))
    pages[0].save(tmp / "m.tiff", save_all=True, append_images=pages[1:])
    res = extract_content(tmp / "m.tiff")
    assert res.page_count == 2 and all(t.strip() for _, t in res.pages)


def test_csv_xlsx_multi_sheet(tmp, make_inv):
    invs = [make_inv("A") for _ in range(4)]
    csv_res = extract_content(synth.write_csv(invs, tmp / "a.csv"))
    assert csv_res.kind == "spreadsheet" and invs[0]["invoice_number"] in csv_res.text
    x = extract_content(synth.write_xlsx(invs, tmp / "a.xlsx"))
    assert [n for n, _ in x.sheets] == ["Part 1", "Part 2"] and x.page_count == 2


def test_large_csv_is_handled(tmp):
    rows = [f"INV-{i},Supplier {i},{i}.00" for i in range(30660)]
    (tmp / "big.csv").write_text("Invoice Number,Supplier,Total\n" + "\n".join(rows), encoding="utf-8")
    res = extract_content(tmp / "big.csv")
    assert len(res.sheets[0][1]) == 30661


def test_csv_with_semicolons_and_cp1252(tmp):
    (tmp / "eu.csv").write_bytes("Invoice Number;Supplier;Total\nA-1;Müller GmbH;12,50\n".encode("cp1252"))
    res = extract_content(tmp / "eu.csv")
    assert "Müller" in res.text


# ------------------------------------------------------------------ failure scenarios
def test_corrupted_pdf(tmp):
    (tmp / "bad.pdf").write_bytes(b"%PDF-1.4\n garbage garbage not a real pdf")
    with pytest.raises(ValueError, match="corrupted|unreadable|no pages"):
        extract_content(tmp / "bad.pdf")


def test_renamed_file_is_rejected(tmp):
    (tmp / "fake.pdf").write_text("this is plain text, not a pdf")
    with pytest.raises(ValueError, match="not a valid PDF"):
        extract_content(tmp / "fake.pdf")


def test_empty_file(tmp):
    (tmp / "e.png").write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        extract_content(tmp / "e.png")


def test_corrupted_xlsx_and_empty_csv(tmp):
    (tmp / "bad.xlsx").write_bytes(b"PK\x03\x04 broken zip")
    with pytest.raises(ValueError):
        extract_content(tmp / "bad.xlsx")
    (tmp / "empty.csv").write_text("\n\n")
    with pytest.raises(ValueError):
        extract_content(tmp / "empty.csv")


def test_password_protected_pdf(tmp, make_inv):
    doc = fitz.open()
    doc.new_page().insert_text((50, 50), "secret invoice")
    doc.save(str(tmp / "locked.pdf"), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    with pytest.raises(ValueError, match="password"):
        extract_content(tmp / "locked.pdf")


@needs_tesseract
def test_blank_image_has_no_text(tmp):
    Image.new("RGB", (800, 600), "white").save(tmp / "blank.png")
    with pytest.raises(ValueError, match="no readable text"):
        extract_content(tmp / "blank.png")


def test_unsupported_extension(tmp):
    (tmp / "x.docx").write_bytes(b"PK")
    with pytest.raises(ValueError, match="Unsupported"):
        extract_content(tmp / "x.docx")



def test_pipeline_merges_invoice_and_line_item_sheets(tmp):
    import pandas as pd
    from app.services.document_processor import ExtractedContent
    from app.services.pipeline import _extract_all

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
    content = ExtractedContent(
        kind="spreadsheet",
        pages=[(1, "summary"), (2, "line items")],
        page_count=2,
        sheets=[("Invoices", summary), ("Line Items", lines)],
    )
    extracted = _extract_all(content, "test-document-id")
    assert len(extracted) == 2
    assert [len(item[0].line_items) for item in extracted] == [2, 2]
    assert [item[0].invoice_number for item in extracted] == ["INV-1001", "INV-1002"]
