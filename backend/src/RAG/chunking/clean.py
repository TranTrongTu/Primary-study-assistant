"""
Cleaning of extracted text before it is chunked and embedded.

Vietnamese letters can be stored in two ways: "ế" as one character (NFC) or as "e" plus
two combining marks (NFD). Both look the same, but search treats them as different text,
so everything is turned into NFC. PDFs also bring invisible characters, broken spacing
and a header or page number repeated on every page.
"""

import re
import unicodedata
from collections import Counter

# Zero-width space and joiners, byte order mark, soft hyphen
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00ad"))
# Headers and footers are short; a longer line is content even if it repeats
MAX_HEADER_CHARS = 80


def clean_text(text: str) -> str:
    """NFC letters, no invisible characters, single spaces, at most one blank line."""
    text = unicodedata.normalize("NFC", text).translate(INVISIBLE)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _edge_lines(text: str) -> list[str]:
    """The first two and last two lines of a page, where headers and footers sit."""
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[:2] + lines[2:][-2:]


def _header_key(line: str) -> str | None:
    """
    The line with its numbers replaced, so "Trang 3" and "Trang 4" match; None if it
    cannot be a header: too long, or a sum such as "3 + 4 = 7" on every page of a worksheet.
    """
    if len(line) > MAX_HEADER_CHARS or re.search(r"[=+×÷<>]", line):
        return None
    return re.sub(r"\d+", "#", line)


def drop_repeated_lines(pages: dict[int, str]) -> dict[int, str]:
    """
    Removes a header or footer: a short line at the top or bottom of more than half
    of the pages (at least 3), such as "Tiếng Việt 3 - Trang 12".
    """
    if len(pages) < 3:
        return pages

    counts = Counter(
        key
        for text in pages.values()
        for key in {_header_key(line) for line in _edge_lines(text)}
        if key is not None
    )
    repeated = {key for key, n in counts.items() if n > len(pages) / 2}
    if not repeated:
        return pages

    cleaned = {}
    for page_num, text in pages.items():
        edges = set(_edge_lines(text))
        cleaned[page_num] = "\n".join(
            line
            for line in text.splitlines()
            if not (line in edges and _header_key(line) in repeated)
        ).strip()
    return cleaned
