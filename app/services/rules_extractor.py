"""Deterministic invoice extractor (regex + layout heuristics).

Used (a) as the fast path when its result is confident, (b) as the fallback when the LLM is unavailable,
(c) as the offline baseline for evaluation. It never guesses: when nothing matches the value stays None.
"""
from __future__ import annotations

import re

from app.schemas.invoice import InvoiceData, LineItem
from app.utils.text import DATE_REGEX, normalize_date, parse_amount

NUM_TOKEN = re.compile(r"(?<![\w.])[-(]?[$€£৳₹]?\s?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?\)?(?![\w])|(?<![\w.])[-(]?[$€£৳₹]?\s?\d+(?:[.,]\d{1,2})?\)?(?![\w])")

CURRENCY_CODES = ["USD", "EUR", "GBP", "BDT", "INR", "CAD", "AUD", "JPY", "CNY", "AED", "SGD", "CHF", "SAR", "PKR", "MYR", "THB"]
SYMBOLS = {"€": ("EUR", 0.9), "£": ("GBP", 0.9), "৳": ("BDT", 0.9), "₹": ("INR", 0.9), "$": ("USD", 0.6)}
COMPANY_SUFFIX = re.compile(r"(?:\bco\.|\b(?:ltd|limited|llc|inc|corp|corporation|gmbh|company|pvt|plc|traders|enterprises?|industries|solutions|services|group|holdings|trading|bv|sa|ag)\b)", re.I)

LABEL_SUBTOTAL = re.compile(r"\b(sub[\s\-]?total|net\s+(?:amount|total)|total\s+before\s+tax|amount\s+before\s+tax|taxable\s+(?:amount|value))\b", re.I)
LABEL_TAX = re.compile(r"\b(vat|gst|sales\s+tax|tax(?:\s+amount)?|cgst|sgst|igst)\b", re.I)
LABEL_SHIPPING = re.compile(r"\b(shipping|delivery\s+(?:fee|charge)|freight|postage|transport\s+(?:fee|charge))\b", re.I)
LABEL_DISCOUNT = re.compile(r"\b(discount|less\s+discount|coupon|rebate)\b", re.I)
LABEL_OTHER_CHARGES = re.compile(r"\b(other\s+charges?|additional\s+charges?|handling\s+fee|service\s+fee|packing\s+fee|surcharge)\b", re.I)
TAX_NOISE = re.compile(r"(tax\s*(?:id|no|number|reg)|vat\s*(?:id|no|number|reg)|gstin|tin\b|tax\s+invoice|before\s+tax|total\s+tax\s+invoice)", re.I)
LABEL_TOTAL_STRONG = re.compile(r"\b(grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+amount|invoice\s+total|total\s+payable|amount\s+payable)\b", re.I)
LABEL_TOTAL_WEAK = re.compile(r"(?<![\w-])total(?![\w-])", re.I)

INV_NO_PATTERNS = [
    re.compile(r"\b(?:invoice|inv|bill|receipt)\s*(?:no\b|number\b|num\b|nr\b|id\b|#)\.?\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/_.]*)", re.I),
    re.compile(r"\b(?:invoice|inv)\s*[:#]\s*([A-Za-z0-9][A-Za-z0-9\-/_.]*)", re.I),
    re.compile(r"(?:^|\s)#\s*([A-Za-z]{0,6}[\-/]?\d[A-Za-z0-9\-/_.]*)", re.I),
    re.compile(r"\binvoice\s+([A-Za-z]{2,}[\-/]\d[A-Za-z0-9\-/_.]*)", re.I),
]


def _clean_token(tok: str) -> str:
    return tok.strip(" .,:;|")


def find_invoice_number(text: str) -> tuple[str | None, float]:
    head = "\n".join(text.splitlines()[:60])
    for idx, pat in enumerate(INV_NO_PATTERNS):
        for m in pat.finditer(head):
            tok = _clean_token(m.group(1))
            if tok and re.search(r"\d", tok) and not re.fullmatch(DATE_REGEX, tok) and len(tok) <= 40:
                return tok, 0.92 if idx < 2 else 0.65
    return None, 0.0


