# AI-Powered Document Intelligence System

Upload invoices, receipts, scans and spreadsheets -> text/OCR -> structured extraction -> validation -> search, with a React review UI.

| Task | Where |
|---|---|
| 1 Document processing | `app/services/document_processor.py`, `ocr.py`, `tabular.py` |
| 2 AI extraction | `rules_extractor.py`, `llm_extractor.py`, `grounding.py`, `extractor.py`, prompt: `app/prompts/` |
| 3 Validation | `validator.py` (pure rules), `reconciliation.py` (duplicates, PDF-PDF, PDF-Excel) |
| 4 REST API + background jobs | `app/routers/*`, `app/services/queue.py`, `pipeline.py` |
| 5 Database + search | `app/models.py`, `search.py`, `embeddings.py`, `docs/DATABASE.md` |
| 6 Frontend | `frontend/` (React + Vite) |
| 7 Tests + evaluation | `tests/` (101 tests), `evaluation/` |

## Setup

**Requirements:** Python 3.11+, Node 18+, [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (`sudo apt install tesseract-ocr` / `brew install tesseract` / Windows installer).

```bash
# backend
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # add GEMINI_API_KEY for AI extraction (optional)
uvicorn app.main:app --host 127.0.0.1 --port 8100 --reload  # http://127.0.0.1:8100/docs

# frontend (second terminal)
cd frontend && npm ci && npm run dev                # http://127.0.0.1:5174
```
Or everything with PostgreSQL: `docker compose up --build` (UI on :8080, API on :8000).

Without `GEMINI_API_KEY` the system runs fully offline with the rule-based extractor. With a key, `EXTRACTOR=auto` calls the LLM only when the rules are unsure; `EXTRACTOR=llm` always uses it (rules are the fallback if the API fails).

## API (full docs at `/docs`)

| Method & path | Purpose |
|---|---|
| `POST /documents/upload` | One or many files (`files` field). Returns 202 immediately; processing runs in the background |
| `GET /documents/{id}/status` | Stage + progress (polled by the UI) |
| `GET /documents/{id}` | Extracted invoices, confidence, validation issues |
| `GET /documents` | List with filters: status, needs_review, file_type, supplier, invoice_number, date range, total range, pagination |
| `GET /documents/search?q=&mode=hybrid\|keyword\|semantic` | Search (same filters supported) |
| `PUT /invoices/{id}/correct` | Manual correction (partial); re-validates, writes audit trail |
| `POST /invoices/{id}/approve` | Accept a flagged record as-is |
| `POST /documents/{id}/reprocess`, `POST /documents/reprocess-failed` | Re-queue failed jobs |
| `GET /documents/{id}/text`, `/events`, `/file`; `DELETE /documents/{id}` | Raw text, processing history, original file, removal |
| `GET /reconciliations`, `POST /reconciliations/rebuild` | PDF-PDF / PDF-Excel cross verification |
| `GET /stats`, `GET /health` | Metrics, liveness |

## Validation rules (Task 3)
Missing required/optional fields - negative / NaN / absurd amounts - invalid, future or inverted dates - unknown currency - `qty x price = amount` per line - lines sum vs subtotal - `subtotal + tax + shipping + other charges - discount = total` (±0.02) - tax larger than subtotal - low extraction confidence - duplicate invoice (same supplier + number, inside or across files) - PDF-vs-Excel / PDF-vs-PDF value mismatches. Any error (or low confidence) sets `needs_review`; approving or correcting a record re-evaluates it.


### Spreadsheet behavior
When a workbook has an invoice summary sheet and a separate line-items sheet, rows are joined by invoice number. A product row is not treated as a separate invoice. Receipt layouts without a table header can still produce line items when multiple clear description/amount rows are present.

### Amount integrity
Labelled amounts printed in the source document take precedence over model-generated values. Subtotal, tax, shipping, discount, other charges and total are stored independently. The system never changes a printed amount to force the arithmetic to balance; it reports a mismatch instead. Missing/non-invoice documents receive a visible `NO_INVOICE_DETECTED` warning and are not incorrectly marked as invoices needing review.

## Tests and evaluation
```bash
pytest -q                                   # 101 tests: OCR, PDF, spreadsheets, extraction, LLM (mocked), validation, API, failure scenarios, regressions
python -m evaluation.generate_dataset       # labeled synthetic dataset (63 files)
python -m evaluation.run_eval               # runs the real pipeline, writes evaluation/EVALUATION_REPORT.md + results.json
```
Measured results (rule-based mode, this machine) are in [`evaluation/EVALUATION_REPORT.md`](evaluation/EVALUATION_REPORT.md). Headline: 100% field accuracy on digital PDFs/scans/spreadsheets, 100% success rate on valid files, 100% graceful handling of corrupt files, 100% detection of injected errors; poor-quality photos are the weak spot (that is where the LLM path should help and where documents are correctly routed to manual review). The LLM path itself was **not** measured - add your key and re-run.

## Sample files and test output
* `samples/` - real files for a quick demo: a digital invoice PDF, a two-sheet workbook (headers + line items), two receipts (`receipt_0419_total_mismatch.png` prints a total that does not equal subtotal + tax, so it is correctly flagged), and a screenshot that is not an invoice (reported with a `NO_INVOICE_DETECTED` warning).
* `evaluation/TEST_RESULTS.txt` - saved `pytest -v` output; `evaluation/EVALUATION_REPORT.md` + `results.json` - measured metrics.

## Submission checklist
| Deliverable | Where |
|---|---|
| Git repository | `git init && git add . && git commit -m "AI document intelligence system"`, then push (`.gitignore` is ready) |
| README + setup | this file |
| Architecture diagram + DB schema | `docs/ARCHITECTURE.md` (Mermaid), `docs/DATABASE.md` |
| Backend API + frontend | `app/`, `frontend/` |
| PDF / image / Excel / CSV pipelines | `app/services/document_processor.py`, `ocr.py`, `tabular.py`, `pipeline.py` |
| Automated tests + results | `tests/`, `evaluation/TEST_RESULTS.txt` |
| Evaluation report (measured) | `evaluation/EVALUATION_REPORT.md` |
| Recorded walkthrough | record it yourself using `docs/WALKTHROUGH_SCRIPT.md` |
| AI prompts + AI-assisted-development disclosure | `app/prompts/`, `docs/PROMPTS_AND_AI_DISCLOSURE.md` |

## Known limitations (honest list)
* Evaluation data is synthetic (3 clean layouts). Real invoices will score lower; build a real labeled set before trusting the numbers.
* Queue is DB-backed worker threads, not Redis/BullMQ (see `docs/ARCHITECTURE.md` for the upgrade path).
* `local` embeddings are typo-tolerant n-gram vectors, not true semantics; use `EMBEDDING_PROVIDER=gemini` (or pgvector) for real semantic search.
* Keyword search uses SQL `LIKE`; use PostgreSQL full-text (`tsvector`) for very large corpora.
* Hand-written/handwritten receipts, rotated multi-column scans and non-English text need extra OCR languages (`OCR_LANG`).

Docs: [Architecture](docs/ARCHITECTURE.md) - [Database](docs/DATABASE.md) - [Prompts & AI disclosure](docs/PROMPTS_AND_AI_DISCLOSURE.md) - [Walkthrough script](docs/WALKTHROUGH_SCRIPT.md)
