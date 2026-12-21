import pandas as pd

from app.schemas.invoice import InvoiceData
from app.services.pipeline import _looks_like_invoice
from app.services.tabular import parse_sheet


def parse(rows):
    return parse_sheet("s", pd.DataFrame(rows))


def test_plain_total_one_row_per_invoice():
    a, b = parse([["Invoice Number", "Description", "Total"], ["INV-001", "Consulting", "125"], ["INV-002", "Design", "250"]])
    assert (a.total, b.total) == (125, 250)


def test_total_and_amount_columns():
    (inv,) = parse([["Invoice Number", "Description", "Amount", "Total"], ["A1", "x", "10", "30"], ["A1", "y", "20", "30"]])
    assert inv.total == 30 and [li.amount for li in inv.line_items] == [10, 20]


def test_differing_line_totals_are_not_summed_into_a_total():
    (inv,) = parse([["Invoice Number", "Description", "Total"], ["A1", "x", "10"], ["A1", "y", "20"]])
    assert inv.total is None and [li.amount for li in inv.line_items] == [10, 20]


def test_amount_alone_is_not_an_invoice():
    assert not _looks_like_invoice(InvoiceData(total=500), "Balance 500")
    assert _looks_like_invoice(InvoiceData(total=500), "Cash receipt total 500")


def test_total_only_on_last_line():
    (inv,) = parse([["Invoice Number", "Description", "Qty", "Unit Price", "Total"], ["A1", "x", "2", "1.5", ""], ["A1", "y", "1", "5", "8"]])
    assert inv.total == 8


def test_line_totals_with_tax_stay_line_amounts():
    (inv,) = parse([["Invoice Number", "Description", "Qty", "Unit Price", "Total"], ["A1", "x", "2", "10", "23"], ["A1", "y", "1", "5", "5.75"]])
    assert inv.total is None and [li.amount for li in inv.line_items] == [23, 5.75]
