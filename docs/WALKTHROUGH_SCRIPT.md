# Recording script (about 5 minutes)

1. **Intro (20 s)** - show the architecture diagram (`docs/ARCHITECTURE.md`).
2. **Start** - `uvicorn app.main:app --host 127.0.0.1 --port 8100 --reload` and `npm run dev` (in `frontend/`); open http://127.0.0.1:5174 and http://127.0.0.1:8100/docs.
3. **Upload** - first drag in everything from `samples/` (the workbook becomes 3 invoices with line items; `receipt_0419_total_mismatch.png` shows `TOTAL_MISMATCH`), then run `python -m evaluation.generate_dataset` and drag in files from `evaluation/dataset/`: `digital_00.pdf`, `scanned_00.pdf`, `poor_00.jpg`, `register_0.xlsx`, `register_0.csv`, `batch_20_invoices.pdf`, `corrupt.pdf`. Show live progress bars and the failed file with its error + **Retry**.
4. **Documents page** - filter by status / supplier / date range / total range, "Only needing review".
5. **Review screen** - open `err_total_0.pdf`: highlighted `TOTAL_MISMATCH`, confidence chips, side-by-side original. Fix the total -> **Save corrections** -> issue disappears; open *Processing history*.
6. **Duplicates & cross-check** - open `dup_0.pdf` (DUPLICATE_INVOICE), upload `crosscheck.xlsx` and show the **Overview -> Cross-document checks** table (PDF vs Excel mismatch).
7. **Search** - keyword (`Northwind`), semantic with a typo, hybrid with an invoice number.
8. **Tests & evaluation** - run `pytest -q`, then `python -m evaluation.run_eval` and open `evaluation/EVALUATION_REPORT.md`.
9. **Outro** - limitations (synthetic data, LLM path to be measured with a key) and scaling plan.
