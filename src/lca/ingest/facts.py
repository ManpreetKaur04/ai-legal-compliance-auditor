"""Extract the document facts that gate whether a requirement applies.

Gating is where a compliance checker can quietly go wrong. If the year built
cannot be found and the tool decides the pre-1978 lead-paint rule therefore
does not apply, it has just skipped a critical federal requirement and reported
a clean audit. So extraction here is **fail-open**: an unknown fact leaves the
requirement applicable, and the report records that the gate was evaluated on
missing information.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lca.rules.schema import AppliesWhen

_YEAR_BUILT = (
    re.compile(r"year\s+built\s*[:\-]?\s*(?:____\s*)?(\d{4})", re.IGNORECASE),
    re.compile(r"(?:built|constructed|erected)\s+(?:in\s+)?(\d{4})", re.IGNORECASE),
    re.compile(r"construction\s+year\s*[:\-]?\s*(\d{4})", re.IGNORECASE),
    re.compile(r"(\d{4})\s+construction\b", re.IGNORECASE),
)

_PROPERTY_TYPES = {
    "single_family": ("single family", "single-family", "detached dwelling", "sfr"),
    "condominium": ("condominium", "condo unit", " condo "),
    "townhouse": ("townhouse", "townhome", "row house"),
    "multi_family": ("duplex", "triplex", "fourplex", "multi-family", "multi family"),
    "vacant_land": ("vacant land", "unimproved land", "raw land"),
}

# [^$] rather than [^\n$]: a template routinely wraps the line between the
# label and the figure, and excluding newlines made the price unreadable on a
# perfectly ordinary agreement.
_PRICE = re.compile(
    r"(?:purchase|sales?|contract)\s+price[^$]{0,140}?\$\s*([\d,]+(?:\.\d{2})?)",
    re.IGNORECASE,
)
_STATE_ZIP = re.compile(r",\s*([A-Z]{2})\s+\d{5}(?:-\d{4})?\b")
_STATE_NAMED = re.compile(r"State\s+of\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", re.IGNORECASE)

_US_STATE_CODES = {
    "california": "CA",
    "new york": "NY",
    "texas": "TX",
    "florida": "FL",
    "washington": "WA",
    "oregon": "OR",
    "nevada": "NV",
    "arizona": "AZ",
    "illinois": "IL",
    "massachusetts": "MA",
    "colorado": "CO",
    "georgia": "GA",
}


@dataclass
class DocumentFacts:
    """Facts read off the contract, with an explicit record of what was missed."""

    year_built: int | None = None
    property_type: str | None = None
    purchase_price: float | None = None
    state: str | None = None
    unknown: list[str] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)

    def get(self, name: str):
        return getattr(self, name, None)

    def as_dict(self) -> dict:
        return {
            "year_built": self.year_built,
            "property_type": self.property_type,
            "purchase_price": self.purchase_price,
            "state": self.state,
            "unknown": list(self.unknown),
            "evidence": dict(self.evidence),
        }


def extract_facts(text: str) -> DocumentFacts:
    facts = DocumentFacts()

    for pattern in _YEAR_BUILT:
        m = pattern.search(text)
        if m:
            year = int(m.group(1))
            if 1600 <= year <= 2100:
                facts.year_built = year
                facts.evidence["year_built"] = m.group(0).strip()
                break
    if facts.year_built is None:
        facts.unknown.append("year_built")

    lowered = text.lower()
    for kind, needles in _PROPERTY_TYPES.items():
        if any(n in lowered for n in needles):
            facts.property_type = kind
            break
    if facts.property_type is None:
        facts.unknown.append("property_type")

    m = _PRICE.search(text)
    if m:
        try:
            facts.purchase_price = float(m.group(1).replace(",", ""))
            facts.evidence["purchase_price"] = m.group(0).strip()
        except ValueError:  # pragma: no cover - guarded by the regex
            pass
    if facts.purchase_price is None:
        facts.unknown.append("purchase_price")

    m = _STATE_ZIP.search(text)
    if m:
        facts.state = m.group(1).upper()
    else:
        m = _STATE_NAMED.search(text)
        if m:
            facts.state = _US_STATE_CODES.get(m.group(1).strip().lower())
    if facts.state is None:
        facts.unknown.append("state")

    return facts


@dataclass(frozen=True)
class GateResult:
    applicable: bool
    reason: str
    #: True when the decision rested on a fact that could not be read.
    on_missing_data: bool = False


def evaluate_gate(gate: AppliesWhen, facts: DocumentFacts) -> GateResult:
    """Evaluate one applicability gate, failing open on unknown facts."""
    actual = facts.get(gate.field)

    if gate.op == "exists":
        present = actual is not None
        want = True if gate.value is None else bool(gate.value)
        return GateResult(present == want, f"{gate.field} exists={present}")

    if actual is None:
        return GateResult(
            True,
            f"{gate.field} could not be read from the document, so the requirement "
            "is treated as applicable",
            on_missing_data=True,
        )

    expected = gate.value
    try:
        if gate.op == "eq":
            ok = actual == expected
        elif gate.op == "ne":
            ok = actual != expected
        elif gate.op == "lt":
            ok = actual < expected
        elif gate.op == "lte":
            ok = actual <= expected
        elif gate.op == "gt":
            ok = actual > expected
        elif gate.op == "gte":
            ok = actual >= expected
        elif gate.op == "in":
            ok = actual in (expected or [])
        elif gate.op == "contains":
            ok = str(expected) in str(actual)
        else:  # pragma: no cover - schema restricts the operator set
            raise ValueError(f"unsupported operator {gate.op!r}")
    except TypeError:
        # Comparing incompatible types is a pack authoring error, not grounds to
        # skip a requirement.
        return GateResult(
            True,
            f"{gate.field}={actual!r} could not be compared with {expected!r}; "
            "treating the requirement as applicable",
            on_missing_data=True,
        )

    return GateResult(ok, f"{gate.field}={actual!r} {gate.op} {expected!r} -> {ok}")


def evaluate_gates(gates: list[AppliesWhen], facts: DocumentFacts) -> tuple[bool, list[str], bool]:
    """All gates must hold. Returns (applicable, reasons, decided_on_missing_data)."""
    if not gates:
        return True, ["no applicability conditions"], False
    reasons: list[str] = []
    applicable = True
    uncertain = False
    for gate in gates:
        result = evaluate_gate(gate, facts)
        reasons.append(result.reason)
        uncertain = uncertain or result.on_missing_data
        applicable = applicable and result.applicable
    return applicable, reasons, uncertain


__all__ = [
    "DocumentFacts",
    "GateResult",
    "evaluate_gate",
    "evaluate_gates",
    "extract_facts",
]
