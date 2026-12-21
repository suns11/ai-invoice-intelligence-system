"""Structured parsing of spreadsheet invoices (no LLM needed - values come straight from cells)."""
from __future__ import annotations

import re

import pandas as pd

from app.schemas.invoice import InvoiceData, LineItem
from app.utils.text import normalize_date, parse_amount

_SYN = {
    "invoice_number": {"invoiceno", "invoicenumber", "invoice", "invoiceid", "invno", "invnumber", "billno", "billnumber", "documentno", "invoicenum", "inv"},
    "invoice_date": {"invoicedate", "date", "issuedate", "dateofissue", "billdate", "invdate"},
    "due_date": {"duedate", "paymentdue", "paymentduedate"},
    "supplier_name": {"supplier", "suppliername", "vendor", "vendorname", "seller", "sellername", "from"},
    "customer_name": {"customer", "customername", "client", "clientname", "billto", "buyer", "soldto"},
    "currency": {"currency", "curr", "ccy", "currencycode"},
    "subtotal": {"subtotal", "netamount", "net", "nettotal", "amountbeforetax", "taxableamount"},
    "tax": {"tax", "taxamount", "vat", "vatamount", "gst", "gstamount", "salestax"},
    "total_invoice": {"invoicetotal", "grandtotal", "totalamount", "gross", "grossamount", "amountdue", "totalpayable"},
    "total_plain": {"total"},
    "amount_plain": {"amount"},
    "description": {"description", "item", "itemdescription", "product", "particulars", "itemname"},
    "quantity": {"quantity", "qty"},
    "unit_price": {"unitprice", "price", "rate", "unitcost", "priceperunit"},
    "line_amount": {"lineamount", "linetotal", "extendedamount", "lineprice"},
}


def _norm_header(cell: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(cell).casefold())


