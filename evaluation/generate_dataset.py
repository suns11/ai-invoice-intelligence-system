"""Build a labeled synthetic dataset: python -m evaluation.generate_dataset [--out evaluation/dataset] [--seed 2026]"""
import argparse
import json
import random
import shutil
from pathlib import Path

from evaluation import synth


def main(out: Path, seed: int) -> None:
    rng = random.Random(seed)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    items: list[dict] = []
    serial = [1000]

    def new(template=None, **over):
        serial[0] += 1
        inv = synth.make_invoice(rng, template, serial=serial[0])
        inv.update(over)
        return inv

    def add(name, category, quality, invoices, expect="ok", expect_codes=(), note=""):
        items.append({"file": name, "category": category, "quality": quality, "invoices": invoices,
                      "expect": expect, "expect_codes": list(expect_codes), "note": note})

    pool: list[dict] = []
    # 1. digital PDFs (single invoice, all three layouts)
    for i in range(12):
        inv = new("ABC"[i % 3]); pool.append(inv)
        synth.build_pdf([inv], out / f"digital_{i:02d}.pdf"); add(f"digital_{i:02d}.pdf", "digital_pdf", "clean", [inv])
    # 2. one long multi-invoice PDF (20 pages)
    batch = [new("ABC"[i % 3]) for i in range(20)]
    synth.build_pdf(batch, out / "batch_20_invoices.pdf"); add("batch_20_invoices.pdf", "digital_pdf", "multi-page", batch)
    # 3. scanned PDFs, clean PNGs, poor-quality JPGs (OCR path)
    for i in range(8):
        inv = new("ABC"[i % 3]); tmp = out / "_t.pdf"; synth.build_pdf([inv], tmp)
        synth.to_scanned_pdf(tmp, out / f"scanned_{i:02d}.pdf", dpi=150); add(f"scanned_{i:02d}.pdf", "scanned_pdf", "scan-150dpi", [inv])
        inv2 = new("ABC"[(i + 1) % 3]); synth.build_pdf([inv2], tmp)
        synth.to_png(tmp, out / f"image_{i:02d}.png", dpi=150); add(f"image_{i:02d}.png", "image_png", "clean", [inv2])
        inv3 = new("ABC"[(i + 2) % 3]); synth.build_pdf([inv3], tmp)
        synth.degrade(synth.render_pages(tmp)[0], rng, blur=1.0, noise=14, rotate=1.5, scale=0.7).save(out / f"poor_{i:02d}.jpg", quality=45)
        add(f"poor_{i:02d}.jpg", "image_jpg_poor", "blur+noise+skew+low-res", [inv3])
        tmp.unlink()
    # 4. spreadsheets
    for i in range(4):
        invs = [new("A") for _ in range(6)]
        synth.write_xlsx(invs, out / f"register_{i}.xlsx", split_sheets=(i % 2 == 0)); add(f"register_{i}.xlsx", "xlsx", "multi-sheet" if i % 2 == 0 else "single-sheet", invs)
        invs = [new("B") for _ in range(6)]
        synth.write_csv(invs, out / f"register_{i}.csv"); add(f"register_{i}.csv", "csv", "clean", invs)
    for i in range(2):   # headers + line items on two sheets (joined by invoice number)
        invs = [new("A") for _ in range(5)]
        synth.write_xlsx_with_lines(invs, out / f"lines_sheet_{i}.xlsx"); add(f"lines_sheet_{i}.xlsx", "xlsx_lines", "header-sheet+line-sheet", invs)
    # 5. validation scenarios -------------------------------------------------------------
    for i in range(4):   # printed total is wrong
        inv = new("ABC"[i % 3]); inv["total"] = round(inv["total"] + rng.choice([5, 12.5, 40, 100]), 2)
        synth.build_pdf([inv], out / f"err_total_{i}.pdf"); add(f"err_total_{i}.pdf", "validation_error", "wrong-total", [inv], expect_codes=["TOTAL_MISMATCH"])
    for i in range(3):   # a line amount is wrong
        inv = new("A"); inv["line_items"][0]["amount"] = round(inv["line_items"][0]["amount"] + 17.25, 2)
        synth.build_pdf([inv], out / f"err_line_{i}.pdf"); add(f"err_line_{i}.pdf", "validation_error", "wrong-line", [inv], expect_codes=["LINE_ITEM_MATH"])
    for i in range(3):   # duplicates of earlier invoices
        inv = pool[i]; synth.build_pdf([inv], out / f"dup_{i}.pdf")
        add(f"dup_{i}.pdf", "duplicate", "same-invoice-again", [inv], expect_codes=["DUPLICATE_INVOICE"])
    reg = [pool[3], pool[4], dict(pool[5], total=round(pool[5]["total"] + 9.99, 2))]   # PDF <-> Excel, 1 mismatch
    synth.write_xlsx(reg, out / "crosscheck.xlsx", split_sheets=False)
    add("crosscheck.xlsx", "cross_check", "pdf-vs-excel", reg, expect_codes=["CROSS_MISMATCH"],
        note="invoices 3,4 match their PDF; invoice 5 has a different total than digital_05.pdf")
    # 6. failure scenarios -----------------------------------------------------------------
    (out / "corrupt.pdf").write_bytes(b"%PDF-1.4\n" + bytes(rng.randrange(256) for _ in range(900))); add("corrupt.pdf", "corrupt", "garbage", [], expect="fail")
    (out / "corrupt.xlsx").write_bytes(b"PK\x03\x04" + bytes(rng.randrange(256) for _ in range(500))); add("corrupt.xlsx", "corrupt", "garbage", [], expect="fail")
    (out / "corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(rng.randrange(256) for _ in range(500))); add("corrupt.png", "corrupt", "garbage", [], expect="fail")
    (out / "empty.csv").write_text("\n\n"); add("empty.csv", "corrupt", "empty", [], expect="fail")
    from PIL import Image
    Image.new("RGB", (900, 700), "white").save(out / "blank.png"); add("blank.png", "corrupt", "blank-page", [], expect="fail")
    (out / "labels.json").write_text(json.dumps(items, indent=1))
    print(f"wrote {len(items)} labeled files to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="evaluation/dataset"); ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    main(Path(a.out), a.seed)
