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

# Zero-width space and joiners, byte order mark, soft hyphen, and NUL: badly encoded
# PDF fonts produce it and Postgres refuses to store it
INVISIBLE = dict.fromkeys(map(ord, "\x00\u200b\u200c\u200d\ufeff\u00ad"))
# Headers and footers are short; a longer line is content even if it repeats
MAX_HEADER_CHARS = 80


def clean_text(text: str) -> str:
    """NFC letters, no invisible characters, single spaces, at most one blank line."""
    text = unicodedata.normalize("NFC", text).translate(INVISIBLE)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _edge_indexes(lines: list[str]) -> set[int]:
    """Where the first two and last two lines of a page are: headers and footers sit there."""
    filled = [i for i, line in enumerate(lines) if line.strip()]
    return set(filled[:2] + filled[2:][-2:])


def _header_key(line: str) -> str | None:
    """
    What a header looks like on every page; None if the line cannot be one: too long, or
    a sum such as "3 + 4 = 7" on every page of a worksheet. Numbers are ignored only in
    a page number ("12", "- 12 -", "Trang 12"), so "Bài 1" and "Bài 2" stay different.
    """
    if len(line) > MAX_HEADER_CHARS or re.search(r"[=+×÷<>]", line):
        return None
    if not re.search(r"[^\W\d_]", line) or re.search(r"\b(trang|page)\b", line, re.I):
        return re.sub(r"\d+", "#", line)
    return line


def drop_repeated_lines(pages: dict[int, str]) -> dict[int, str]:
    """
    Removes a header or footer: a short line at the top or bottom of more than half
    of the pages (at least 3), such as "Tiếng Việt 3 - Trang 12".
    """
    if len(pages) < 3:
        return pages

    split = {page_num: text.splitlines() for page_num, text in pages.items()}
    counts = Counter(
        key
        for lines in split.values()
        for key in {_header_key(lines[i]) for i in _edge_indexes(lines)}
        if key is not None
    )
    repeated = {key for key, n in counts.items() if n > len(pages) / 2}
    if not repeated:
        return pages

    cleaned = {}
    for page_num, lines in split.items():
        edges = _edge_indexes(lines)
        cleaned[page_num] = "\n".join(
            line
            for i, line in enumerate(lines)
            if not (i in edges and _header_key(line) in repeated)
        ).strip()
    return cleaned
