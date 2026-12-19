"""A small OCR service for Dataviv AI OS (gap C11): Tesseract (English + Hindi) behind the HTTP contract that
backend/app/modules/vault/ocr.py expects (docs/steps/step1-vault.md):

    POST /ocr   multipart: file (PDF, PNG, JPEG, TIFF), languages (optional, e.g. "eng+hin")
    200         {"pages": [{"page": 1, "text": "...", "confidence": 0.93}]}
    GET /health {"status": "ok", "languages": [...]}

PDF pages are rendered with pdftoppm (poppler) at 300 dpi; images go to Tesseract as they are. Nothing is
stored: files live in a temporary folder for the length of one request.
"""

import asyncio
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

DPI = int(os.environ.get("OCR_DPI", "300"))
MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "500"))
MAX_BYTES = int(os.environ.get("OCR_MAX_MB", "50")) << 20
DEFAULT_LANGUAGES = os.environ.get("OCR_LANGUAGES", "eng+hin")
TIMEOUT = float(os.environ.get("OCR_PAGE_TIMEOUT_SECONDS", "120"))

TESSERACT = shutil.which("tesseract") or "/usr/bin/tesseract"
PDFTOPPM = shutil.which("pdftoppm") or "/usr/bin/pdftoppm"

app = FastAPI(title="Dataviv OCR", version="1.0")


def _installed() -> set[str]:
    out = subprocess.run([TESSERACT, "--list-langs"], capture_output=True, text=True, check=False).stdout  # noqa: S603
    return {line.strip() for line in out.splitlines()[1:] if line.strip()}


INSTALLED = _installed()


def _languages(requested: str | None) -> str:
    wanted = [x for x in (requested or DEFAULT_LANGUAGES).replace(",", "+").split("+") if x.strip()]
    usable = [x.strip() for x in wanted if x.strip() in INSTALLED]
    return "+".join(usable) or "eng"


def _read_image(path: Path, languages: str) -> tuple[str, float | None]:
    """Text of one image, lines and paragraphs kept, and Tesseract's mean word confidence (0-1)."""
    tsv = subprocess.run(  # noqa: S603 - languages are checked against the installed list
        [TESSERACT, str(path), "stdout", "-l", languages, "--psm", "3", "tsv"],
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=False,
    ).stdout
    lines: dict[tuple[str, str, str], list[str]] = {}
    paragraphs: list[tuple[str, str]] = []
    confidences: list[float] = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":  # level 5 = a word
            continue
        word = cols[11].strip()
        if not word:
            continue
        key = (cols[2], cols[3], cols[4])  # block, paragraph, line
        if (cols[2], cols[3]) not in paragraphs:
            paragraphs.append((cols[2], cols[3]))
        lines.setdefault(key, []).append(word)
        try:
            conf = float(cols[10])
        except ValueError:
            continue
        if conf >= 0:
            confidences.append(conf)
    out: list[str] = []
    for para in paragraphs:
        text = "\n".join(" ".join(words) for key, words in lines.items() if key[:2] == para)
        if text:
            out.append(text)
    confidence = round(sum(confidences) / len(confidences) / 100, 3) if confidences else None
    return "\n\n".join(out), confidence


def _recognise(data: bytes, filename: str, mime: str, languages: str) -> list[dict[str, object]]:
    with tempfile.TemporaryDirectory(prefix="ocr-") as tmp:
        folder = Path(tmp)
        is_pdf = mime == "application/pdf" or filename.lower().endswith(".pdf") or data[:5] == b"%PDF-"
        if is_pdf:
            source = folder / "in.pdf"
            source.write_bytes(data)
            subprocess.run(  # noqa: S603 - our own temporary paths
                [PDFTOPPM, "-r", str(DPI), "-l", str(MAX_PAGES), "-png", str(source), str(folder / "p")],
                capture_output=True,
                timeout=TIMEOUT * 4,
                check=True,
            )
            images = sorted(folder.glob("p-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))
        else:
            source = folder / ("in" + (Path(filename).suffix.lower() or ".img"))
            source.write_bytes(data)
            images = [source]
        pages = []
        for number, image in enumerate(images, start=1):
            text, confidence = _read_image(image, languages)
            pages.append({"page": number, "text": text, "confidence": confidence})
        return pages


@app.get("/health")
async def health() -> dict[str, object]:
    return {"status": "ok", "languages": sorted(INSTALLED), "default": DEFAULT_LANGUAGES}


@app.post("/ocr")
async def ocr(
    file: UploadFile = File(...),
    languages: str | None = Form(default=None),
) -> dict[str, object]:
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_BYTES >> 20} MB")
    if not data:
        raise HTTPException(422, "The file is empty")
    try:
        pages = await asyncio.to_thread(
            _recognise, data, file.filename or "upload", file.content_type or "", _languages(languages)
        )
    except subprocess.CalledProcessError as exc:
        raise HTTPException(422, "The file could not be read as a PDF or an image") from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "Reading the file took too long") from exc
    return {"pages": pages}
