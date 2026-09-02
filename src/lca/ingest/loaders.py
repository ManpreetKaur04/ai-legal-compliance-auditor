"""Read contracts out of PDF, DOCX and plain text into a canonical form.

Text extraction is done **page by page** so the report can attribute every
finding to a page of the original. That matters more here than in most document
pipelines: "the lead-paint disclosure is missing" is a claim someone will have
to verify against the executed original, and "page 7" is what makes that
possible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_SUFFIXES = frozenset({".pdf", ".docx", ".txt", ".md", ".text"})


class UnsupportedDocument(ValueError):
    """The file type cannot be read."""


class EmptyDocument(ValueError):
    """The file produced no extractable text.

    Raised loudly rather than returning an empty string: auditing an empty
    document would pass every ``absent_phrase`` check and fail every positive
    one, producing a confidently wrong report.
    """


@dataclass
class RawPage:
    """One page (or logical block) of extracted text, before normalisation."""

    number: int
    text: str


@dataclass
class LoadedDocument:
    path: Path
    pages: list[RawPage]
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def char_count(self) -> int:
        return sum(len(p.text) for p in self.pages)


def _load_text(path: Path) -> list[RawPage]:
    text = path.read_text(encoding="utf-8", errors="replace")
    # Respect explicit form feeds if the file uses them as page breaks.
    if "\f" in text:
        return [RawPage(i + 1, chunk) for i, chunk in enumerate(text.split("\f"))]
    return [RawPage(1, text)]


def _load_pdf(path: Path) -> list[RawPage]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        # An empty-password decrypt covers the common "protected but not
        # password-protected" export; anything else is a hard stop.
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001 - pypdf raises several types here
            raise UnsupportedDocument(
                f"{path.name} is encrypted and cannot be read without a password"
            ) from exc
    return [RawPage(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]


def _load_docx(path: Path) -> list[RawPage]:
    import docx

    document = docx.Document(str(path))
    parts: list[str] = [p.text for p in document.paragraphs]

    # Tables carry the disclosure grids and signature blocks in most real
    # agreement templates. Skipping them loses exactly the content being
    # audited, so they are flattened into readable rows.
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            # python-docx repeats merged cells; collapse consecutive duplicates.
            deduped: list[str] = []
            for cell in cells:
                if not deduped or deduped[-1] != cell:
                    deduped.append(cell)
            line = " | ".join(c for c in deduped if c)
            if line:
                parts.append(line)

    # DOCX has no reliable page model, so the whole body is one logical page.
    return [RawPage(1, "\n".join(parts))]


_LOADERS = {
    ".pdf": _load_pdf,
    ".docx": _load_docx,
    ".txt": _load_text,
    ".md": _load_text,
    ".text": _load_text,
}


def load_document(path: str | Path) -> LoadedDocument:
    """Extract text from a contract file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"contract not found: {path}")
    suffix = path.suffix.lower()
    if suffix not in _LOADERS:
        raise UnsupportedDocument(
            f"cannot read {path.name}: expected one of "
            f"{', '.join(sorted(SUPPORTED_SUFFIXES))}, got {suffix or 'no extension'}"
        )

    pages = _LOADERS[suffix](path)
    doc = LoadedDocument(path=path, pages=pages, metadata={"suffix": suffix})

    if doc.char_count == 0:
        raise EmptyDocument(
            f"{path.name} produced no extractable text. If it is a scanned "
            "document it must be run through OCR first - auditing an empty "
            "document yields a confidently wrong report, so this is a hard stop."
        )
    return doc


__all__ = [
    "SUPPORTED_SUFFIXES",
    "EmptyDocument",
    "LoadedDocument",
    "RawPage",
    "UnsupportedDocument",
    "load_document",
]
