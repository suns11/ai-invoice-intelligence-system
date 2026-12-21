# Large-PDF load test (2026-12-21)
Machine: 1 CPU core sandbox, SQLite, rule-based extraction, local embeddings. One run each, clean synthetic pages.

| File | Pages | Time | Invoices found |
|---|---|---|---|
| Digital text PDF | 1000 | 2.0 s | 1000 |
| Scanned image PDF | 50 | 12.1 s | 50 |

Projection, not measured: 1000 scanned pages would take about 4 minutes, and a file like this would be about 29 MB.
The upload limit is `MAX_UPLOAD_MB=50` by default. Not tested: LLM mode, concurrent users, noisy scans.
