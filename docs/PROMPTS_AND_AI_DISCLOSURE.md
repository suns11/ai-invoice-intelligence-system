# AI prompts and AI-assisted development disclosure

## Runtime prompt (document extraction)
The exact prompt sent to the LLM lives in [`app/prompts/invoice_extraction.md`](../app/prompts/invoice_extraction.md).
Key points: copy values exactly, return `null` when unsure, never calculate totals, ISO dates, per-field confidence,
treat document text as untrusted (prompt-injection guard), JSON-only output validated against a schema.
Defence in depth: the response is parsed with strict types and then passed through `app/services/grounding.py`.

## AI-assisted development
* The first prototype (upload endpoint, basic PDF/OCR/Excel extraction, SQLite storage and a Gemini call) was written by the candidate.
* **This version was built with Claude (Anthropic) as a pair-programmer:** validation rules, reconciliation, job queue,
  hybrid search, React UI, tests, the synthetic dataset generator and the evaluation harness were generated with AI
  assistance and then run and checked: the full test-suite and the evaluation script were executed and the reported
  numbers come from those runs (`evaluation/results.json`).
* Not verified by the assistant: the live Gemini API path (no API key / network in its sandbox). It is covered by mocked tests only;
  run `python -m evaluation.run_eval` with your key to measure it.

## Later AI-assisted changes (Claude)
* Fixed how a CSV/Excel "Total" column is read next to line items.
* Stricter duplicate matching when a supplier is missing, and better non-invoice detection.
* OCR health check now runs Tesseract and checks its language data.
* Frontend: new theme, upload guide, quick filters, plain-language issues, CSV export, mobile layout fix.
* Added regression tests and a large-PDF load test (`evaluation/LOAD_TEST.md`).
* A second AI assistant (GPT) was used to review and compare versions.
