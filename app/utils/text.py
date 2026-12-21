import re
from datetime import datetime

from dateutil import parser as dateparser

_CURRENCY_WORDS = r"(?:USD|EUR|GBP|BDT|INR|CAD|AUD|JPY|CNY|AED|SGD|CHF|SAR|PKR|MYR|THB|Tk\.?|Rs\.?)"


def normalize_key(value: str | None) -> str | None:
    """Lower-case alphanumerics only: 'INV-001 ' == 'inv 001'."""
    if not value:
        return None
    key = re.sub(r"[^a-z0-9]", "", value.casefold())
    return key or None


def normalize_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (value or "").casefold())).strip()


def parse_amount(raw: str | None) -> float | None:
    """'$1,234.50' -> 1234.5 ; '1.234,50' -> 1234.5 ; '(45.00)' -> -45.0 ; returns None if not a number."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(_CURRENCY_WORDS, "", s, flags=re.I)
    s = re.sub(r"[^\d,.\s]", "", s).strip().replace(" ", "")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):      # 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:                                # 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        if len(tail) == 3 and head and "," not in head and len(head) <= 3 or s.count(",") > 1:
            s = s.replace(",", "")           # 1,234 / 1,234,567 -> thousands
        elif len(tail) == 2 or len(tail) == 1:
            s = head.replace(",", "") + "." + tail   # 12,50 -> 12.50
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        value = float(s)
    except ValueError:
        return None
    return -value if negative else value


def money_variants(value: float) -> list[str]:
    """All the ways a number is usually printed - used to verify a value really appears in the source text."""
    v = abs(value)
    out = {f"{v:,.2f}", f"{v:.2f}", f"{v:,.2f}".replace(",", " "),
           f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
           f"{v:.2f}".replace(".", ",")}
    if float(v).is_integer():
        out |= {f"{int(v):,}", str(int(v))}
    return list(out)


_DATE_PATTERNS = [
    r"\d{4}-\d{1,2}-\d{1,2}",
    r"\d{1,2}\s+[A-Za-z]{3,9}\.?,?\s+\d{4}",
    r"[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}",
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}",
]
DATE_REGEX = "(?:" + "|".join(_DATE_PATTERNS) + ")"


def normalize_date(raw: str | None) -> tuple[str | None, bool]:
    """Return (ISO date, ambiguous). Ambiguous = day/month order could not be determined."""
    if not raw:
        return None, False
    raw = raw.strip().rstrip(".,")
    ambiguous = False
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", raw)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a <= 12 and b <= 12 and a != b:
            ambiguous = True
        dayfirst = a > 12 or (a <= 12 and b <= 12)  # default to DD/MM when ambiguous
        try:
            return dateparser.parse(raw, dayfirst=dayfirst).date().isoformat(), ambiguous
        except (ValueError, OverflowError):
            return None, False
    try:
        return dateparser.parse(raw, dayfirst=False, default=datetime(1900, 1, 1)).date().isoformat(), False
    except (ValueError, OverflowError):
        return None, False


def is_valid_iso_date(value: str | None) -> bool:
    if not value:
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False
