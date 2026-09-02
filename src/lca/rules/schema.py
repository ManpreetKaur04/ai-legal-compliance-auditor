"""The rule-pack data model.

A rule pack is the codified checklist: a versioned, checksummed YAML file that
says what a compliant agreement must contain in a given jurisdiction. Keeping it
as data rather than code matters for three reasons:

* **Auditability** - a report cites the pack id, version and checksum, so you can
  always answer "which rules produced this verdict?"
* **Jurisdiction** - disclosure law is intensely local. A new state is a new
  file, not a new release.
* **Reviewability** - a paralegal can read and amend a YAML checklist. They
  cannot review a regex buried in a module.

Every check type here is **deterministic**. That is the point: the checklist is
evaluated mechanically and exhaustively, and the language model is a second
opinion layered on top - never the thing that decides whether a requirement was
examined at all.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Severity(StrEnum):
    """How bad it is to get this requirement wrong.

    ``CRITICAL`` is reserved for requirements whose absence is independently
    actionable - a missing federally mandated disclosure, an unsigned
    acknowledgement. These are the ones the model is not permitted to clear.
    """

    CRITICAL = "critical"
    MAJOR = "major"
    ADVISORY = "advisory"


class Verdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    REVIEW = "review"
    NOT_APPLICABLE = "not_applicable"
    #: A check could not be evaluated (model unavailable, malformed output).
    #: Distinct from REVIEW so a degraded run is never mistaken for a clean one.
    UNKNOWN = "unknown"


class Party(StrEnum):
    BUYER = "buyer"
    SELLER = "seller"
    AGENT = "agent"
    BROKER = "broker"
    NOTARY = "notary"
    WITNESS = "witness"


# --------------------------------------------------------------------- checks


class _CheckBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, description="Stable id, referenced by findings.")
    description: str = ""
    #: A check that is not required to pass contributes evidence without
    #: contributing a failure. Useful for corroborating signals.
    required: bool = True


class AnyPhraseCheck(_CheckBase):
    """Passes when at least one phrase appears in the normalised text."""

    type: Literal["any_phrase"] = "any_phrase"
    phrases: list[str] = Field(min_length=1)


class AllPhrasesCheck(_CheckBase):
    """Passes only when every phrase appears."""

    type: Literal["all_phrases"] = "all_phrases"
    phrases: list[str] = Field(min_length=1)


class AbsentPhraseCheck(_CheckBase):
    """Passes when none of the phrases appear.

    This is the loophole detector: clauses that must *not* be there - an
    unenforceable waiver of a statutory right, an "as-is" clause purporting to
    disclaim a mandatory disclosure, a prohibited liquidated-damages cap.
    """

    type: Literal["absent_phrase"] = "absent_phrase"
    phrases: list[str] = Field(min_length=1)


class RegexCheck(_CheckBase):
    type: Literal["regex"] = "regex"
    pattern: str
    #: Compiled case-insensitively with DOTALL unless the pattern says otherwise.
    flags: list[Literal["ignorecase", "multiline", "dotall"]] = Field(
        default_factory=lambda: ["ignorecase", "dotall"]
    )

    @field_validator("pattern")
    @classmethod
    def _must_compile(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as exc:  # a broken pack must fail loudly at load time
            raise ValueError(f"invalid regex {v!r}: {exc}") from exc
        return v

    @property
    def compiled(self) -> re.Pattern[str]:
        bits = 0
        for f in self.flags:
            bits |= {"ignorecase": re.IGNORECASE, "multiline": re.MULTILINE, "dotall": re.DOTALL}[f]
        return re.compile(self.pattern, bits)


class ProhibitedRegexCheck(_CheckBase):
    """Passes when the pattern does **not** match.

    A separate type rather than a ``negate`` flag on :class:`RegexCheck`,
    because the two report completely differently: a failing ``regex`` check
    says "the required language is missing", while a failing
    ``prohibited_regex`` check says "offending language is present, here it is".
    Collapsing them into one type produced a false positive on a clean contract
    the first time this pack was run.
    """

    type: Literal["prohibited_regex"] = "prohibited_regex"
    pattern: str
    flags: list[Literal["ignorecase", "multiline", "dotall"]] = Field(
        default_factory=lambda: ["ignorecase", "dotall"]
    )

    @field_validator("pattern")
    @classmethod
    def _must_compile(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"invalid regex {v!r}: {exc}") from exc
        return v

    @property
    def compiled(self) -> re.Pattern[str]:
        bits = 0
        for f in self.flags:
            bits |= {"ignorecase": re.IGNORECASE, "multiline": re.MULTILINE, "dotall": re.DOTALL}[f]
        return re.compile(self.pattern, bits)


class SignatureBlockCheck(_CheckBase):
    """Passes when a signature line is present for every named party.

    Signature detection is structural rather than semantic - a ruled line, a
    ``/s/`` conformed signature, or a labelled block near the party's name.
    """

    type: Literal["signature_block"] = "signature_block"
    parties: list[Party] = Field(min_length=1)
    require_date: bool = False


class NumericNearCheck(_CheckBase):
    """Passes when a number of the given kind appears near an anchor phrase.

    Catches the disclosure that names the tax but leaves the rate blank - a form
    that says "Local Transfer Tax: ______" contains the phrase and satisfies
    nothing.
    """

    type: Literal["numeric_near"] = "numeric_near"
    anchors: list[str] = Field(min_length=1)
    kind: Literal["currency", "percentage", "integer", "date"] = "currency"
    #: Characters either side of the anchor to search.
    window: int = Field(default=400, ge=20, le=4000)
    min_value: float | None = None


class CrossReferenceCheck(_CheckBase):
    """Passes when the agreement references a required exhibit or addendum.

    A disclosure incorporated by reference is only disclosed if the reference
    actually exists.
    """

    type: Literal["cross_reference"] = "cross_reference"
    labels: list[str] = Field(min_length=1)


Check = Annotated[
    AnyPhraseCheck
    | AllPhrasesCheck
    | AbsentPhraseCheck
    | RegexCheck
    | ProhibitedRegexCheck
    | SignatureBlockCheck
    | NumericNearCheck
    | CrossReferenceCheck,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------- applicability


class AppliesWhen(BaseModel):
    """A deterministic gate on whether a requirement applies at all.

    Evaluated against document facts (year built, property type, jurisdiction,
    price). Gates are deliberately *fail-open*: when a fact is unknown the
    requirement is treated as applicable, because "we could not tell whether the
    lead-paint rule applies" must not silently become "it does not apply".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte", "in", "contains", "exists"]
    value: str | int | float | bool | list[str | int | float] | None = None


