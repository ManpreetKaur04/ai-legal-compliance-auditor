"""Structural detection of signature and date blocks.

Signature detection is deliberately structural rather than semantic. The
question a compliance checklist asks is "is there a place for the buyer to sign,
and a date line beside it" - and that is a layout fact, visible in the text as a
labelled ruled line, a ``/s/`` conformed signature, or an ``X____`` mark. Asking
a language model to judge it invites a confident answer about something it
cannot see.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from lca.rules.schema import Party

#: Words that introduce a signature line for each party.
_PARTY_TERMS: dict[Party, tuple[str, ...]] = {
    Party.BUYER: ("buyer", "purchaser", "grantee", "transferee"),
    Party.SELLER: ("seller", "vendor", "grantor", "transferor"),
    Party.AGENT: ("agent", "salesperson", "listing agent", "selling agent"),
    Party.BROKER: ("broker", "brokerage", "broker of record"),
    Party.NOTARY: ("notary", "notary public"),
    Party.WITNESS: ("witness", "attesting witness"),
}

#: The canonical blank marker produced by the normaliser, a ruled line, or a
#: conformed signature.
_SIGNATURE_MARK = r"(?:____+|/s/|X_+|\bsigned\b|\bsignature\b|\bexecuted\b)"

_DATE_NEAR = re.compile(
    r"\bdate[d]?\b\s*[:\-]?\s*(?:____+|\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}"
    r"|[A-Z][a-z]+\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SignatureHit:
    party: Party
    term: str
    start: int
    end: int
    has_date: bool
    excerpt: str


def _party_pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    alt = "|".join(re.escape(t) for t in terms)
    # Either "Buyer: ______" / "Buyer ____" (label then mark), or
    # "______ , Buyer" (mark then label) - both appear in real templates.
    return re.compile(
        rf"(?:(?P<label1>\b(?:{alt})\b)[^\n\S]*(?:\([^)]{{0,40}}\))?\s*[:\-]?\s*{_SIGNATURE_MARK}"
        rf"|{_SIGNATURE_MARK}\s*[,\-]?\s*(?P<label2>\b(?:{alt})\b))",
        re.IGNORECASE,
    )


_COMPILED = {party: _party_pattern(terms) for party, terms in _PARTY_TERMS.items()}


def find_signature_blocks(
    text: str, parties: list[Party], date_window: int = 160
) -> dict[Party, list[SignatureHit]]:
    """Locate a signature line for each requested party."""
    results: dict[Party, list[SignatureHit]] = {p: [] for p in parties}
    for party in parties:
        for m in _COMPILED[party].finditer(text):
            window = text[m.start() : min(len(text), m.end() + date_window)]
            excerpt = re.sub(r"\s+", " ", m.group(0)).strip()
            results[party].append(
                SignatureHit(
                    party=party,
                    term=(m.group("label1") or m.group("label2") or party.value).lower(),
                    start=m.start(),
                    end=m.end(),
                    has_date=bool(_DATE_NEAR.search(window)),
                    excerpt=excerpt,
                )
            )
    return results


__all__ = ["SignatureHit", "find_signature_blocks"]
