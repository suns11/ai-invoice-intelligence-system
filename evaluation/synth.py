"""Synthetic invoice generator (3 layouts) used by the automated tests and by the evaluation dataset.

Everything printed on the page is also returned as ground truth, so extraction accuracy can be measured exactly.
"""
from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

import fitz
import numpy as np
import pandas as pd
from PIL import Image, ImageFilter

SUPPLIERS = ["Northwind Traders Ltd", "Blue Harbor Supplies LLC", "Apex Industrial Co.", "Greenfield Foods Inc",
             "Summit Logistics GmbH", "Orchid Textiles Ltd", "Delta Office Solutions", "Kestrel Engineering PLC",
             "Maple Leaf Packaging Ltd", "Sunrise Electronics Inc", "Riverbend Hardware LLC", "Pioneer Print Services"]
CUSTOMERS = ["Globex Corporation", "Initech Ltd", "Umbrella Trading Co.", "Hooli Systems Inc", "Wayne Enterprises",
             "Stark Industries Ltd", "Wonka Confectionery Ltd", "Vandelay Imports Inc", "Acme Retail Group", "Soylent Foods Ltd"]
DESCRIPTIONS = ["Laptop stand", "USB-C cable", "Printer toner", "Office chair", "Consulting hours", "Steel bolts box",
                "Packaging tape", "Cotton fabric roll", "LED panel light", "Delivery charge", "Safety gloves", "Network switch",
                "A4 paper ream", "Cleaning service", "Software licence"]
TEMPLATES = ["A", "B", "C"]
TEMPLATE_CURRENCY = {"A": ["USD", "CAD", "AUD"], "B": ["EUR", "GBP"], "C": ["BDT", "INR", "USD"]}
SYMBOL = {"EUR": "EUR ", "GBP": "£"}   # base-14 PDF fonts have no euro glyph
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FULL_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def money(v: float) -> str:
    return f"{v:,.2f}"


def make_invoice(rng: random.Random, template: str | None = None, serial: int | None = None) -> dict:
    template = template or rng.choice(TEMPLATES)
    n = rng.randint(2, 7)
    items = []
    for _ in range(n):
        q = rng.randint(1, 20)
        p = round(rng.uniform(2, 450), 2)
        items.append({"description": rng.choice(DESCRIPTIONS), "quantity": float(q), "unit_price": p, "amount": round(q * p, 2)})
    rate = rng.choice([0.05, 0.075, 0.10, 0.15])
    subtotal = round(sum(i["amount"] for i in items), 2)
    tax = round(subtotal * rate, 2)
    d = date(2026, 1, 1) + timedelta(days=rng.randint(0, 330))
    num = serial if serial is not None else rng.randint(1000, 99999)
    prefix = {"A": "INV", "B": "SI", "C": "BL"}[template]
    return {
        "template": template, "tax_rate": rate,
        "invoice_number": f"{prefix}-{d.year}-{num:05d}", "invoice_date": d.isoformat(),
        "due_date": (d + timedelta(days=30)).isoformat(),
        "supplier_name": rng.choice(SUPPLIERS), "customer_name": rng.choice(CUSTOMERS),
        "currency": rng.choice(TEMPLATE_CURRENCY[template]),
        "subtotal": subtotal, "tax": tax, "total": round(subtotal + tax, 2), "line_items": items,
    }


def fmt_date(iso: str, template: str) -> str:
    y, m, d = (int(x) for x in iso.split("-"))
    if template == "B":
        return f"{d} {MONTHS[m - 1]} {y}"
    if template == "C":
        return f"{FULL_MONTHS[m - 1]} {d}, {y}"
    return iso


def _txt(page, x, y, s, size=10, bold=False):
    page.insert_text((x, y), s, fontsize=size, fontname="hebo" if bold else "helv")


def _right(page, right, y, s, size=10, bold=False):
    w = fitz.get_text_length(s, fontname="hebo" if bold else "helv", fontsize=size)
    _txt(page, right - w, y, s, size, bold)