def _find_dates(text: str) -> tuple[tuple[str, float] | None, tuple[str, float] | None]:
    invoice_date = due_date = None
    first_any = None
    for line in text.splitlines()[:80]:
        m = re.search(DATE_REGEX, line)
        if not m:
            continue
        iso, ambiguous = normalize_date(m.group(0))
        if not iso:
            continue
        conf = 0.55 if ambiguous else 0.92
        if re.search(r"\bdue\b|\bpayment\s+terms\b|\bpay\s+by\b", line, re.I):
            due_date = due_date or (iso, conf)
        elif re.search(r"\bdate\b|\bissued?\b|\bdated\b", line, re.I):
            invoice_date = invoice_date or (iso, conf)
        elif first_any is None:
            first_any = (iso, min(conf, 0.5))
    if invoice_date is None and first_any:
        invoice_date = first_any
    return invoice_date, due_date


def _line_amount(line: str) -> float | None:
    """Right-most number on a line, ignoring percentages."""
    cleaned = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", line)
    cleaned = re.sub(r"\d+(?:-\d+){2,}", " ", cleaned)      # ids / phone numbers such as 123-456-789 are not amounts
    toks = [m.group(0) for m in NUM_TOKEN.finditer(cleaned)]
    for tok in reversed(toks):
        val = parse_amount(tok)
        if val is not None:
            return val
    return None


def _amount_after_label(lines: list[str], i: int, label: re.Pattern) -> float | None:
    m = label.search(lines[i])
    tail = lines[i][m.end():] if m else lines[i]
    val = _line_amount(tail)
    if val is not None:
        return val
    # value printed on the next line (label and value are separate blocks)
    for j in (i + 1, i + 2):
        if j < len(lines) and re.fullmatch(r"\s*(?:[A-Z]{3}\s?|[$€£৳₹]\s?)?[-(]?[\d.,\s]+\)?\s*(?:[A-Z]{3})?\s*", lines[j]) and re.search(r"\d", lines[j]):
            return parse_amount(lines[j])
    return None


_QTY_AT = re.compile(r"\b(?P<qty>\d+(?:[.,]\d+)?)\s*@\s*(?P<price>(?:[A-Z]{3}\s?|[$€£৳₹]\s?)?\d[\d.,]*\d)\s*(?:ea\.?|each)?\s*$", re.I)


def _is_item_row(line: str) -> bool:
    """'Delivery charge   3   180.65   541.95' has qty + unit price + amount: it is a line item even though its
    description contains a word like delivery/shipping/discount that normally labels a summary row."""
    return bool(LINE_FULL.match(line.strip()))


def _find_totals(lines: list[str]) -> dict[str, tuple[float, float]]:
    """Extract only explicitly labelled invoice amounts; never derive totals."""
    found: dict[str, tuple[float, float]] = {}
    tax_values: list[float] = []
    strong_totals: list[float] = []
    weak_totals: list[float] = []

    for i, line in enumerate(lines):
        if LABEL_SUBTOTAL.search(line):
            if "subtotal" not in found:
                value = _amount_after_label(lines, i, LABEL_SUBTOTAL)
                if value is not None:
                    found["subtotal"] = (value, 0.9)
            continue

        if LABEL_TOTAL_STRONG.search(line):
            value = _amount_after_label(lines, i, LABEL_TOTAL_STRONG)
            if value is not None:
                strong_totals.append(value)
            continue

        charge_label = False
        for field, pattern in (
            ("shipping", LABEL_SHIPPING),
            ("discount", LABEL_DISCOUNT),
            ("other_charges", LABEL_OTHER_CHARGES),
        ):
            if pattern.search(line) and not _is_item_row(line):
                charge_label = True
                if field not in found:
                    value = _amount_after_label(lines, i, pattern)
                    if value is not None:
                        found[field] = (value, 0.88)
                break
        if charge_label:
            continue

        if LABEL_TAX.search(line) and not TAX_NOISE.search(line):
            value = _amount_after_label(lines, i, LABEL_TAX)
            if value is not None:
                tax_values.append(value)
            continue

        if LABEL_TOTAL_WEAK.search(line):
            value = _amount_after_label(lines, i, LABEL_TOTAL_WEAK)
            if value is not None:
                weak_totals.append(value)

    if strong_totals:
        found["total"] = (strong_totals[-1], 0.92)
    elif weak_totals:
        found["total"] = (weak_totals[-1], 0.8)
    if tax_values:
        found["tax"] = (round(sum(tax_values), 2), 0.9 if len(tax_values) == 1 else 0.7)
    return found


