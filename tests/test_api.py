"""Tasks 3-5 end to end through the REST API (background worker, DB, search, corrections, failures)."""
import shutil

import pytest

from app.config import settings
from app.services.queue import job_queue
from evaluation import synth
from tests.conftest import upload, upload_and_wait


def pdf(tmp, inv, name="inv.pdf"):
    return synth.build_pdf([inv], tmp / name)


def test_upload_process_and_fetch_results(client, tmp, make_inv):
    inv = make_inv("A")
    r = upload(client, pdf(tmp, inv))
    assert r.status_code == 202
    item = r.json()["results"][0]
    assert item["accepted"] and item["status"] == "queued"
    job_queue.join()
    st = client.get(item["status_url"]).json()
    assert st["status"] in ("completed", "needs_review") and st["progress"] == 100
    doc = client.get(f"/documents/{item['document_id']}").json()
    got = doc["invoices"][0]
    assert got["invoice_number"] == inv["invoice_number"] and got["total"] == inv["total"]
    assert doc["status"] == "completed" and not doc["needs_review"]
    events = client.get(f"/documents/{doc['id']}/events").json()
    assert [e["stage"] for e in events][:2] == ["upload", "start"] and events[-1]["stage"] == "done"
    assert inv["invoice_number"] in client.get(f"/documents/{doc['id']}/text").json()["text"]


def test_multiple_files_in_one_request(client, tmp, make_inv):
    files = []
    for i in range(3):
        p = pdf(tmp, make_inv("B"), f"m{i}.pdf")
        files.append(("files", (p.name, p.read_bytes())))
    files.append(("files", ("notes.docx", b"nope")))
    body = client.post("/documents/upload", files=files).json()
    assert body["accepted"] == 3 and body["rejected"] == 1
    assert "Unsupported" in body["results"][3]["error"]
    job_queue.join()


def test_all_rejected_returns_400(client):
    r = client.post("/documents/upload", files=[("files", ("a.exe", b"MZ"))])
    assert r.status_code == 400


def test_corrupted_upload_fails_gracefully_then_reprocess(client, tmp):
    bad = tmp / "broken.pdf"
    bad.write_bytes(b"%PDF-1.7 truncated")
    doc = upload_and_wait(client, bad)
    assert doc["status"] == "failed" and doc["error"]
    r = client.post(f"/documents/{doc['id']}/reprocess")
    assert r.status_code == 200
    job_queue.join()
    assert client.get(f"/documents/{doc['id']}/status").json()["status"] == "failed"
    assert any(e["stage"] == "reprocess" for e in client.get(f"/documents/{doc['id']}/events").json())
    assert client.post("/documents/reprocess-failed").json()["requeued"] >= 1
    job_queue.join()


def test_reprocess_completed_requires_force_and_is_not_flagged_duplicate_of_itself(client, tmp, make_inv):
    doc = upload_and_wait(client, pdf(tmp, make_inv("A")))
    assert client.post(f"/documents/{doc['id']}/reprocess").status_code == 400
    assert client.post(f"/documents/{doc['id']}/reprocess?force=true").status_code == 200
    job_queue.join()
    again = client.get(f"/documents/{doc['id']}").json()
    assert not any(i["code"] == "DUPLICATE_INVOICE" for i in again["invoices"][0]["issues"])


def test_calculation_error_is_flagged(client, tmp, make_inv):
    inv = make_inv("A")
    inv["total"] = round(inv["total"] + 25.0, 2)  # printed total is wrong
    doc = upload_and_wait(client, pdf(tmp, inv))
    assert doc["status"] == "needs_review" and doc["needs_review"]
    assert "TOTAL_MISMATCH" in {i["code"] for i in doc["invoices"][0]["issues"]}


def test_duplicate_invoice_detected_in_both_documents(client, tmp, make_inv):
    inv = make_inv("A")
    first = upload_and_wait(client, pdf(tmp, inv, "one.pdf"))
    second = upload_and_wait(client, pdf(tmp, inv, "two.pdf"))
    assert second["needs_review"] and "DUPLICATE_INVOICE" in {i["code"] for i in second["invoices"][0]["issues"]}
    assert client.get(f"/documents/{first['id']}").json()["needs_review"]  # the earlier one is flagged too


def test_pdf_vs_excel_cross_verification(client, tmp, make_inv):
    a, b = make_inv("A"), make_inv("C")
    upload_and_wait(client, pdf(tmp, a, "a.pdf"))
    upload_and_wait(client, pdf(tmp, b, "b.pdf"))
    wrong = dict(b, total=round(b["total"] + 10, 2))
    xl = upload_and_wait(client, synth.write_xlsx([a, wrong], tmp / "reg.xlsx", split_sheets=False))
    assert xl["extraction_mode"] == "table" and xl["invoice_count"] == 2
    by_no = {i["invoice_number"]: i for i in xl["invoices"]}
    assert not by_no[a["invoice_number"]]["needs_review"]                      # matches its PDF
    assert "CROSS_MISMATCH" in {i["code"] for i in by_no[b["invoice_number"]]["issues"]}
    recs = client.get("/reconciliations").json()["results"]
    status = {r["invoice_number"]: r["status"] for r in recs}
    assert status[a["invoice_number"]] == "match" and status[b["invoice_number"]] == "mismatch"
    assert all(r["kind"] == "pdf-excel" for r in recs if r["invoice_number"] in (a["invoice_number"], b["invoice_number"]))


def test_multi_invoice_pdf_is_split(client, tmp, make_inv):
    invs = [make_inv("A"), make_inv("B"), make_inv("C")]
    doc = upload_and_wait(client, synth.build_pdf(invs, tmp / "batch.pdf"))
    assert doc["invoice_count"] == 3
    assert [i["invoice_number"] for i in doc["invoices"]] == [i["invoice_number"] for i in invs]