def draw_invoice(page: "fitz.Page", inv: dict) -> None:
    t = inv["template"]
    sym = SYMBOL.get(inv["currency"], "")
    amt = lambda v: f"{sym}{money(v)}"  # noqa: E731
    rate_pct = f"{inv['tax_rate'] * 100:g}%"
    if t == "A":
        _txt(page, 40, 55, inv["supplier_name"], 16, True)
        _txt(page, 40, 70, "12 Main Street, Springfield", 8)
        _txt(page, 400, 55, "INVOICE", 20, True)
        _txt(page, 400, 85, f"Invoice No: {inv['invoice_number']}")
        _txt(page, 400, 100, f"Date: {fmt_date(inv['invoice_date'], t)}")
        _txt(page, 400, 115, f"Due Date: {fmt_date(inv['due_date'], t)}")
        _txt(page, 40, 140, "Bill To:", 10, True)
        _txt(page, 40, 155, inv["customer_name"])
        _txt(page, 40, 185, f"Currency: {inv['currency']}")
        y = 215
        for x, h in ((40, "Description"), (330, "Qty")):
            _txt(page, x, y, h, 10, True)
        _right(page, 480, y, "Unit Price", 10, True); _right(page, 555, y, "Amount", 10, True)
        y += 20
        for it in inv["line_items"]:
            _txt(page, 40, y, it["description"]); _txt(page, 330, y, f"{it['quantity']:g}")
            _right(page, 480, y, money(it["unit_price"])); _right(page, 555, y, money(it["amount"]))
            y += 18
        y += 15
        for label, val, b in (("Subtotal", inv["subtotal"], False), (f"Tax ({rate_pct})", inv["tax"], False), ("Total", inv["total"], True)):
            _txt(page, 400, y, label, 10, b); _right(page, 555, y, money(val), 10, b); y += 17
    elif t == "B":
        _right(page, 360, 45, "TAX INVOICE", 18, True)
        _txt(page, 40, 80, inv["supplier_name"], 14, True)
        _txt(page, 40, 95, "Unit 4, Harbour Road", 8)
        _txt(page, 380, 80, f"Inv #: {inv['invoice_number']}")
        _txt(page, 380, 95, f"Issue Date: {fmt_date(inv['invoice_date'], t)}")
        _txt(page, 380, 110, f"Payment due: {fmt_date(inv['due_date'], t)}")
        _txt(page, 40, 145, "Sold To", 10, True)
        _txt(page, 40, 160, inv["customer_name"])
        y = 205
        _txt(page, 40, y, "Item", 10, True); _txt(page, 300, y, "Qty", 10, True)
        _right(page, 460, y, "Rate", 10, True); _right(page, 555, y, "Total", 10, True)
        y += 20
        for it in inv["line_items"]:
            _txt(page, 40, y, it["description"]); _txt(page, 300, y, f"{it['quantity']:g}")
            _right(page, 460, y, amt(it["unit_price"])); _right(page, 555, y, amt(it["amount"]))
            y += 18
        y += 15
        for label, val, b in (("Net Total", inv["subtotal"], False), (f"VAT ({rate_pct})", inv["tax"], False), ("Grand Total", inv["total"], True)):
            _txt(page, 380, y, label, 10, b); _right(page, 555, y, amt(val), 10, b); y += 17
    else:
        _txt(page, 40, 50, inv["supplier_name"], 15, True)
        _txt(page, 40, 66, "Tax Reg: 123-456-789", 8)
        _txt(page, 40, 110, "Invoice Number", 10, True); _txt(page, 150, 110, inv["invoice_number"])
        _txt(page, 40, 126, "Invoice Date:", 10, True); _txt(page, 150, 126, fmt_date(inv["invoice_date"], t))
        _txt(page, 40, 142, "Due Date:", 10, True); _txt(page, 150, 142, fmt_date(inv["due_date"], t))
        _txt(page, 330, 110, "Billed To:", 10, True)
        _txt(page, 330, 126, inv["customer_name"])
        _txt(page, 330, 142, f"Currency: {inv['currency']}")
        y = 195
        _txt(page, 40, y, "Description", 10, True); _txt(page, 300, y, "Qty", 10, True)
        _right(page, 440, y, "Unit Price", 10, True); _right(page, 555, y, "Amount", 10, True)
        y += 20
        for it in inv["line_items"]:
            _txt(page, 40, y, it["description"]); _txt(page, 300, y, f"{it['quantity']:g}")
            _right(page, 440, y, money(it["unit_price"])); _right(page, 555, y, money(it["amount"]))
            y += 18
        y += 15
        for label, val, b in (("Subtotal", inv["subtotal"], False), (f"GST ({rate_pct})", inv["tax"], False), ("Amount Due", inv["total"], True)):
            _txt(page, 380, y, label, 10, b); _right(page, 555, y, money(val), 10, b); y += 17


