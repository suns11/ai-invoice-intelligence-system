import pytest

from app.utils.text import normalize_date, normalize_key, parse_amount


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", 1234.56), ("$1,234.56", 1234.56), ("1.234,56", 1234.56), ("12,50", 12.5), ("1,234", 1234.0),
    ("EUR 99.00", 99.0), ("(45.00)", -45.0), ("1 234,50", 1234.5), ("abc", None), ("", None), (None, None),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


def test_normalize_date_formats():
    assert normalize_date("2026-03-12") == ("2026-03-12", False)
    assert normalize_date("12 Mar 2026") == ("2026-03-12", False)
    assert normalize_date("March 12, 2026") == ("2026-03-12", False)
    assert normalize_date("25/03/2026") == ("2026-03-25", False)
    iso, ambiguous = normalize_date("03/04/2026")
    assert ambiguous is True and iso
    assert normalize_date("not a date")[0] is None


def test_normalize_key():
    assert normalize_key(" INV-001 ") == normalize_key("inv 001") == "inv001"
    assert normalize_key("") is None
