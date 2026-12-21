"""Run the real pipeline on the labeled dataset and write measured metrics.

    python -m evaluation.generate_dataset
    python -m evaluation.run_eval            # uses EXTRACTOR / GEMINI_API_KEY from your environment / .env
Outputs evaluation/results.json and evaluation/EVALUATION_REPORT.md
"""
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="docintel_eval_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/eval.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Document, Invoice, ValidationIssue  # noqa: E402
from app.services.file_checks import file_type_for  # noqa: E402
from app.services.llm_extractor import llm_available  # noqa: E402
from app.services.pipeline import run_pipeline, upload_path  # noqa: E402
from app.utils.text import normalize_key  # noqa: E402

FIELDS = ["invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]


def same(field, got, want):
    if got is None:
        return False
    if field in ("subtotal", "tax", "total"):
        return abs(float(got) - float(want)) <= 0.01
    return str(got).strip().casefold() == str(want).strip().casefold()


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def percentile(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None


def main(dataset: Path):
    init_db()
    labels = json.loads((dataset / "labels.json").read_text())
    per_field = defaultdict(lambda: [0, 0])
    per_cat_field = defaultdict(lambda: [0, 0])
    li = [0, 0]
    inv_expected = inv_found = 0
    rows, times_by_cat = [], defaultdict(list)
    t_all = time.perf_counter()
    for item in labels:
        src = dataset / item["file"]
        doc_id, ext = str(uuid.uuid4()), src.suffix.lower()
        shutil.copy(src, upload_path(doc_id, ext))
        with session_scope() as s:
            s.add(Document(id=doc_id, filename=src.name, file_type=file_type_for(ext), extension=ext, size_bytes=src.stat().st_size, status="queued"))
        t0 = time.perf_counter()
        run_pipeline(doc_id)
        ms = (time.perf_counter() - t0) * 1000
        times_by_cat[item["category"]].append(ms)
        with session_scope() as s:
            doc = s.get(Document, doc_id)
            invs = list(s.scalars(select(Invoice).where(Invoice.document_id == doc_id)))
            codes = {i.code for i in s.scalars(select(ValidationIssue).where(ValidationIssue.document_id == doc_id))}
            got_by_key = {normalize_key(i.invoice_number): i for i in invs if i.invoice_number}
            row = {"file": item["file"], "category": item["category"], "status": doc.status, "ms": round(ms), "codes": sorted(codes),
                   "expect": item["expect"], "expect_codes": item["expect_codes"], "needs_review": doc.needs_review,
                   "mode": doc.extraction_mode, "ocr_conf": doc.ocr_confidence}
            for want in item["invoices"]:
                inv_expected += 1
                got = got_by_key.get(normalize_key(want["invoice_number"]))
                if got:
                    inv_found += 1
                for f in FIELDS:
                    ok = bool(got) and same(f, getattr(got, f), want[f])
                    per_field[f][0] += ok; per_field[f][1] += 1
                    per_cat_field[item["category"]][0] += ok; per_cat_field[item["category"]][1] += 1
                for idx, w in enumerate([] if item["category"] in ("xlsx", "csv", "cross_check") else want["line_items"]):   # registers carry no line items
                    li[1] += 1
                    if got and idx < len(got.line_items or []) and abs((got.line_items[idx].get("amount") or -1) - w["amount"]) <= 0.01:
                        li[0] += 1
            rows.append(row)
    wall = time.perf_counter() - t_all

    ok_docs = [r for r in rows if r["expect"] == "ok"]
    fail_docs = [r for r in rows if r["expect"] == "fail"]
    processed = sum(r["status"] in ("completed", "needs_review") for r in ok_docs)
    handled = sum(r["status"] == "failed" for r in fail_docs)
    clean = [r for r in ok_docs if not r["expect_codes"]]
    clean_flagged = [r for r in clean if r["needs_review"]]
    injected = [r for r in ok_docs if r["expect_codes"]]
    detected = [r for r in injected if set(r["expect_codes"]) & set(r["codes"])]
    all_ms = [r["ms"] for r in rows]
    result = {
        "mode": {"extractor": settings.EXTRACTOR, "llm_used": llm_available() and settings.EXTRACTOR != "rules", "model": settings.GEMINI_MODEL if llm_available() else None},
        "dataset": {"files": len(rows), "invoices": inv_expected, "line_items": li[1]},
        "extraction": {"invoice_recall_pct": pct(inv_found, inv_expected),
                       "field_accuracy_pct": {f: pct(*per_field[f]) for f in FIELDS},
                       "field_accuracy_overall_pct": pct(sum(v[0] for v in per_field.values()), sum(v[1] for v in per_field.values())),
                       "line_item_amount_accuracy_pct": pct(*li),
                       "by_category_pct": {c: pct(*v) for c, v in per_cat_field.items()}},
        "reliability": {"document_success_rate_pct": pct(processed, len(ok_docs)), "document_failure_rate_pct": pct(len(ok_docs) - processed, len(ok_docs)),
                        "bad_files_rejected_gracefully_pct": pct(handled, len(fail_docs)), "bad_files": len(fail_docs)},
        "validation": {"injected_error_detection_pct": pct(len(detected), len(injected)), "injected_cases": len(injected),
                       "clean_documents_flagged_for_review_pct": pct(len(clean_flagged), len(clean)), "clean_documents": len(clean),
                       "false_flags": [r["file"] for r in clean_flagged]},
        "performance": {"total_wall_s": round(wall, 1), "docs_per_min": round(60 * len(rows) / wall, 1),
                        "avg_ms": round(statistics.mean(all_ms)), "p50_ms": round(percentile(all_ms, 50)), "p95_ms": round(percentile(all_ms, 95)),
                        "avg_ms_by_category": {c: round(statistics.mean(v)) for c, v in times_by_cat.items()}},
        "documents": rows,
    }
    (ROOT / "evaluation" / "results.json").write_text(json.dumps(result, indent=1))
    (ROOT / "evaluation" / "EVALUATION_REPORT.md").write_text(render(result))
    print(render(result))


def render(r) -> str:
    e, rel, v, p = r["extraction"], r["reliability"], r["validation"], r["performance"]
    mode = "AI (LLM) + rules" if r["mode"]["llm_used"] else "rule-based only (no LLM key configured)"
    lines = [
        "# Evaluation report (measured, auto-generated)", "",
        f"- Extraction mode used for this run: **{mode}** (`EXTRACTOR={r['mode']['extractor']}`)",
        f"- Dataset: **{r['dataset']['files']} files**, **{r['dataset']['invoices']} labeled invoices**, {r['dataset']['line_items']} labeled line items "
        "(synthetic, 3 layouts; see `evaluation/generate_dataset.py`).", "",
        "## Extraction accuracy", "", f"- Invoice recall (invoice found at all): **{e['invoice_recall_pct']}%**",
        f"- Field accuracy (all 9 fields): **{e['field_accuracy_overall_pct']}%**",
        f"- Line-item amount accuracy: **{e['line_item_amount_accuracy_pct']}%**", "", "| Field | Accuracy % |", "|---|---|"]
    lines += [f"| {f} | {a} |" for f, a in e["field_accuracy_pct"].items()]
    lines += ["", "| Input category | Field accuracy % |", "|---|---|"] + [f"| {c} | {a} |" for c, a in e["by_category_pct"].items()]
    lines += ["", "## Reliability", "",
              f"- Document success rate (valid files processed without failure): **{rel['document_success_rate_pct']}%**",
              f"- Document failure rate (valid files that failed): **{rel['document_failure_rate_pct']}%**",
              f"- Corrupted / blank / empty files rejected gracefully with an error (no crash): **{rel['bad_files_rejected_gracefully_pct']}%** of {rel['bad_files']}", "",
              "## Validation", "",
              f"- Injected errors (wrong total, wrong line, duplicate, PDF-vs-Excel mismatch) detected: **{v['injected_error_detection_pct']}%** of {v['injected_cases']}",
              f"- Clean documents wrongly flagged for review: **{v['clean_documents_flagged_for_review_pct']}%** of {v['clean_documents']}"
              + (f" ({', '.join(v['false_flags'])})" if v["false_flags"] else ""), "",
              "## Processing time (per document, single worker, this machine)", "",
              f"- Average **{p['avg_ms']} ms**, p50 {p['p50_ms']} ms, p95 {p['p95_ms']} ms; throughput {p['docs_per_min']} docs/min ({p['total_wall_s']} s total)", "",
              "| Category | Avg ms |", "|---|---|"] + [f"| {c} | {t} |" for c, t in p["avg_ms_by_category"].items()]
    lines += ["", "## Honest limitations", "",
              "- The dataset is synthetic and uses clean fonts and only three layouts, so real-world accuracy will be lower, especially for scans.",
              "- Rule-based numbers do not represent the LLM. Run `python -m evaluation.run_eval` with `GEMINI_API_KEY` set and `EXTRACTOR=llm` to measure the AI path.",
              "- Time excludes network latency of the LLM and was measured on a single worker; the API runs several workers in parallel."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evaluation" / "dataset")
