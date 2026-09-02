"""Verify that quotes attributed to the document actually appear in it.

A language model asked for supporting quotes will occasionally produce a
plausible passage that is not in the document - and in this application that is
the most dangerous output it can produce, because a fabricated quote is exactly
what makes a wrong "satisfied" verdict look well-evidenced.

So verification is mechanical and the asymmetry is deliberate:

* **Evidence is required to clear a requirement, not to flag one.** A claim that
  something is present must be backed by text that is provably present. A claim
  that something is absent has no quote to offer, and demanding one would
  suppress exactly the findings that matter.

Matching tolerates whitespace differences, because a model reading a wrapped PDF
will normalise line breaks when it quotes. It does not tolerate anything else -
no fuzzy similarity, no paraphrase. Either the words are in the document or the
quote is discarded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lca.detect.deterministic import Evidence
from lca.ingest.parse import ParsedContract

_WS = re.compile(r"\s+")
#: Below this length a "quote" carries no evidential weight - "buyer" appears in
#: every agreement ever written and verifying it proves nothing.
MIN_QUOTE_CHARS = 12


@dataclass(frozen=True)
class QuoteCheck:
    quote: str
    verified: bool
    reason: str
    start: int | None = None
    end: int | None = None
    whitespace_normalised: bool = False


@dataclass
class VerifiedReview:
    """A model review after its evidence has been checked against the document."""

    quotes: list[QuoteCheck] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def verified_count(self) -> int:
        return sum(1 for q in self.quotes if q.verified)

    @property
    def fabricated(self) -> list[QuoteCheck]:
        return [q for q in self.quotes if not q.verified and q.reason == "not found"]

    @property
    def has_verified_evidence(self) -> bool:
        return self.verified_count > 0

    def as_dict(self) -> dict:
        return {
            "verified_quotes": self.verified_count,
            "total_quotes": len(self.quotes),
            "unverifiable": [
                {"quote": q.quote[:200], "reason": q.reason} for q in self.quotes if not q.verified
            ],
            "evidence": [e.as_dict() for e in self.evidence],
        }


class QuoteVerifier:
    """Locates quotes in a contract, tolerating only whitespace differences."""

    def __init__(self, contract: ParsedContract) -> None:
        self.contract = contract
        self.text = contract.text
        self.lowered = contract.doc.lowered
        # A whitespace-collapsed view plus an index map back to real offsets, so
        # a wrapped quote can still be located precisely enough to cite a page.
        collapsed_chars: list[str] = []
        index_map: list[int] = []
        previous_was_space = False
        for i, ch in enumerate(self.lowered):
            if ch.isspace():
                if previous_was_space:
                    continue
                collapsed_chars.append(" ")
                index_map.append(i)
                previous_was_space = True
            else:
                collapsed_chars.append(ch)
                index_map.append(i)
                previous_was_space = False
        self._collapsed = "".join(collapsed_chars)
        self._index_map = index_map

    def check(self, quote: str) -> QuoteCheck:
        cleaned = quote.strip()
        if len(cleaned) < MIN_QUOTE_CHARS:
            return QuoteCheck(cleaned, False, "too short to be evidential")

        idx = self.lowered.find(cleaned.lower())
        if idx >= 0:
            return QuoteCheck(cleaned, True, "exact match", idx, idx + len(cleaned))

        needle = _WS.sub(" ", cleaned.lower()).strip()
        pos = self._collapsed.find(needle)
        if pos >= 0:
            start = self._index_map[pos]
            end_pos = min(pos + len(needle) - 1, len(self._index_map) - 1)
            return QuoteCheck(
                cleaned,
                True,
                "match after whitespace normalisation",
                start,
                self._index_map[end_pos] + 1,
                whitespace_normalised=True,
            )

        return QuoteCheck(cleaned, False, "not found")

    def verify(self, quotes: list[str], label: str = "model evidence") -> VerifiedReview:
        result = VerifiedReview()
        for quote in quotes:
            checked = self.check(quote)
            result.quotes.append(checked)
            if checked.verified and checked.start is not None:
                loc = self.contract.locate(checked.start, checked.end or checked.start)
                nodes = self.contract.nodes_containing(checked.start, checked.end or checked.start)
                result.evidence.append(
                    Evidence(
                        quote=_WS.sub(" ", checked.quote)[:600],
                        start=checked.start,
                        end=checked.end or checked.start,
                        page=loc["page"],
                        line=loc["line"],
                        section=loc["section"],
                        node_id=nodes[0].node_id if nodes else None,
                        label=label,
                    )
                )
        return result


__all__ = ["MIN_QUOTE_CHARS", "QuoteCheck", "QuoteVerifier", "VerifiedReview"]
