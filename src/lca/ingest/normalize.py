"""Normalise extracted text so deterministic checks can be trusted.

A PDF of a signed agreement does not contain the characters a regex expects. It
contains typographic ligatures, curly quotes, non-breaking spaces, words broken
across lines with a hyphen, and running headers. A phrase check for
``"lead-based paint"`` that fails because the PDF wrote ``lead-\\nbased paint``
is a **false missing disclosure** - the worst possible error for this tool,
because it looks exactly like a real finding.

The normalised text becomes the document of record: node offsets, evidence
quotes and page attributions all refer to it. Every transformation applied is
recorded in the report so a reviewer can see what was changed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from lca.ingest.loaders import LoadedDocument

#: Length-changing typographic expansions. Applied before whitespace handling.
_LIGATURES = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
    "œ": "oe",
    "Œ": "OE",
    "æ": "ae",
    "Æ": "AE",
}

#: Length-preserving character folds: quotes, dashes, spaces.
_CHAR_FOLDS = {
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‟": '"',
    "′": "'",
    "″": '"',
    "´": "'",
    "`": "'",
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "―": "-",
    "−": "-",
    " ": " ",
    " ": " ",
    " ": " ",
    " ": " ",
    " ": " ",
    " ": " ",
    " ": " ",
    "﻿": " ",
    "•": "*",
    "·": "*",
}

_SOFT_HYPHEN = "­"
_ZERO_WIDTH = re.compile(r"[​‌‍⁠]")
#: A word split across a line break by a hyphen: "lead-\nbased" -> "lead-based".
#: The hyphen is kept, because legal phrases are genuinely hyphenated; only the
#: line break is removed.
_HYPHEN_LINEBREAK = re.compile(r"(\w)-[ \t]*\n[ \t]*(\w)")
#: Underscore or dot runs used as fill-in rules -> a single canonical marker,
#: so signature and blank-field detection has one thing to look for.
_FILL_RULE = re.compile(r"[_—\-\.]{4,}")
_TRAILING_SPACES = re.compile(r"[ \t]+(\n)")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")


@dataclass(frozen=True)
class PageSpan:
    """Where a source page landed in the normalised text."""

    number: int
    start: int
    end: int


@dataclass
class NormalizedDocument:
    """The canonical text plus the provenance needed to report against it."""

    text: str
    pages: list[PageSpan]
    source_name: str
    transformations: list[str] = field(default_factory=list)
    #: Lowercased copy, kept once because every phrase check needs it.
    lowered: str = ""
    removed_running_headers: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.lowered:
            self.lowered = self.text.lower()

    def page_for_offset(self, offset: int) -> int | None:
        """Which source page a character offset came from."""
        for span in self.pages:
            if span.start <= offset < span.end:
                return span.number
        return self.pages[-1].number if self.pages else None

    def line_for_offset(self, offset: int) -> int:
        return self.text.count("\n", 0, max(offset, 0)) + 1

    def excerpt(self, start: int, end: int, pad: int = 90) -> str:
        """A readable one-line excerpt around a span, for the report."""
        lo, hi = max(0, start - pad), min(len(self.text), end + pad)
        snippet = re.sub(r"\s+", " ", self.text[lo:hi]).strip()
        prefix = "..." if lo > 0 else ""
        suffix = "..." if hi < len(self.text) else ""
        return f"{prefix}{snippet}{suffix}"


def _fold_chars(text: str) -> str:
    for src, dst in _LIGATURES.items():
        text = text.replace(src, dst)
    for src, dst in _CHAR_FOLDS.items():
        text = text.replace(src, dst)
    return text


def _find_running_headers(pages: list[str], min_pages: int = 3) -> set[str]:
    """Lines repeated on most pages are furniture, not contract text.

    Left in place they inflate phrase hits (a footer naming the form can make a
    disclosure look present on every page) and waste model context.
    """
    if len(pages) < min_pages:
        return set()
    counts: dict[str, int] = {}
    for page in pages:
        lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
        # Only the top and bottom few lines are candidates.
        for line in set(lines[:2] + lines[-2:]):
            if 4 <= len(line) <= 120:
                counts[line] = counts.get(line, 0) + 1
    threshold = max(min_pages, int(len(pages) * 0.6))
    return {line for line, n in counts.items() if n >= threshold}


def normalize_page(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = _fold_chars(text)
    text = text.replace(_SOFT_HYPHEN, "")
    text = _ZERO_WIDTH.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HYPHEN_LINEBREAK.sub(r"\1-\2", text)
    text = _FILL_RULE.sub("____", text)
    text = _MULTI_SPACE.sub(" ", text)
    text = _TRAILING_SPACES.sub(r"\1", text)
    return _MULTI_NEWLINE.sub("\n\n", text).strip()


PAGE_SEPARATOR = "\n\n"


def normalize_document(doc: LoadedDocument) -> NormalizedDocument:
    """Normalise every page and record where each one landed."""
    raw_pages = [p.text for p in doc.pages]
    headers = _find_running_headers(raw_pages)

    chunks: list[str] = []
    spans: list[PageSpan] = []
    cursor = 0
    for page in doc.pages:
        text = page.text
        if headers:
            text = "\n".join(ln for ln in text.splitlines() if ln.strip() not in headers)
        normalized = normalize_page(text)
        start = cursor
        chunks.append(normalized)
        cursor += len(normalized)
        spans.append(PageSpan(number=page.number, start=start, end=cursor))
        cursor += len(PAGE_SEPARATOR)

    text = PAGE_SEPARATOR.join(chunks)

    transformations = [
        "NFC unicode normalisation",
        "ligature expansion (fi, fl, ffi, ...)",
        "quote and dash folding to ASCII",
        "soft-hyphen and zero-width character removal",
        "hyphenated line-break rejoining (lead-\\nbased -> lead-based)",
        "fill-in rules collapsed to a canonical '____' marker",
        "whitespace collapsed",
    ]
    if headers:
        transformations.append(f"{len(headers)} running header/footer line(s) removed")

    return NormalizedDocument(
        text=text,
        pages=spans,
        source_name=doc.path.name,
        transformations=transformations,
        removed_running_headers=sorted(headers),
    )


__all__ = [
    "PAGE_SEPARATOR",
    "NormalizedDocument",
    "PageSpan",
    "normalize_document",
    "normalize_page",
]