def _find_currency(text: str) -> tuple[str | None, float]:
    counts = {c: len(re.findall(rf"\b{c}\b", text)) for c in CURRENCY_CODES}
    best = max(counts, key=counts.get)
    if counts[best]:
        return best, 0.95
    if re.search(r"\bTk\.?|\bTaka\b", text):
        return "BDT", 0.8
    for sym, (code, conf) in SYMBOLS.items():
        if sym in text:
            return code, conf
    return None, 0.0


def _find_supplier(lines: list[str]) -> tuple[str | None, float]:
    for ln in lines[:40]:
        m = re.match(r"\s*(?:from|seller|vendor|supplier|issued\s+by|sold\s+by)\s*[:\-]\s*(.+)", ln, re.I)
        if m and m.group(1).strip():
            return m.group(1).strip(), 0.9
    head = [l.strip() for l in lines[:12] if l.strip()]
    for ln in head:
        if COMPANY_SUFFIX.search(ln) and not re.search(r"bill(ed)?\s+to|sold\s+to|customer|invoice\s+(no|number|date)", ln, re.I) and len(ln) < 80:
            return re.split(r"\s{3,}", ln)[0].strip(), 0.78
    for ln in head[:5]:
        cleaned = re.sub(r"[^A-Za-z&' .-]", "", ln).strip()
        words = cleaned.split()
        if (len(words) >= 2 and len(cleaned) <= 70 and cleaned.upper() == cleaned
                and not re.search(r"\b(invoice|receipt|tax|bill|statement|purchase order)\b", cleaned, re.I)):
            return cleaned, 0.78
    skip = re.compile(r"^(tax\s+)?(invoice|receipt|bill|page|---)|\d{4,}|^date\b|invoice\s*(no|number|date)", re.I)
    for ln in head:
        if skip.search(ln) or re.search(DATE_REGEX, ln) or len(ln) < 3 or len(ln) > 70:
            continue
        if re.search(r"[A-Za-z]{3,}", ln):
            return re.split(r"\s{3,}", ln)[0].strip(), 0.5
    return None, 0.0


def _find_customer(lines: list[str]) -> tuple[str | None, float]:
    label = re.compile(r"\b(?:bill(?:ed)?\s*to|sold\s*to|customer(?:\s+name)?|client|buyer|invoice\s*to|ship\s*to)\b\s*[:\-]?\s*(.*)", re.I)
    junk = re.compile(r"^(address|date|invoice|due|tel|phone|email|currency|tax|vat|gst|payment|ref)", re.I)
    for i, ln in enumerate(lines[:80]):
        cells = [c.strip() for c in re.split(r"\s{3,}", ln.strip()) if c.strip()]
        for k, cell in enumerate(cells):
            m = label.search(cell)
            if not m:
                continue
            if m.group(1).strip():
                return m.group(1).strip(), 0.88
            # value is printed under the label: look in the same column of the next lines
            for j in range(i + 1, min(i + 4, len(lines))):
                nxt = [c.strip() for c in re.split(r"\s{3,}", lines[j].strip()) if c.strip()]
                if not nxt:
                    continue
                if len(cells) == 1:
                    cand = nxt[0]
                elif k == len(cells) - 1:
                    cand = nxt[-1]
                else:
                    cand = nxt[min(k, len(nxt) - 1)]
                if cand and not junk.match(cand) and not cand.endswith(":") and not re.search(DATE_REGEX, cand):
                    return cand, 0.8
            return None, 0.0
    return None, 0.0


LINE_FULL = re.compile(r"^(?P<desc>.*?[A-Za-z].*?)\s+(?P<qty>\d+(?:[.,]\d+)?)\s+(?P<price>(?:[A-Z]{3}\s?|[$€£৳₹]\s?)?-?[\d.,]+\d)\s+(?P<amt>(?:[A-Z]{3}\s?|[$€£৳₹]\s?)?-?[\d.,]*\d)\s*$")
LINE_DESC_AMT = re.compile(r"^(?P<desc>.*?[A-Za-z].*?)\s{2,}(?P<amt>(?:[A-Z]{3}\s?|[$€£৳₹]\s?)?-?[\d.,]*\d)\s*$")


