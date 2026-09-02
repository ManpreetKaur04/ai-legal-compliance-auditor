"""Recover the clause structure of an agreement.

Two uses. A finding reads far better as "missing from Section 12 (Disclosures)"
than as "missing at character 41,022"; and clause boundaries are what make the
model's context window meaningful, since a disclosure requirement is satisfied
by a clause, not by a sentence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Heading forms seen across agreement templates, most specific first.
_HEADING_PATTERNS = (
    re.compile(
        r"^\s*(?P<num>ARTICLE\s+[IVXLC]+|ARTICLE\s+\d+)\s*[\.\:\-]?\s*(?P<title>.{0,90})$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?P<num>SECTION\s+\d+(?:\.\d+)*)\s*[\.\:\-]?\s*(?P<title>.{0,90})$", re.IGNORECASE
    ),
    re.compile(r"^\s*(?P<num>\d+(?:\.\d+)+)\s*[\.\:\)\-]?\s+(?P<title>[A-Z][^\n]{0,90})$"),
    re.compile(r"^\s*(?P<num>\d{1,2})\s*[\.\:\)]\s+(?P<title>[A-Z][A-Z0-9 ,'&/\-\(\)]{3,90})$"),
    # An all-caps line on its own is a heading in most conveyancing templates.
    re.compile(r"^\s*(?P<num>)(?P<title>[A-Z][A-Z0-9 ,'&/\-\(\)\.]{5,90})$"),
)


@dataclass(frozen=True)
class Section:
    number: str
    title: str
    start: int
    end: int
    page: int | None = None

    @property
    def label(self) -> str:
        if self.number and self.title:
            return f"{self.number.strip()} {self.title.strip()}"
        return (self.number or self.title).strip() or "(unlabelled)"


def _trim_title(title: str) -> str:
    """Stop a heading title at its first sentence boundary.

    Numbered templates routinely run the heading and the clause body together on
    one line - ``8.1 Neighbourhood Preference. Seller has expressed a desire
    to...`` - and taking the whole line as the title puts half a sentence into
    every evidence locator that cites the clause.
    """
    for boundary in (". ", ".\t"):
        head, sep, _ = title.partition(boundary)
        if sep and 3 <= len(head) <= 70:
            return head.strip()
    return title[:70].strip()


def _looks_like_prose(title: str) -> bool:
    """Reject sentence-ish lines that the all-caps rule would otherwise catch."""
    if title.endswith((".", ";", ",")) and len(title.split()) > 8:
        return True
    return title.count(" ") > 14


def extract_sections(text: str) -> list[Section]:
    """Locate clause headings and give each a span up to the next heading."""
    found: list[tuple[int, str, str]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if 3 <= len(stripped) <= 110:
            for pattern in _HEADING_PATTERNS:
                m = pattern.match(stripped)
                if not m:
                    continue
                title = _trim_title((m.group("title") or "").strip(" .:-"))
                num = (m.group("num") or "").strip()
                if not num and (not title or _looks_like_prose(title)):
                    break
                found.append((offset, num, title))
                break
        offset += len(line)

    sections: list[Section] = []
    for i, (start, num, title) in enumerate(found):
        end = found[i + 1][0] if i + 1 < len(found) else len(text)
        sections.append(Section(number=num, title=title, start=start, end=end))
    return sections


def section_for_offset(sections: list[Section], offset: int) -> Section | None:
    for s in sections:
        if s.start <= offset < s.end:
            return s
    return None


__all__ = ["Section", "extract_sections", "section_for_offset"]
