# Architecture

```mermaid
flowchart LR
  U[Browser<br/>React UI] -->|REST + polling| API[FastAPI API]
  API -->|save file, create row, enqueue| DB[(SQLite / PostgreSQL)]
  API --> Q[[Job queue<br/>persisted in jobs table]]
  Q --> W[Worker threads x N]
  W --> P1[1 Read file<br/>PyMuPDF text / Tesseract OCR / pandas]
  P1 --> P2[2 Segment pages<br/>one segment per invoice]
  P2 --> P3{3 Extract fields}
  P3 -->|labels found + maths ok| R[Rules extractor]
  P3 -->|uncertain| L[Gemini LLM + JSON schema]
  L --> G[Grounding guard<br/>drops values not in the text]
  R --> V
  G --> V[4 Validate<br/>missing / numeric / dates / line maths / totals]
  V --> X[5 Reconcile<br/>duplicates, PDF-PDF, PDF-Excel]
  X --> I[6 Index<br/>chunks + embeddings]
  I --> DB
  W --> DB
  API -->|keyword + vector search| DB
```

## Design decisions

| Decision | Why |
|---|---|
| **FastAPI (Python)** instead of NestJS | OCR (Tesseract), PyMuPDF, pandas and the Gemini SDK are Python-native; one language for the whole pipeline. |
| **Persistent DB-backed queue + worker threads** instead of Redis/BullMQ | Zero extra infrastructure to run the demo, jobs survive restarts (re-queued on start-up), `upload` returns in milliseconds. `JobQueue` is a small interface: replace it with Redis + RQ/Celery for multi-machine scale; `run_pipeline(doc_id)` does not change. |
| **Rules first, LLM only when unsure (`EXTRACTOR=auto`)** | Most clean documents are solved in milliseconds for free; the LLM is used only for hard layouts, which cuts latency and cost for the 1000-page workload. |
| **Grounding guard** | Every LLM value must be traceable to the OCR/PDF text; anything else is set to `null` and noted. This implements "do not invent values". |
| **Per-invoice segmentation** | A 1000-page PDF holds many invoices; each is extracted separately, so nothing is silently truncated. |
| **Spreadsheets are parsed from cells, not by the LLM** | Exact values, no hallucination, instant, handles 30k+ rows. |
| **SQLAlchemy with SQLite default, PostgreSQL via `DATABASE_URL`** | Runs anywhere; production uses Postgres (docker-compose). |
| **Embeddings stored in the DB, cosine search with numpy** | No extra service for the assignment. `local` provider works offline (hashing n-grams: typo-tolerant, *not* truly semantic); `gemini` provider gives real semantic vectors. For millions of chunks switch to pgvector/Qdrant. |
| **Security** | Extension + magic-byte check, size limit, random server-side file names (no path traversal), optional `X-API-Key`, CORS allow-list, rate limiting, security headers, prompt-injection instruction in the LLM prompt, parameterised SQL (ORM). |

## Scalability notes
* Horizontal: run several API/worker processes against PostgreSQL and swap the queue for Redis.
* Large PDFs: pages are processed one at a time (constant memory); OCR only for pages without a text layer.
* LLM calls for many invoices in one file run concurrently (`LLM_CONCURRENCY`) with retries/back-off and a rules fallback.