# ----------------------------------------------------------------- requirement


class AIReview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    #: The question put to the model. Written as a question about the document,
    #: never "is this contract compliant" - the model judges presence and
    #: adequacy of text, not legality.
    question: str = ""
    #: Extra guidance for genuinely ambiguous requirements.
    guidance: str = ""


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, pattern=r"^[A-Z0-9][A-Z0-9\-\.]*$")
    title: str = Field(min_length=1)
    severity: Severity
    #: Statutory or regulatory citation. Surfaced in the report so a finding can
    #: be taken to counsel with its authority attached.
    citation: str = ""
    rationale: str = ""
    remediation: str = Field(
        default="", description="What to do about it. A finding without a fix is a complaint."
    )
    applies_when: list[AppliesWhen] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    #: ``all`` - every required check must pass. ``any`` - one is enough.
    combine: Literal["all", "any"] = "all"
    ai_review: AIReview = Field(default_factory=AIReview)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _needs_a_detector(self) -> Requirement:
        if not self.checks and not self.ai_review.enabled:
            raise ValueError(
                f"requirement {self.id} has no deterministic checks and no AI review, "
                "so nothing would ever evaluate it"
            )
        if self.severity is Severity.CRITICAL and not [c for c in self.checks if c.required]:
            # A critical requirement with only an AI reviewer has no fallback,
            # which defeats the entire design.
            raise ValueError(
                f"critical requirement {self.id} must have at least one *required* "
                "deterministic check. Without one it evaluates to UNKNOWN whenever the "
                "model is unavailable, which is precisely the fallback this design exists "
                "to provide."
            )
        return self

    @property
    def required_checks(self) -> list[Check]:
        return [c for c in self.checks if c.required]


class RulePack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    jurisdiction: str = Field(min_length=1)
    authority: str = ""
    description: str = ""
    requirements: list[Requirement] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> RulePack:
        seen: set[str] = set()
        for r in self.requirements:
            if r.id in seen:
                raise ValueError(f"duplicate requirement id {r.id!r} in pack {self.id!r}")
            seen.add(r.id)
            check_ids: set[str] = set()
            for c in r.checks:
                if c.id in check_ids:
                    raise ValueError(f"duplicate check id {c.id!r} in requirement {r.id!r}")
                check_ids.add(c.id)
        return self

    def by_severity(self, severity: Severity) -> list[Requirement]:
        return [r for r in self.requirements if r.severity is severity]


__all__ = [
    "AIReview",
    "AbsentPhraseCheck",
    "AllPhrasesCheck",
    "AnyPhraseCheck",
    "AppliesWhen",
    "Check",
    "CrossReferenceCheck",
    "NumericNearCheck",
    "Party",
    "ProhibitedRegexCheck",
    "RegexCheck",
    "Requirement",
    "RulePack",
    "Severity",
    "SignatureBlockCheck",
    "Verdict",
]
