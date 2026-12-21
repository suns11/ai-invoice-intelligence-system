# Review and repair notes

The project was reviewed against the included SQLite database and original files in `uploads/`.

## Repairs applied

- Spreadsheet processing now combines invoice summary rows with line-item rows by invoice number. The previous pipeline treated the line-items worksheet as three additional incomplete invoices.
- Labelled source amounts override model amounts when the deterministic extractor finds them with sufficient confidence.
- LLM schema and parsing now include `discount` and `other_charges`.
- Validation checks shipping, discount and other charges in the printed-total equation and validates all amount fields for invalid/negative values.
- Cross-document comparison includes shipping, discount and other charges.
- Headerless receipts can yield line items when multiple clear description/amount rows are present.
- Clear all-caps supplier headings are assigned a more appropriate confidence score.
- A readable non-invoice image gets a `NO_INVOICE_DETECTED` warning and completed status, rather than being incorrectly shown as an invoice requiring manual review.

## Included database after reprocessing

The included `data/documents.db` was rebuilt from the original files in `uploads/` using the repaired pipeline.

- The Northstar invoice extracts subtotal 197.00, tax 15.76, shipping 7.00 and total 219.76. Its arithmetic is correct. It remains flagged because the same invoice was uploaded twice (duplicate detection is intentionally retained).
- The sample workbook produces three invoices, each with its two matching line items. The second identical workbook is flagged as a duplicate.
- `valu change.png` prints subtotal 34.96, sales tax 2.45 and total 40.00. The printed values do not reconcile (difference 2.59); this is intentionally flagged and no amount is altered.
- The receipt image for invoice 0418 extracts the three printed item amounts and subtotal 34.96. It still asks for review because the date is ambiguous (`06/03/2026`) and customer name is absent.
- `Test-PDF-Files.png` is a screenshot describing sample PDF files, not an invoice. It is completed with a visible warning, not marked as an invoice needing review.

## Verification

- Backend test suite: **101 passed**.
- Frontend API defaults and Vite's development port are aligned with the local backend/frontend ports (`8100` and `5174`). A fresh frontend dependency install/build could not be completed in this review environment because `npm ci` timed out; the package lock is unchanged. Run `npm ci` then `npm run build` locally to verify the UI bundle.
- The `.env` file is deliberately not included. Copy your own `.env` into the project root after extracting the ZIP; do not share API keys.
