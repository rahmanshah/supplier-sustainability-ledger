"""Find a quote in a source PDF, page by page.

Adapted from Lingonberry (junction26-lingonberry-equal-care, MIT, Copyright (c) 2026 Shah Rahman),
src/sources.py. Lingonberry removed all whitespace and hyphens before matching, because its sources
are long Finnish reports with hyphenated line breaks. That is unsafe for invoices, where a figure is
the thing being checked:
  - removing hyphens would make "-120 kWh" (a credit) match "120 kWh";
  - removing whitespace would make "12 345" match inside "112 345".
So here whitespace is collapsed to one space (line breaks and non-breaking spaces still match), hyphens
are kept, and a match must not start or end in the middle of a number or word (see bounded_find).
Text is still compared verbatim in letters, digits and case.

A quote containing "…" or "..." is split into fragments that must all occur on the same page.
Pages are numbered from 1 (the PDF's own page index; invoices have no printed page offset to worry about).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

logging.getLogger("pdfminer").setLevel(logging.ERROR)

_SPACES = re.compile(r"[\s    ]+")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("­", "")  # soft hyphen
    text = text.replace("−", "-").replace("–", "-")  # minus sign / en dash -> hyphen
    text = text.replace("“", '"').replace("”", '"').replace("’", "'")
    return _SPACES.sub(" ", text).strip()


@lru_cache(maxsize=64)
def _pages_cached(path: str, mtime_ns: int) -> tuple[str, ...]:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return tuple(normalise(p.extract_text() or "") for p in pdf.pages)


def pdf_pages(path: str | Path) -> list[str] | None:
    """Normalised text of each page, or None if the file does not exist."""
    p = Path(path)
    if not p.exists():
        return None
    return list(_pages_cached(str(p), p.stat().st_mtime_ns))


def _bounded_matches(hay: str, needle: str, numeric: bool = False):
    """Yield the start of each place `needle` occurs in `hay` as a whole token sequence."""
    if not needle:
        return
    start = 0
    while (i := hay.find(needle, start)) != -1:
        start = i + 1
        before = hay[i - 1] if i > 0 else ""
        before2 = hay[i - 2] if i > 1 else ""
        j = i + len(needle)
        after = hay[j] if j < len(hay) else ""
        after2 = hay[j + 1] if j + 1 < len(hay) else ""
        first, last = needle[0], needle[-1]
        if first.isalnum() and before.isalnum():
            continue
        if last.isalnum() and after.isalnum():
            continue
        if first.isdigit() and before in ",." and before2.isdigit():
            continue  # starts inside "1,234" / "12.5"
        if last.isdigit() and after in ",." and after2.isdigit():
            continue  # ends before more decimals or groups
        if first.isdigit() and before == "-" and not before2.isalnum():
            continue  # the positive part of a negative number
        if numeric and first.isdigit() and before == " " and before2.isdigit() and re.match(r"\d{3}(?!\d)", needle):
            continue  # probably the tail of "3 123,50"
        yield i


def bounded_find(hay: str, needle: str, numeric: bool = False) -> bool:
    """True if `needle` occurs in `hay` as a whole token sequence (both already normalised).

    A match is rejected when it begins or ends inside a longer word or number, or when it is the
    positive part of a negative number ("-120"). With numeric=True it is also rejected when it looks
    like the last digit group of a larger number split by spaces ("3 123,50" must not match 123,50):
    rather flag than guess.
    """
    return next(_bounded_matches(hay, needle, numeric), None) is not None


def count_bounded(hay: str, needle: str, numeric: bool = False) -> int:
    """How many times `needle` occurs as a whole token sequence (see bounded_find)."""
    return sum(1 for _ in _bounded_matches(hay, needle, numeric))


def fragments(quote: str) -> list[str]:
    parts = re.split(r"…|\.\.\.", quote)
    return [n for p in parts if (n := normalise(p))]


def find_pages(pages: list[str], quote: str) -> list[int]:
    """1-based numbers of the pages that contain the quote (all its fragments)."""
    frags = fragments(quote)
    if not frags:
        return []
    return [i for i, page in enumerate(pages, start=1) if all(bounded_find(page, f) for f in frags)]
