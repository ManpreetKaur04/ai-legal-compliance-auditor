"""The deterministic rule engine - the layer that is not allowed to miss.

Its guarantee is narrow and absolute: **every applicable requirement in the
loaded packs is evaluated, and every check in it is executed.** It cannot skip a
requirement because a phrasing was unusual, because a context window filled up,
or because a network call failed. It is mechanical, reproducible, and it is what
remains when the model is unavailable.

What it deliberately does *not* do is judge adequacy. A regex can tell you the
words "lead-based paint" are absent - a fact. It cannot tell you whether a
paragraph that never uses those words nonetheless discloses the hazard. That
judgement is the model's job, layered on top in :mod:`lca.ai.reviewer`, and
merged under the policy in :mod:`lca.audit.merge`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lca.detect.money import find_numeric_near
from lca.detect.signatures import find_signature_blocks
from lca.ingest.facts import DocumentFacts, evaluate_gates
from lca.ingest.parse import ParsedContract
from lca.rules.schema import (
    AbsentPhraseCheck,
    AllPhrasesCheck,
    AnyPhraseCheck,
    Check,
    CrossReferenceCheck,
    NumericNearCheck,
    ProhibitedRegexCheck,
    RegexCheck,
    Requirement,
    SignatureBlockCheck,
    Verdict,
)


@dataclass
class Evidence:
    """A located, quotable piece of support for or against a check."""

    quote: str
    start: int
    end: int
    page: int | None = None
    line: int | None = None
    section: str | None = None
    node_id: str | None = None
    label: str = ""

    def as_dict(self) -> dict:
        return {
            "quote": self.quote,
            "label": self.label,
            "page": self.page,
            "line": self.line,
            "section": self.section,
            "start": self.start,
            "end": self.end,
            "node_id": self.node_id,
        }


@dataclass
class CheckResult:
    check_id: str
    check_type: str
    passed: bool
    required: bool
    detail: str
    evidence: list[Evidence] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "check_id": self.check_id,
            "check_type": self.check_type,
            "passed": self.passed,
            "required": self.required,
            "detail": self.detail,
            "evidence": [e.as_dict() for e in self.evidence],
            "notes": list(self.notes),
        }


@dataclass
class DeterministicResult:
    requirement_id: str
    verdict: Verdict
    applicable: bool
    applicability_reasons: list[str] = field(default_factory=list)
    #: True when applicability was decided on a fact that could not be read.
    applicability_uncertain: bool = False
    checks: list[CheckResult] = field(default_factory=list)
    summary: str = ""

    @property
    def failed_required(self) -> list[CheckResult]:
        return [c for c in self.checks if c.required and not c.passed]

    @property
    def evidence(self) -> list[Evidence]:
        return [e for c in self.checks for e in c.evidence]

    def as_dict(self) -> dict:
        return {
            "requirement_id": self.requirement_id,
            "verdict": self.verdict.value,
            "applicable": self.applicable,
            "applicability_reasons": list(self.applicability_reasons),
            "applicability_uncertain": self.applicability_uncertain,
            "summary": self.summary,
            "checks": [c.as_dict() for c in self.checks],
        }


class DeterministicEngine:
    """Executes rule-pack checks against a parsed contract."""

    def __init__(self, contract: ParsedContract, facts: DocumentFacts) -> None:
        self.contract = contract
        self.facts = facts
        self.text = contract.text
        self.lowered = contract.doc.lowered

    # ------------------------------------------------------------- evidence
    def _evidence(self, start: int, end: int, label: str, quote: str | None = None) -> Evidence:
        loc = self.contract.locate(start, end)
        nodes = self.contract.nodes_containing(start, end)
        return Evidence(
            quote=quote if quote is not None else self.contract.doc.excerpt(start, end),
            start=start,
            end=end,
            page=loc["page"],
            line=loc["line"],
            section=loc["section"],
            node_id=nodes[0].node_id if nodes else None,
            label=label,
        )

    def _find_phrase(self, phrase: str) -> int:
        """Whitespace-insensitive phrase search over the normalised text."""
        needle = phrase.lower().strip()
        if not needle:
            return -1
        idx = self.lowered.find(needle)
        if idx >= 0:
            return idx
        # A phrase may be broken by a line wrap; retry tolerating any whitespace
        # between its words.
        pattern = re.compile(r"\s+".join(re.escape(w) for w in needle.split()), re.IGNORECASE)
        m = pattern.search(self.text)
        return m.start() if m else -1

    # --------------------------------------------------------------- checks
    def run_check(self, check: Check) -> CheckResult:
        handler = {
            "any_phrase": self._any_phrase,
            "all_phrases": self._all_phrases,
            "absent_phrase": self._absent_phrase,
            "regex": self._regex,
            "prohibited_regex": self._prohibited_regex,
            "signature_block": self._signature_block,
            "numeric_near": self._numeric_near,
            "cross_reference": self._cross_reference,
        }[check.type]
        return handler(check)

    def _any_phrase(self, check: AnyPhraseCheck) -> CheckResult:
        for phrase in check.phrases:
            idx = self._find_phrase(phrase)
            if idx >= 0:
                return CheckResult(
                    check.id,
                    check.type,
                    True,
                    check.required,
                    f'found "{phrase}"',
                    [self._evidence(idx, idx + len(phrase), f'phrase "{phrase}"')],
                )
        return CheckResult(
            check.id,
            check.type,
            False,
            check.required,
            f"none of {len(check.phrases)} accepted phrases appear: "
            + ", ".join(f'"{p}"' for p in check.phrases[:6]),
        )

    def _all_phrases(self, check: AllPhrasesCheck) -> CheckResult:
        found: list[Evidence] = []
        missing: list[str] = []
        for phrase in check.phrases:
            idx = self._find_phrase(phrase)
            if idx >= 0:
                found.append(self._evidence(idx, idx + len(phrase), f'phrase "{phrase}"'))
            else:
                missing.append(phrase)
        return CheckResult(
            check.id,
            check.type,
            not missing,
            check.required,
            "all required phrases present"
            if not missing
            else "missing: " + ", ".join(f'"{p}"' for p in missing),
            found,
        )

    def _absent_phrase(self, check: AbsentPhraseCheck) -> CheckResult:
        offenders: list[Evidence] = []
        for phrase in check.phrases:
            idx = self._find_phrase(phrase)
            if idx >= 0:
                offenders.append(
                    self._evidence(idx, idx + len(phrase), f'prohibited language "{phrase}"')
                )
        return CheckResult(
            check.id,
            check.type,
            not offenders,
            check.required,
            "no prohibited language found"
            if not offenders
            else f"{len(offenders)} prohibited phrase(s) present",
            offenders,
        )

    def _regex(self, check: RegexCheck) -> CheckResult:
        m = check.compiled.search(self.text)
        if m:
            return CheckResult(
                check.id,
                check.type,
                True,
                check.required,
                "pattern matched",
                [
                    self._evidence(
                        m.start(), m.end(), "pattern match", re.sub(r"\s+", " ", m.group(0))[:400]
                    )
                ],
            )
        return CheckResult(
            check.id,
            check.type,
            False,
            check.required,
            f"pattern did not match: {check.description or check.pattern[:80]}",
        )

    def _prohibited_regex(self, check: ProhibitedRegexCheck) -> CheckResult:
        """Inverse of :meth:`_regex`: a match is the finding."""
        offenders = [
            self._evidence(
                m.start(), m.end(), "prohibited pattern", re.sub(r"\s+", " ", m.group(0))[:400]
            )
            for m in check.compiled.finditer(self.text)
        ]
        return CheckResult(
            check.id,
            check.type,
            not offenders,
            check.required,
            "no prohibited pattern found"
            if not offenders
            else f"{len(offenders)} match(es) of prohibited pattern",
            offenders,
        )

    def _signature_block(self, check: SignatureBlockCheck) -> CheckResult:
        hits = find_signature_blocks(self.text, check.parties)
        evidence: list[Evidence] = []
        missing: list[str] = []
        undated: list[str] = []

        for party, party_hits in hits.items():
            if not party_hits:
                missing.append(party.value)
                continue
            best = next((h for h in party_hits if h.has_date), party_hits[0])
            evidence.append(
                self._evidence(best.start, best.end, f"{party.value} signature line", best.excerpt)
            )
            if check.require_date and not any(h.has_date for h in party_hits):
                undated.append(party.value)

        problems = []
        if missing:
            problems.append("no signature line for " + ", ".join(missing))
        if undated:
            problems.append("no date line beside " + ", ".join(undated))

        return CheckResult(
            check.id,
            check.type,
            not problems,
            check.required,
            "; ".join(problems)
            if problems
            else "signature lines present for " + ", ".join(p.value for p in check.parties),
            evidence,
        )

    def _numeric_near(self, check: NumericNearCheck) -> CheckResult:
        hits, notes = find_numeric_near(
            self.text, check.anchors, check.kind, check.window, check.min_value
        )
        if hits:
            hit = hits[0]
            return CheckResult(
                check.id,
                check.type,
                True,
                check.required,
                f'{check.kind} value {hit.raw} found near "{hit.anchor}"',
                [self._evidence(hit.start, hit.end, f'{check.kind} near "{hit.anchor}"', hit.raw)],
                notes,
            )
        detail = (
            "; ".join(notes)
            if notes
            else f"no {check.kind} value near " + ", ".join(f'"{a}"' for a in check.anchors[:4])
        )
        return CheckResult(check.id, check.type, False, check.required, detail, [], notes)

    def _cross_reference(self, check: CrossReferenceCheck) -> CheckResult:
        for label in check.labels:
            idx = self._find_phrase(label)
            if idx >= 0:
                return CheckResult(
                    check.id,
                    check.type,
                    True,
                    check.required,
                    f'reference to "{label}" present',
                    [self._evidence(idx, idx + len(label), f'reference "{label}"')],
                )
        return CheckResult(
            check.id,
            check.type,
            False,
            check.required,
            "no reference to " + ", ".join(f'"{lbl}"' for lbl in check.labels),
        )

    # ---------------------------------------------------------- requirement
    def evaluate(self, requirement: Requirement) -> DeterministicResult:
        applicable, reasons, uncertain = evaluate_gates(requirement.applies_when, self.facts)
        if not applicable:
            return DeterministicResult(
                requirement_id=requirement.id,
                verdict=Verdict.NOT_APPLICABLE,
                applicable=False,
                applicability_reasons=reasons,
                applicability_uncertain=uncertain,
                summary="requirement does not apply to this transaction",
            )

        results = [self.run_check(c) for c in requirement.checks]
        required = [r for r in results if r.required]

        if not required:
            # Only corroborating checks: no deterministic opinion either way.
            verdict = Verdict.UNKNOWN
            summary = "no required deterministic checks; awaiting semantic review"
        elif requirement.combine == "any":
            passed = any(r.passed for r in required)
            verdict = Verdict.PASS if passed else Verdict.FAIL
            summary = (
                "at least one required check passed" if passed else "every required check failed"
            )
        else:
            failed = [r for r in required if not r.passed]
            verdict = Verdict.PASS if not failed else Verdict.FAIL
            summary = (
                "all required checks passed"
                if not failed
                else f"{len(failed)} of {len(required)} required checks failed"
            )

        return DeterministicResult(
            requirement_id=requirement.id,
            verdict=verdict,
            applicable=True,
            applicability_reasons=reasons,
            applicability_uncertain=uncertain,
            checks=results,
            summary=summary,
        )

    def evaluate_all(self, requirements: list[Requirement]) -> list[DeterministicResult]:
        """Evaluate every requirement. The completeness guarantee lives here.

        One result per requirement, in pack order, always - the count is asserted
        by the caller so a requirement can never be silently dropped.
        """
        results = [self.evaluate(r) for r in requirements]
        if len(results) != len(requirements):  # pragma: no cover - defensive
            raise AssertionError(
                f"deterministic engine produced {len(results)} results for "
                f"{len(requirements)} requirements"
            )
        return results


__all__ = [
    "CheckResult",
    "DeterministicEngine",
    "DeterministicResult",
    "Evidence",
]