def _map_header(cells: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(cells):
        key = _norm_header(cell)
        if not key:
            continue
        for field, names in _SYN.items():
            if key in names and field not in mapping:
                mapping[field] = idx
                break
    return mapping


def _find_header(df: pd.DataFrame) -> tuple[int, dict[str, int]] | None:
    best = None
    for i in range(min(len(df), 15)):
        mapping = _map_header(list(df.iloc[i]))
        has_id = "invoice_number" in mapping
        has_amt = any(k in mapping for k in ("total_invoice", "total_plain", "amount_plain", "line_amount"))
        if has_id and has_amt and (best is None or len(mapping) > len(best[1])):
            best = (i, mapping)
    return best


def parse_sheet(name: str, df: pd.DataFrame) -> list[InvoiceData] | None:
    """Return invoices if the sheet is an invoice table, otherwise None (caller falls back to text extraction)."""
    found = _find_header(df)
    if not found:
        return None
    header_idx, m = found
    line_mode = "description" in m
    body = df.iloc[header_idx + 1:]

    def cell(row, key):
        idx = m.get(key)
        return str(row.iloc[idx]).strip() if idx is not None and idx < len(row) else ""

    # Decide what a plain "Total" column means next to a Description column.
    groups: dict[str, list] = {}
    number = ""
    for _, r in body.iterrows():
        number = cell(r, "invoice_number") or number  # blank number = same invoice as above
        if number:
            groups.setdefault(number, []).append(r)

    def is_product(r) -> bool:
        q, p, t = (parse_amount(cell(r, k)) for k in ("quantity", "unit_price", "total_plain"))
        return None not in (q, p, t) and abs(q * p - t) <= 0.02

    def plain_total_is_invoice_total(number: str) -> bool:
        if not line_mode or "total_plain" not in m:
            return False
        if "line_amount" in m or "amount_plain" in m:
            return True  # a separate column already holds the line amount
        rows = groups.get(number, [])
        filled = [r for r in rows if cell(r, "total_plain")]
        if len({parse_amount(cell(r, "total_plain")) for r in filled}) != 1:
            return False  # different values per row are line amounts
        if "quantity" in m or "unit_price" in m:
            # one row is too little evidence; repeated values that are not qty x price are the invoice total
            return len(rows) > 1 and not all(is_product(r) for r in filled)
        return True

    def header_total(row):
        if "total_invoice" not in m and plain_total_is_invoice_total(cell(row, "invoice_number")):
            return parse_amount(cell(row, "total_plain"))
        for key in ("total_invoice", "total_plain", "amount_plain"):
            if key in m:
                if line_mode and key in ("total_plain", "amount_plain") and "total_invoice" not in m:
                    return None  # plain Total/Amount column in line mode is the line amount
                return parse_amount(cell(row, key))
        return None

    def fill_header(inv: InvoiceData, row, rownum: int):
        conf = inv.field_confidence
        inv.invoice_number = cell(row, "invoice_number") or None
        if inv.invoice_number:
            conf["invoice_number"] = 0.98
        for f in ("supplier_name", "customer_name"):
            v = cell(row, f)
            if v:
                setattr(inv, f, v)
                conf[f] = 0.98
        for f in ("invoice_date", "due_date"):
            raw = cell(row, f)
            if raw:
                iso, amb = normalize_date(raw[:10] if re.match(r"\d{4}-\d{2}-\d{2}", raw) else raw)
                if iso:
                    setattr(inv, f, iso)
                    conf[f] = 0.55 if amb else 0.98
                else:
                    setattr(inv, f, raw)   # keep what was written; validator will flag INVALID_DATE
                    conf[f] = 0.4
        cur = cell(row, "currency").upper()
        if cur:
            inv.currency, conf["currency"] = cur[:3], 0.98
        for f in ("subtotal", "tax"):
            raw = cell(row, f)
            if raw:
                v = parse_amount(raw)
                if v is not None:
                    setattr(inv, f, v)
                    conf[f] = 0.98
        t = header_total(row)
        if t is not None:
            inv.total, conf["total"] = t, 0.98
        if line_mode and "total_invoice" not in m and "total_plain" in m and not {"line_amount", "amount_plain"} & m.keys():
            if t is None:
                inv.notes.append("Review: 'Total' was read as a line amount; no invoice total column found")
            else:
                conf["total"] = 0.6
                inv.notes.append("Review: 'Total' was read as the invoice total (ambiguous header)")
        inv.notes.append(f"Sheet '{name}', row {rownum + 1}")

    def line_from(row) -> LineItem:
        amt_key = next((k for k in ("line_amount", "amount_plain", "total_plain") if k in m and not (k == "total_plain" and plain_total_is_invoice_total(cell(row, "invoice_number")))), None)
        return LineItem(
            description=cell(row, "description") or None,
            quantity=parse_amount(cell(row, "quantity")) if "quantity" in m else None,
            unit_price=parse_amount(cell(row, "unit_price")) if "unit_price" in m else None,
            amount=parse_amount(cell(row, amt_key)) if amt_key else None,
        )

    invoices: list[InvoiceData] = []
    current: InvoiceData | None = None
    for offset, (_, row) in enumerate(body.iterrows()):
        rownum = header_idx + 1 + offset
        first_cell = str(row.iloc[0]).strip()
        if re.match(r"^(grand\s+)?(sub)?total\b", first_cell, re.I):
            continue  # summary row
        number = cell(row, "invoice_number")
        if line_mode:
            if number and (current is None or current.invoice_number != number):
                current = InvoiceData()
                fill_header(current, row, rownum)
                invoices.append(current)
            elif not number and current is None:
                continue
            if current is not None and current.total is None and plain_total_is_invoice_total(current.invoice_number):
                t = header_total(row)  # the total may appear only on a later line
                if t is not None:
                    current.total, current.field_confidence["total"] = t, 0.6
                    current.notes.append("Review: 'Total' was read as the invoice total (ambiguous header)")
            if current is not None and (cell(row, "description") or cell(row, "line_amount")):
                current.line_items.append(line_from(row))
                current.field_confidence["line_items"] = 0.98
        else:
            if not number and not header_total(row):
                continue
            inv = InvoiceData()
            fill_header(inv, row, rownum)
            invoices.append(inv)
    for inv in invoices:
        inv.compute_missing()
    return invoices or None


def parse_spreadsheet_invoices(sheets: list[tuple[str, pd.DataFrame]]) -> tuple[list[InvoiceData], list[tuple[str, pd.DataFrame]]]:
    """Parse invoice tables and attach line-item sheets to their matching invoice rows.

    Workbooks commonly store invoice headers/totals on one sheet and the individual
    products on another. A line-item row is not a separate invoice.
    """
    parsed: list[InvoiceData] = []
    line_tables: list[InvoiceData] = []
    rest: list[tuple[str, pd.DataFrame]] = []

    for name, df in sheets:
        res = parse_sheet(name, df)
        if not res:
            rest.append((name, df))
            continue
        # A line-item table has descriptions and populated line_items, while a
        # summary table carries invoice-level amounts/metadata.
        if any(inv.line_items for inv in res) and all(
            inv.subtotal is None and inv.total is None and inv.supplier_name is None
            for inv in res
        ):
            line_tables.extend(res)
        else:
            parsed.extend(res)

    # Match line rows by invoice number. If no summary exists, retain the
    # line-only record so that the missing invoice-level fields are visible.
    by_number: dict[str, list[InvoiceData]] = {}
    for inv in parsed:
        if inv.invoice_number:
            by_number.setdefault(inv.invoice_number.strip().casefold(), []).append(inv)

    for line_inv in line_tables:
        key = (line_inv.invoice_number or "").strip().casefold()
        targets = by_number.get(key, [])
        if targets:
            target = targets[0]
            existing = {(li.description, li.quantity, li.unit_price, li.amount) for li in target.line_items}
            for li in line_inv.line_items:
                signature = (li.description, li.quantity, li.unit_price, li.amount)
                if signature not in existing:
                    target.line_items.append(li)
                    existing.add(signature)
            target.field_confidence["line_items"] = max(
                target.field_confidence.get("line_items", 0.0),
                line_inv.field_confidence.get("line_items", 0.0),
            )
            target.compute_missing()
        else:
            parsed.append(line_inv)

    return parsed, rest
