"""Task 1 - turn any supported file into text (+ raw sheets for spreadsheets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import fitz  # PyMuPDF
import pandas as pd
from PIL import Image, ImageSequence

from app.config import settings
from app.services.file_checks import file_type_for, verify_signature
from app.services.ocr import ocr_image

ProgressCb = Callable[[int, int], None]


@dataclass
class ExtractedContent:
    kind: str
    pages: list[tuple[int, str]]
    page_count: int
    ocr_confidence: float | None = None
    sheets: list[tuple[str, pd.DataFrame]] | None = None
    notes: list[str] = field(default_factory=list)
    ocr_pages: int = 0

    @property
    def text(self) -> str:
        if self.kind == "spreadsheet":
            return "\n\n".join(t for _, t in self.pages)
        return "\n".join(f"--- Page {n} ---\n{t}" for n, t in self.pages)


# --------------------------------------------------------------------------- PDF
def _digital_page_text(page: "fitz.Page") -> str:
    """Rebuild visual lines from word boxes so 'Subtotal ...... 100.00' stays on one line even when
    label and value are separate text objects in the PDF."""
    words = page.get_text("words")
    if not words:
        return ""
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list[tuple]] = []
    for w in words:
        yc, h = (w[1] + w[3]) / 2, max(1.0, w[3] - w[1])
        if lines and abs(yc - lines[-1][0][1]) <= 0.6 * h:
            lines[-1].append((w[0], yc, w[2], w[4]))
        else:
            lines.append([(w[0], yc, w[2], w[4])])
    out = []
    for ln in lines:
        ln.sort(key=lambda t: t[0])
        parts, prev_end = [], None
        for x0, _, x1, txt in ln:
            if prev_end is not None:
                parts.append("   " if x0 - prev_end > 18 else " ")
            parts.append(txt)
            prev_end = x1
        out.append("".join(parts))
    return "\n".join(out)


def extract_pdf(path: str, on_progress: ProgressCb | None = None) -> ExtractedContent:
    try:
        pdf = fitz.open(path)
    except Exception as e:
        raise ValueError(f"PDF is corrupted or unreadable: {e}") from e
    with pdf:
        if pdf.needs_pass:
            raise ValueError("PDF is password protected")
        total = len(pdf)
        if total == 0:
            raise ValueError("PDF has no pages")
        limit = min(total, settings.MAX_PDF_PAGES)
        notes = [f"Only the first {limit} of {total} pages were processed"] if limit < total else []
        pages, confs, ocr_pages, failed = [], [], 0, 0
        for i in range(limit):
            num = i + 1
            try:
                page = pdf[i]
                text = _digital_page_text(page).strip()
                if len(text) < settings.MIN_PAGE_TEXT_CHARS:  # scanned page -> OCR
                    pix = page.get_pixmap(matrix=fitz.Matrix(settings.OCR_RENDER_ZOOM, settings.OCR_RENDER_ZOOM), alpha=False)
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    res = ocr_image(img)
                    if len(res.text.strip()) > len(text):
                        text = res.text.strip()
                    confs.append(res.confidence)
                    ocr_pages += 1
            except Exception as e:
                text, failed = "", failed + 1
                notes.append(f"Page {num} could not be read: {e}")
            pages.append((num, text))
            if on_progress:
                on_progress(num, limit)
        if failed == limit:
            raise ValueError("None of the PDF pages could be read")
    return ExtractedContent("pdf", pages, total, float(sum(confs) / len(confs)) if confs else None, notes=notes, ocr_pages=ocr_pages)


# ------------------------------------------------------------------------- Image
def extract_image(path: str, on_progress: ProgressCb | None = None) -> ExtractedContent:
    try:
        img = Image.open(path)
        n_frames = getattr(img, "n_frames", 1)
        frames = [f.copy() for f in ImageSequence.Iterator(img)][:200] if n_frames > 1 else [img.copy()]
    except Exception as e:
        raise ValueError(f"Image is corrupted or unreadable: {e}") from e
    pages, confs, notes = [], [], []
    for i, frame in enumerate(frames, start=1):
        try:
            res = ocr_image(frame)
            pages.append((i, res.text.strip()))
            confs.append(res.confidence)
        except Exception as e:
            pages.append((i, ""))
            notes.append(f"Frame {i} OCR failed: {e}")
        if on_progress:
            on_progress(i, len(frames))
    if not any(t for _, t in pages):
        raise ValueError("OCR found no readable text in the image")
    return ExtractedContent("image", pages, len(frames), float(sum(confs) / len(confs)) if confs else None, notes=notes, ocr_pages=len(frames))


# ------------------------------------------------------------------- Spreadsheets
MAX_TEXT_ROWS_PER_SHEET = 20000


def _read_csv(path: str) -> pd.DataFrame:
    last: Exception | None = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return pd.read_csv(path, header=None, dtype=str, keep_default_na=False, sep=None, engine="python", encoding=enc)
        except UnicodeDecodeError as e:
            last = e
        except pd.errors.EmptyDataError:
            raise ValueError("CSV file is empty")
        except Exception as e:  # malformed CSV
            last = e
    raise ValueError(f"CSV could not be parsed: {last}")


def extract_spreadsheet(path: str, on_progress: ProgressCb | None = None) -> ExtractedContent:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".csv":
            sheets = [("CSV", _read_csv(path))]
        else:
            engine = "xlrd" if ext == ".xls" else "openpyxl"
            raw = pd.read_excel(path, sheet_name=None, header=None, dtype=str, engine=engine)
            sheets = list(raw.items())
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Spreadsheet is corrupted or unreadable: {e}") from e

    sheets = [(str(n), df.fillna("").astype(str)) for n, df in sheets]
    sheets = [(n, df.loc[~(df.apply(lambda r: "".join(r).strip() == "", axis=1))]) for n, df in sheets]
    non_empty = [(n, df) for n, df in sheets if not df.empty]
    if not non_empty:
        raise ValueError("Spreadsheet contains no data")

    pages, notes = [], []
    for idx, (name, df) in enumerate(non_empty, start=1):
        shown = df.head(MAX_TEXT_ROWS_PER_SHEET)
        if len(df) > len(shown):
            notes.append(f"Sheet '{name}': text preview limited to first {len(shown)} of {len(df)} rows (structured parsing uses all rows)")
        body = "\n".join(" | ".join(c.strip() for c in row) for row in shown.itertuples(index=False))
        pages.append((idx, f"--- Sheet: {name} ({len(df)} rows) ---\n{body}"))
        if on_progress:
            on_progress(idx, len(non_empty))
    return ExtractedContent("spreadsheet", pages, len(non_empty), sheets=non_empty, notes=notes)


# --------------------------------------------------------------------- Dispatcher
def extract_content(path: str | Path, on_progress: ProgressCb | None = None) -> ExtractedContent:
    path = str(path)
    ext = os.path.splitext(path)[1].lower()
    kind = file_type_for(ext)
    if kind is None:
        raise ValueError(f"Unsupported file format: {ext}")
    verify_signature(Path(path), ext)
    if kind == "pdf":
        return extract_pdf(path, on_progress)
    if kind == "image":
        return extract_image(path, on_progress)
    return extract_spreadsheet(path, on_progress)