def build_pdf(invoices: list[dict], path: str | Path) -> Path:
    doc = fitz.open()
    for inv in invoices:
        draw_invoice(doc.new_page(width=595, height=842), inv)
    doc.save(str(path))
    doc.close()
    return Path(path)


def render_pages(pdf_path: str | Path, dpi: int = 150) -> list[Image.Image]:
    with fitz.open(str(pdf_path)) as pdf:
        out = []
        for page in pdf:
            pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
            out.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return out


def to_png(pdf_path, png_path, dpi: int = 150) -> Path:
    render_pages(pdf_path, dpi)[0].save(png_path)
    return Path(png_path)


def to_scanned_pdf(pdf_path, out_path, dpi: int = 150) -> Path:
    """Image-only PDF (no text layer) - forces the OCR path."""
    doc = fitz.open()
    for img in render_pages(pdf_path, dpi):
        tmp = Path(str(out_path) + ".tmp.png")
        img.save(tmp)
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, filename=str(tmp))
        tmp.unlink()
    doc.save(str(out_path))
    doc.close()
    return Path(out_path)


def degrade(img: Image.Image, rng: random.Random, blur: float = 1.0, noise: float = 14, rotate: float = 1.5, scale: float = 0.7) -> Image.Image:
    """Simulate a poor phone photo / fax: downscale, blur, skew and add sensor noise."""
    img = img.convert("L")
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.BILINEAR)
    img = img.rotate(rng.uniform(-rotate, rotate), expand=True, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img, dtype=np.float32) + np.random.default_rng(rng.randint(0, 10**6)).normal(0, noise, (img.height, img.width))
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def invoices_to_rows(invoices: list[dict]) -> list[dict]:
    return [{"Invoice Number": i["invoice_number"], "Invoice Date": i["invoice_date"], "Due Date": i["due_date"],
             "Supplier": i["supplier_name"], "Customer": i["customer_name"], "Currency": i["currency"],
             "Subtotal": i["subtotal"], "Tax": i["tax"], "Total": i["total"]} for i in invoices]


def write_xlsx(invoices: list[dict], path, split_sheets: bool = True) -> Path:
    rows = invoices_to_rows(invoices)
    with pd.ExcelWriter(path) as xw:
        if split_sheets and len(rows) > 1:
            half = len(rows) // 2
            pd.DataFrame(rows[:half]).to_excel(xw, sheet_name="Part 1", index=False)
            pd.DataFrame(rows[half:]).to_excel(xw, sheet_name="Part 2", index=False)
        else:
            pd.DataFrame(rows).to_excel(xw, sheet_name="Invoices", index=False)
    return Path(path)


def write_xlsx_with_lines(invoices: list[dict], path) -> Path:
    """Headers on an 'Invoices' sheet, line items on a 'Line Items' sheet, joined by invoice number."""
    lines = [{"Invoice Number": i["invoice_number"], "Description": li["description"], "Quantity": li["quantity"],
              "Unit Price": li["unit_price"], "Line Total": li["amount"]} for i in invoices for li in i["line_items"]]
    with pd.ExcelWriter(path) as xw:
        pd.DataFrame(invoices_to_rows(invoices)).to_excel(xw, sheet_name="Invoices", index=False)
        pd.DataFrame(lines).to_excel(xw, sheet_name="Line Items", index=False)
    return Path(path)


def write_csv(invoices: list[dict], path) -> Path:
    rows = invoices_to_rows(invoices)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return Path(path)
