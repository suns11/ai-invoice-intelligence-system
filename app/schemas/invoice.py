from typing import Optional

from pydantic import BaseModel, Field

CORE_FIELDS = [
    "invoice_number", "invoice_date", "supplier_name", "customer_name",
    "subtotal", "tax", "total", "currency",
]
SCALAR_FIELDS = CORE_FIELDS + ["due_date"]
NUMERIC_FIELDS = ["subtotal", "tax", "shipping", "discount", "other_charges", "total"]


class LineItem(BaseModel):
    description: Optional[str] = None
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None


class InvoiceData(BaseModel):
    """Structured result. Unknown values are None - never guessed."""
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None       # ISO 8601 (YYYY-MM-DD)
    due_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    currency: Optional[str] = None           # ISO 4217 code
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    shipping: Optional[float] = None
    discount: Optional[float] = None
    other_charges: Optional[float] = None
    total: Optional[float] = None
    line_items: list[LineItem] = Field(default_factory=list)

    field_confidence: dict[str, float] = Field(default_factory=dict)  # 0..1 per field
    missing_fields: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    def compute_missing(self) -> None:
        self.missing_fields = [f for f in CORE_FIELDS if getattr(self, f) in (None, "")]
        if not self.line_items:
            self.missing_fields.append("line_items")


class InvoiceCorrectionRequest(BaseModel):
    """Partial update. Only the fields that are sent are changed."""
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    currency: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    shipping: Optional[float] = None
    discount: Optional[float] = None
    other_charges: Optional[float] = None
    total: Optional[float] = None
    line_items: Optional[list[LineItem]] = None