def _find_line_items(lines: list[str]) -> list[LineItem]:
    header_idx = None
    for i, ln in enumerate(lines):
        low = ln.lower()
        if re.search(r"\b(description|item|particulars|product)\b", low) and re.search(r"\b(qty|quantity|units?|rate|price|amount|total)\b", low):
            header_idx = i
            break
    if header_idx is None:
        # Receipts often have no column header. Accept clearly separated
        # description/amount rows before the subtotal, requiring at least
        # two item-like rows to avoid treating arbitrary prose as line items.
        receipt_items: list[LineItem] = []
        for ln in lines:
            s = ln.strip()
            if (LABEL_SUBTOTAL.search(s) or LABEL_TOTAL_STRONG.search(s)
                    or LABEL_TOTAL_WEAK.search(s) or LABEL_TAX.search(s)
                    or LABEL_SHIPPING.search(s) or LABEL_DISCOUNT.search(s)
                    or LABEL_OTHER_CHARGES.search(s)):
                break
            m = LINE_DESC_AMT.match(s)
            if m:
                amount = parse_amount(m["amt"])
                description = m["desc"].strip(" -|")
                if amount is not None and re.search(r"[A-Za-z]{2,}", description):
                    qty = price = None
                    q = _QTY_AT.search(description)
                    if q:
                        qty, price = parse_amount(q["qty"]), parse_amount(q["price"])
                        description = description[:q.start()].strip(" -|") or description
                    receipt_items.append(LineItem(description=description, quantity=qty, unit_price=price, amount=amount))
        return receipt_items if len(receipt_items) >= 2 else []
    items: list[LineItem] = []
    for ln in lines[header_idx + 1:]:
        s = ln.strip()
        if not s:
            continue
        summary_label = LABEL_SUBTOTAL.search(s) or LABEL_TOTAL_STRONG.search(s) or LABEL_TOTAL_WEAK.search(s) or LABEL_TAX.search(s)
        charge_label = LABEL_SHIPPING.search(s) or LABEL_DISCOUNT.search(s) or LABEL_OTHER_CHARGES.search(s)
        if summary_label or (charge_label and not _is_item_row(s)) or re.search(r"^(notes?|terms|payment|bank|thank)", s, re.I):
            break
        if s.startswith("---"):
            continue
        m = LINE_FULL.match(s)
        if m:
            qty, price, amt = parse_amount(m["qty"]), parse_amount(m["price"]), parse_amount(m["amt"])
            if amt is not None:
                items.append(LineItem(description=m["desc"].strip(" -|"), quantity=qty, unit_price=price, amount=amt))
                continue
        m = LINE_DESC_AMT.match(s)
        if m and parse_amount(m["amt"]) is not None:
            items.append(LineItem(description=m["desc"].strip(" -|"), amount=parse_amount(m["amt"])))
    return items


def extract_invoice_rules(text: str) -> InvoiceData:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.startswith("--- Page")]
    inv = InvoiceData()
    conf: dict[str, float] = {}

    num, c = find_invoice_number("\n".join(lines))
    if num:
        inv.invoice_number, conf["invoice_number"] = num, c
    d1, d2 = _find_dates("\n".join(lines))
    if d1:
        inv.invoice_date, conf["invoice_date"] = d1
    if d2:
        inv.due_date, conf["due_date"] = d2
    sup, c = _find_supplier(lines)
    if sup:
        inv.supplier_name, conf["supplier_name"] = sup, c
    cus, c = _find_customer(lines)
    if cus:
        inv.customer_name, conf["customer_name"] = cus, c
    cur, c = _find_currency(text)
    if cur:
        inv.currency, conf["currency"] = cur, c
    for field, (val, c) in _find_totals(lines).items():
        setattr(inv, field, val)
        conf[field] = c
    inv.line_items = _find_line_items(lines)
    if inv.line_items:
        conf["line_items"] = 0.8
    inv.field_confidence = conf
    inv.compute_missing()
    return inv


def is_confident(inv: InvoiceData, threshold: float = 0.75) -> bool:
    """Rules result is trusted without calling the LLM only if the key fields were found with labels AND the maths adds up."""
    needed = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "total"]
    if any(inv.field_confidence.get(f, 0) < threshold for f in needed):
        return False
    if inv.subtotal is not None and inv.tax is not None and abs(inv.subtotal + inv.tax + (inv.shipping or 0) + (inv.other_charges or 0) - (inv.discount or 0) - inv.total) > 0.02:
        return False
    return True
