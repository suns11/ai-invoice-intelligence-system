"""OCR with image pre-processing and a quality-driven second pass for poor scans."""
import shutil
import subprocess
from dataclasses import dataclass

import numpy as np
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from app.config import settings

Image.MAX_IMAGE_PIXELS = 120_000_000  # guards against decompression bombs
MAX_SIDE = 5000


def configure_tesseract() -> None:
    cmd = settings.TESSERACT_CMD or shutil.which("tesseract")
    if not cmd:
        windows_default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        import os
        if os.path.exists(windows_default):
            cmd = windows_default
        elif os.path.exists(windows_default.replace("Files", "Files (x86)")):
            cmd = windows_default.replace("Files", "Files (x86)")
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd


configure_tesseract()


def ocr_status() -> dict:
    """Actually run the configured Tesseract and check the requested languages."""
    try:
        configure_tesseract()
        cmd = pytesseract.pytesseract.tesseract_cmd
        out = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=10, check=True)
        installed = set((out.stdout + out.stderr).split())
        ver = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=10, check=True)
        version = (ver.stdout or ver.stderr).splitlines()[0]
        missing = [l for l in settings.OCR_LANG.split("+") if l not in installed]
        return {"available": not missing, "missing_languages": missing, "version": version, "error": None}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "missing_languages": [], "version": None, "error": str(exc)[:300]}


@dataclass
class OcrResult:
    text: str
    confidence: float  # mean word confidence 0..100
    words: int


def to_gray(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, "white")
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    if img.mode in ("I;16", "I", "F"):
        arr = np.asarray(img, dtype=np.float32)
        arr = (255 * (arr - arr.min()) / max(1.0, arr.max() - arr.min())).astype(np.uint8)
        img = Image.fromarray(arr)
    return img.convert("L")


def limit_size(img: Image.Image) -> Image.Image:
    w, h = img.size
    scale = min(1.0, MAX_SIDE / max(w, h))
    return img.resize((int(w * scale), int(h * scale)), Image.LANCZOS) if scale < 1 else img


def light_preprocess(img: Image.Image) -> Image.Image:
    gray = limit_size(to_gray(img))
    if max(gray.size) < 1600:  # small / low-resolution photo -> upscale for Tesseract
        f = 1600 / max(gray.size)
        gray = gray.resize((int(gray.width * f), int(gray.height * f)), Image.LANCZOS)
    return gray


def strong_preprocess(img: Image.Image) -> Image.Image:
    """Denoise, boost contrast, binarise (Otsu) - helps blurry / noisy / low-contrast scans."""
    gray = light_preprocess(img)
    gray = gray.filter(ImageFilter.MedianFilter(3))
    gray = ImageOps.autocontrast(gray, cutoff=2)
    arr = np.asarray(gray)
    hist, _ = np.histogram(arr, bins=256, range=(0, 256))
    total = arr.size
    sum_all = np.dot(np.arange(256), hist)
    w_b = sum_b = 0.0
    best, thr = 0.0, 127
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, thr = between, t
    return Image.fromarray(((arr > thr) * 255).astype(np.uint8)).filter(ImageFilter.SHARPEN)


def _run(img: Image.Image) -> OcrResult:
    data = pytesseract.image_to_data(img, lang=settings.OCR_LANG, config="--psm 6", output_type=pytesseract.Output.DICT)
    lines: dict[tuple, list[tuple]] = {}
    confs: list[float] = []
    heights: list[int] = []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        if not word:
            continue
        try:
            conf = float(data["conf"][i])
        except (ValueError, TypeError):
            conf = -1
        if conf >= 0:
            confs.append(conf)
        heights.append(int(data["height"][i]))
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append((data["left"][i], data["left"][i] + data["width"][i], word))
    gap_limit = 2.2 * (float(np.median(heights)) if heights else 20.0)
    out = []
    for words in lines.values():
        words.sort()
        parts, prev_right = [], None
        for left, right, w in words:
            if prev_right is not None:
                parts.append("   " if left - prev_right > gap_limit else " ")   # keep table columns apart, like the PDF path
            parts.append(w)
            prev_right = right
        out.append("".join(parts))
    return OcrResult(text="\n".join(out), confidence=float(np.mean(confs)) if confs else 0.0, words=len(confs))


def _rotate_by_osd(img: Image.Image) -> Image.Image:
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
        angle = int(osd.get("rotate", 0))
        if angle:
            return img.rotate(-angle, expand=True, fillcolor=255)
    except Exception:
        pass
    return img


def ocr_image(img: Image.Image) -> OcrResult:
    """Pass 1: light preprocessing. If confidence is poor, pass 2: orientation fix + strong cleaning; keep the better result."""
    first = _run(light_preprocess(img))
    if first.confidence >= settings.LOW_OCR_CONFIDENCE and first.words >= 5:
        return first
    try:
        second = _run(_rotate_by_osd(strong_preprocess(img)))
    except Exception:
        return first
    return second if (second.confidence, second.words) > (first.confidence, first.words) else first
