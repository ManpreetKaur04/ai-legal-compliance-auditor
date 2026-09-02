"""Find numeric values near an anchor phrase.

The failure this exists to catch: a template that names a required disclosure
and leaves the number blank. ``Documentary Transfer Tax: $________`` contains
every phrase a naive checklist looks for and discloses nothing at all, and it is
one of the most common real defects in an executed agreement.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_CURRENCY = re.compile(r"\$\s*(?P<value>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
_PERCENT = re.compile(r"(?P<value>\d{1,3}(?:\.\d{1,4})?)\s*%")
_INTEGER = re.compile(r"\b(?P<value>\d{1,9})\b")
_DATE = re.compile(
    r"(?P<value>\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}"
    r"|[A-Z][a-z]{2,9}\s+\d{1,2},?\s+\d{4}"
    r"|\d{1,2}\s+[A-Z][a-z]{2,9}\s+\d{4})"
)

_PATTERNS = {
    "currency": _CURRENCY,
    "percentage": _PERCENT,
    "integer": _INTEGER,
    "date": _DATE,
}

#: A blank fill-in rule. Normalisation collapses every variant to '____'.
_BLANK = re.compile(r"_{3,}")


@dataclass(frozen=True)
class NumericHit:
    kind: str
    raw: str
    value: float | None
    start: int
    end: int
    anchor: str
    anchor_start: int


def _to_float(kind: str, raw: str) -> float | None:
    if kind == "date":
        return None
    try:
        return float(re.sub(r"[^\d.]", "", raw))
    except ValueError:  # pragma: no cover
        return None


def find_numeric_near(
    text: str,
    anchors: list[str],
    kind: str = "currency",
    window: int = 400,
    min_value: float | None = None,
) -> tuple[list[NumericHit], list[str]]:
    """Search around each anchor for a value of ``kind``.

    Returns the hits plus human-readable notes. A note is emitted when an anchor
    is found with only a blank rule beside it, because that is a *different*
    finding from the anchor being absent and deserves its own wording in the
    report.
    """
    pattern = _PATTERNS[kind]
    lowered = text.lower()
    hits: list[NumericHit] = []
    notes: list[str] = []

    for anchor in anchors:
        needle = anchor.lower()
        start = 0
        while True:
            idx = lowered.find(needle, start)
            if idx < 0:
                break
            start = idx + len(needle)
            lo = max(0, idx - window // 4)
            hi = min(len(text), idx + len(needle) + window)
            segment = text[lo:hi]

            matched = False
            for m in pattern.finditer(segment):
                value = _to_float(kind, m.group("value"))
                if min_value is not None and value is not None and value < min_value:
                    continue
                hits.append(
                    NumericHit(
                        kind=kind,
                        raw=m.group(0).strip(),
                        value=value,
                        start=lo + m.start(),
                        end=lo + m.end(),
                        anchor=anchor,
                        anchor_start=idx,
                    )
                )
                matched = True
                break

            if not matched and _BLANK.search(segment):
                notes.append(
                    f'"{anchor}" appears with a blank fill-in rule and no '
                    f"{kind} value - the field was left unfilled"
                )

    return hits, notes


__all__ = ["NumericHit", "find_numeric_near"]
