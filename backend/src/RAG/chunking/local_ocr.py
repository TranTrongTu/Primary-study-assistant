"""
Reading scanned pages on the server itself, without an AI provider.

- pdftoppm (poppler) draws a whole PDF page as one image, so a scan stored as several
  image strips is read in full.
- The lighting is evened out: on a photo with a shadow, Tesseract skipped most lines
  (character error rate 57% before, 6% after, evals/ocr).
- Tesseract reads the text and says how sure it is of each word.

Both are system programs installed by the Dockerfile. Where one is missing (a local
virtualenv), the caller falls back to the page's largest image and the vision model.
"""

import csv
import io
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

LANGUAGES = "vie+eng"
TIMEOUT_SECONDS = 60
# Tesseract needs about 100 MB per page: one page at a time on a small server
_ONE_AT_A_TIME = threading.Lock()


def available(program: str) -> bool:
    return shutil.which(program) is not None


def render_pages(pdf: bytes, page_nums: list[int], max_side: int) -> dict[int, bytes]:
    """Each page drawn as one JPEG whose longer side is `max_side` pixels."""
    images = {}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "upload.pdf"
        path.write_bytes(pdf)
        for page_num in page_nums:
            prefix = Path(folder) / f"page{page_num}"
            number = str(page_num + 1)  # pdftoppm counts pages from 1
            subprocess.run(
                ["pdftoppm", "-f", number, "-l", number, "-scale-to", str(max_side)]
                + ["-jpeg", "-jpegopt", "quality=85", "-singlefile", path, prefix],
                check=True,
                capture_output=True,
                timeout=TIMEOUT_SECONDS,
            )
            images[page_num] = prefix.with_suffix(".jpg").read_bytes()
    return images


def even_lighting(image: bytes) -> bytes:
    """
    Grey page with the background made white: each pixel is compared with a heavy blur
    of its surroundings, so a shadow or uneven light no longer looks like ink.
    """
    grey = Image.open(io.BytesIO(image)).convert("L")
    background = grey.filter(ImageFilter.GaussianBlur(25))
    ink = ImageChops.subtract(background, grey)
    page = Image.eval(ink, lambda darkness: 255 - min(255, darkness * 3))
    output = io.BytesIO()
    page.save(output, format="PNG")
    return output.getvalue()


def read_text(image: bytes) -> tuple[str, float]:
    """The text of a page image, and Tesseract's mean word confidence (0 to 100)."""
    with _ONE_AT_A_TIME:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", LANGUAGES, "tsv"],
            input=even_lighting(image),
            check=True,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )

    # One row per word (level 5), in reading order, with its paragraph and line
    paragraphs: dict[tuple[str, str, str], dict[str, list[str]]] = {}
    confidences = []
    rows = csv.DictReader(
        io.StringIO(result.stdout.decode("utf-8")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    )
    for row in rows:
        word = (row.get("text") or "").strip()
        if row["level"] != "5" or not word:
            continue
        paragraph = (row["page_num"], row["block_num"], row["par_num"])
        paragraphs.setdefault(paragraph, {}).setdefault(row["line_num"], []).append(
            word
        )
        confidences.append(float(row["conf"]))

    text = "\n\n".join(
        "\n".join(" ".join(words) for words in lines.values())
        for lines in paragraphs.values()
    )
    confidence = sum(confidences) / len(confidences) if confidences else 0.0
    return text, confidence
