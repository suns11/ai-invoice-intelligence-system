# Evaluation report (measured, auto-generated)

- Extraction mode used for this run: **rule-based only (no LLM key configured)** (`EXTRACTOR=auto`)
- Dataset: **63 files**, **127 labeled invoices**, 337 labeled line items (synthetic, 3 layouts; see `evaluation/generate_dataset.py`).

## Extraction accuracy

- Invoice recall (invoice found at all): **96.1%**
- Field accuracy (all 9 fields): **95.3%**
- Line-item amount accuracy: **94.1%**

| Field | Accuracy % |
|---|---|
| invoice_number | 96.1 |
| invoice_date | 96.1 |
| due_date | 95.3 |
| supplier_name | 96.1 |
| customer_name | 93.7 |
| currency | 94.5 |
| subtotal | 93.7 |
| tax | 96.1 |
| total | 96.1 |

| Input category | Field accuracy % |
|---|---|
| digital_pdf | 100.0 |
| scanned_pdf | 100.0 |
| image_png | 87.5 |
| image_jpg_poor | 37.5 |
| xlsx | 100.0 |
| csv | 100.0 |
| xlsx_lines | 100.0 |
| validation_error | 100.0 |
| duplicate | 100.0 |
| cross_check | 100.0 |

## Reliability

- Document success rate (valid files processed without failure): **100.0%**
- Document failure rate (valid files that failed): **0.0%**
- Corrupted / blank / empty files rejected gracefully with an error (no crash): **100.0%** of 5

## Validation

- Injected errors (wrong total, wrong line, duplicate, PDF-vs-Excel mismatch) detected: **100.0%** of 11
- Clean documents wrongly flagged for review: **17.0%** of 47 (poor_00.jpg, poor_01.jpg, poor_02.jpg, image_04.png, poor_04.jpg, poor_05.jpg, poor_06.jpg, poor_07.jpg)

## Processing time (per document, single worker, this machine)

- Average **266 ms**, p50 35 ms, p95 763 ms; throughput 222.6 docs/min (17.0 s total)

| Category | Avg ms |
|---|---|
| digital_pdf | 32 |
| scanned_pdf | 607 |
| image_png | 521 |
| image_jpg_poor | 749 |
| xlsx | 60 |
| csv | 31 |
| xlsx_lines | 42 |
| validation_error | 18 |
| duplicate | 21 |
| cross_check | 34 |
| corrupt | 134 |

## Honest limitations

- The dataset is synthetic and uses clean fonts and only three layouts, so real-world accuracy will be lower, especially for scans.
- Rule-based numbers do not represent the LLM. Run `python -m evaluation.run_eval` with `GEMINI_API_KEY` set and `EXTRACTOR=llm` to measure the AI path.
- Time excludes network latency of the LLM and was measured on a single worker; the API runs several workers in parallel.
