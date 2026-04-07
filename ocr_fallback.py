from __future__ import annotations

import io
import shutil
from pathlib import Path

try:
    from PIL import Image
except Exception:
    Image = None

try:
    import pytesseract
except Exception:
    pytesseract = None

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None


def is_ocr_available() -> bool:
    """Return whether the local OCR runtime is available."""
    # COMMENTO: Verifica la disponibilita del motore OCR locale.
    return bool(Image is not None and pytesseract is not None and shutil.which("tesseract"))


def extract_pdf_text_with_ocr(source: str | Path | io.BytesIO, max_pages: int = 12) -> str:
    """Attempt OCR extraction from embedded page images inside a PDF."""
    # COMMENTO: Esegue OCR best-effort sulle immagini incorporate nelle pagine PDF.
    if not is_ocr_available() or PdfReader is None:
        return ""
    try:
        if isinstance(source, io.BytesIO):
            source.seek(0)
            reader = PdfReader(source)
        else:
            reader = PdfReader(str(source))
    except Exception:
        return ""

    texts: list[str] = []
    for page in reader.pages[: max(1, int(max_pages))]:
        try:
            images = list(page.images)
        except Exception:
            images = []
        for image_file in images:
            try:
                image = Image.open(io.BytesIO(image_file.data))
                text = pytesseract.image_to_string(image, lang="ita+eng")
            except Exception:
                text = ""
            cleaned = str(text or "").strip()
            if cleaned:
                texts.append(cleaned)
    return "\n".join(texts).strip()