def test_csv_invoice_register(client, tmp, make_inv):
    invs = [make_inv("A") for _ in range(5)]
    doc = upload_and_wait(client, synth.write_csv(invs, tmp / "r.csv"))
    assert doc["invoice_count"] == 5 and {i["total"] for i in doc["invoices"]} == {i["total"] for i in invs}


def test_manual_correction_revalidates(client, tmp, make_inv):
    inv = make_inv("A")
    inv["total"] = round(inv["total"] + 25.0, 2)
    doc = upload_and_wait(client, pdf(tmp, inv))
    iid = doc["invoices"][0]["id"]
    r = client.put(f"/invoices/{iid}/correct", json={"total": round(inv["total"] - 25.0, 2)})
    assert r.status_code == 200
    out = r.json()["invoice"]
    assert out["review_status"] == "corrected" and not out["needs_review"] and out["field_confidence"]["total"] == 1.0
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "completed"
    audit = client.get(f"/invoices/{iid}/corrections").json()
    assert audit[0]["field"] == "total" and float(audit[0]["old_value"]) == inv["total"]
    assert client.put(f"/invoices/{iid}/correct", json={}).status_code == 400
    assert client.put("/invoices/999999/correct", json={"total": 1}).status_code == 404


def test_correction_can_introduce_and_report_new_error(client, tmp, make_inv):
    doc = upload_and_wait(client, pdf(tmp, make_inv("A")))
    iid = doc["invoices"][0]["id"]
    out = client.put(f"/invoices/{iid}/correct", json={"invoice_date": "31/02/2026"}).json()["invoice"]
    assert out["needs_review"] and "INVALID_DATE" in {i["code"] for i in out["issues"]}


def test_approve(client, tmp, make_inv):
    inv = make_inv("A")
    inv["tax"] = round(inv["tax"] + 3, 2)
    doc = upload_and_wait(client, pdf(tmp, inv))
    assert doc["needs_review"]
    r = client.post(f"/invoices/{doc['invoices'][0]['id']}/approve")
    assert r.json()["invoice"]["review_status"] == "approved" and not r.json()["invoice"]["needs_review"]


def test_search_keyword_semantic_hybrid_and_filters(client, tmp, make_inv):
    inv = make_inv("A", supplier_name="Zephyrion Quantum Fasteners Ltd")
    doc = upload_and_wait(client, pdf(tmp, inv))
    kw = client.get("/documents/search", params={"q": "Zephyrion", "mode": "keyword"}).json()
    assert kw["results"][0]["document_id"] == doc["id"]
    typo = client.get("/documents/search", params={"q": "Zephyrian fastner", "mode": "semantic"}).json()
    assert doc["id"] in [r["document_id"] for r in typo["results"]]
    hybrid = client.get("/documents/search", params={"q": inv["invoice_number"]}).json()
    assert hybrid["results"][0]["document_id"] == doc["id"] and hybrid["results"][0]["snippet"]
    assert client.get("/documents/search", params={"q": "Zephyrion", "supplier": "NoSuchSupplier"}).json()["total"] == 0
    lst = client.get("/documents", params={"supplier": "zephyrion", "min_total": inv["total"] - 1, "max_total": inv["total"] + 1}).json()
    assert lst["total"] == 1 and lst["items"][0]["primary"]["supplier_name"] == inv["supplier_name"]
    assert client.get("/documents/search", params={"q": "x", "mode": "bogus"}).status_code == 422


def test_list_filters_and_pagination(client):
    r = client.get("/documents", params={"status": "failed", "page_size": 1}).json()
    assert r["page_size"] == 1 and all(i["status"] == "failed" for i in r["items"])
    assert client.get("/documents", params={"page": 0}).status_code == 422


def test_not_found_and_delete(client, tmp, make_inv):
    assert client.get("/documents/nope").status_code == 404
    assert client.get("/documents/nope/status").status_code == 404
    doc = upload_and_wait(client, pdf(tmp, make_inv("A")))
    assert client.delete(f"/documents/{doc['id']}").status_code == 200
    assert client.get(f"/documents/{doc['id']}").status_code == 404


def test_file_too_large(client, tmp, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 0)
    r = client.post("/documents/upload", files=[("files", ("big.pdf", b"%PDF-" + b"0" * 2048))])
    assert r.status_code == 400 and "limit" in r.json()["results"][0]["error"]


def test_path_traversal_filename_is_sanitised(client, tmp, make_inv):
    p = pdf(tmp, make_inv("A"))
    r = client.post("/documents/upload", files=[("files", ("../../etc/evil.pdf", p.read_bytes()))])
    assert r.json()["results"][0]["filename"] == "evil.pdf"
    job_queue.join()


def test_api_key_protection(client, monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "s3cret")
    assert client.get("/documents").status_code == 401
    assert client.get("/documents", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200


def test_health_and_stats(client):
    h = client.get("/health").json()
    assert h["status"] == "healthy" and h["queue"]["workers"] >= 1
    s = client.get("/stats").json()
    assert s["documents"]["total"] > 0 and 0 <= s["success_rate"] <= 1 and s["processing_ms"]["p95"] >= 0


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
def test_scanned_image_end_to_end(client, tmp, make_inv):
    inv = make_inv("A")
    png = synth.to_png(pdf(tmp, inv), tmp / "scan.png", dpi=170)
    doc = upload_and_wait(client, png)
    assert doc["file_type"] == "image" and doc["ocr_confidence"] and doc["invoices"][0]["total"] == inv["total"]
