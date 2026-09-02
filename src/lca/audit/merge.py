"""The fail-safe merge policy - the heart of this project.

Two detectors examine every requirement. They can disagree, and *how* the
disagreement is resolved is the entire safety argument:

    The model may escalate a concern. It may never clear a deterministic
    failure on a critical requirement.

That asymmetry is the answer to "how do we stop the AI missing a critical
loophole". The model is not in the path that decides whether a requirement was
examined - the deterministic engine examines all of them, mechanically, and it
still runs when there is no network, no API key, and no budget. What the model
adds is judgement the checks cannot express: that a nominally present disclosure
is undercut by a waiver three clauses later, that a statutorily prescribed
notice was paraphrased, that a required amount is a blank line. Those are things
it can only ever make the report *more* cautious about.

Direction of travel by severity:

| Deterministic | Model         | critical | major  | advisory |
|---------------|---------------|----------|--------|----------|
| PASS          | satisfied     | PASS     | PASS   | PASS     |
| PASS          | not satisfied | REVIEW   | REVIEW | REVIEW   |
| PASS          | concerns only | REVIEW   | PASS*  | PASS*    |
| PASS          | unavailable   | PASS*    | PASS*  | PASS*    |
| FAIL          | satisfied     | **FAIL** | REVIEW | PASS     |
| FAIL          | not satisfied | FAIL     | FAIL   | FAIL     |
| FAIL          | unavailable   | FAIL     | FAIL   | FAIL     |

``*`` the concerns are still recorded on the finding, and a run with no model is
marked degraded at the report level.

The one cell that matters most is FAIL/satisfied/critical. Everything else is
detail; that cell is the promise.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from lca.ai.reviewer import ReviewOutcome
from lca.audit.verify import QuoteVerifier, VerifiedReview
from lca.config import CFG, PolicyConfig
from lca.detect.deterministic import DeterministicResult, Evidence
from lca.rules.schema import Requirement, Severity, Verdict


@dataclass
class Finding:
    """One requirement, both opinions, and the merged verdict with its reason."""

    requirement: Requirement
    verdict: Verdict
    rationale: str
    deterministic: DeterministicResult
    ai: ReviewOutcome | None = None
    verified: VerifiedReview | None = None
    evidence: list[Evidence] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    missing_elements: list[str] = field(default_factory=list)
    #: True when the model moved this finding toward more scrutiny.
    escalated_by_ai: bool = False
    #: True when the model was consulted and returned a usable answer.
    ai_considered: bool = False
    #: True when this verdict rests on deterministic evidence alone.
    deterministic_only: bool = False

    @property
    def severity(self) -> Severity:
        return self.requirement.severity

    @property
    def blocking(self) -> bool:
        return self.verdict is Verdict.FAIL and self.severity is Severity.CRITICAL

    @property
    def needs_attention(self) -> bool:
        return self.verdict in (Verdict.FAIL, Verdict.REVIEW, Verdict.UNKNOWN)

    def as_dict(self) -> dict:
        return {
            "requirement_id": self.requirement.id,
            "title": self.requirement.title,
            "severity": self.severity.value,
            "citation": self.requirement.citation,
            "verdict": self.verdict.value,
            "rationale": self.rationale,
            "remediation": self.requirement.remediation,
            "escalated_by_ai": self.escalated_by_ai,
            "ai_considered": self.ai_considered,
            "deterministic_only": self.deterministic_only,
            "concerns": list(self.concerns),
            "missing_elements": list(self.missing_elements),
            "evidence": [e.as_dict() for e in self.evidence],
            "deterministic": self.deterministic.as_dict(),
            "ai": self.ai.as_dict() if self.ai else None,
            "evidence_verification": self.verified.as_dict() if self.verified else None,
        }


def _ai_opinion(
    outcome: ReviewOutcome | None,
    verified: VerifiedReview | None,
    policy: PolicyConfig,
) -> tuple[str, str]:
    """Reduce the model's answer to one of four states, with a reason.

    States: ``satisfied``, ``not_satisfied``, ``unverified``, ``absent``.

    ``unverified`` is the important one. A model that says "satisfied" and backs
    it with quotes that are not in the document has produced the single most
    dangerous output in this system, and it is treated as no opinion at all
    rather than as a positive finding.
    """
    if outcome is None or not outcome.ok or outcome.review is None:
        # Kept terse on purpose. The full explanation (missing credential, HTTP
        # status, refusal category) belongs once in the report's degraded banner,
        # not repeated verbatim inside all nineteen rationales.
        short = {
            "no_credentials": "no Claude credential was available",
            "disabled": "semantic review is switched off for this requirement",
            "refused": "the model declined the request",
            "invalid_output": "the model returned unusable output",
            "api_error": "the API call failed",
        }
        reason = (
            short.get(outcome.status.value, "semantic review did not run")
            if outcome
            else "semantic review did not run"
        )
        return "absent", reason

    review = outcome.review
    if not review.satisfied:
        # A negative finding needs no quote: absence has nothing to quote.
        return (
            "not_satisfied",
            f"model reports the requirement unmet (confidence {review.confidence:.2f})",
        )

    if review.confidence < policy.min_ai_confidence_to_clear:
        return "unverified", (
            f"model reports the requirement met but only at confidence "
            f"{review.confidence:.2f}, below the {policy.min_ai_confidence_to_clear:.2f} "
            "threshold required to clear a finding"
        )

    if policy.verify_ai_evidence and (verified is None or not verified.has_verified_evidence):
        fabricated = len(verified.fabricated) if verified else 0
        return "unverified", (
            "model reports the requirement met but supplied no quote that could be "
            "located in the document"
            + (f" ({fabricated} quote(s) did not appear in the text)" if fabricated else "")
        )

    return "satisfied", (
        f"model reports the requirement met at confidence {review.confidence:.2f}, "
        f"supported by {verified.verified_count if verified else 0} verified quote(s)"
    )


def merge(
    requirement: Requirement,
    deterministic: DeterministicResult,
    outcome: ReviewOutcome | None,
    verifier: QuoteVerifier | None = None,
    policy: PolicyConfig | None = None,
) -> Finding:
    """Combine both detectors under the fail-safe policy."""
    policy = policy or CFG.policy
    severity = requirement.severity

    verified: VerifiedReview | None = None
    if outcome is not None and outcome.ok and outcome.review is not None and verifier:
        verified = verifier.verify(outcome.review.quotes, label="model-cited text")

    opinion, ai_reason = _ai_opinion(outcome, verified, policy)
    ai_considered = opinion in ("satisfied", "not_satisfied", "unverified")

    concerns = list(outcome.review.concerns) if outcome and outcome.ok and outcome.review else []
    missing = (
        list(outcome.review.missing_elements) if outcome and outcome.ok and outcome.review else []
    )
    for check in deterministic.failed_required:
        missing.append(f"{check.check_id}: {check.detail}")

    evidence = list(deterministic.evidence)
    if verified:
        evidence.extend(verified.evidence)

    def finish(verdict: Verdict, rationale: str, escalated: bool = False) -> Finding:
        return Finding(
            requirement=requirement,
            verdict=verdict,
            rationale=rationale,
            deterministic=deterministic,
            ai=outcome,
            verified=verified,
            evidence=evidence,
            concerns=concerns,
            missing_elements=missing,
            escalated_by_ai=escalated,
            ai_considered=ai_considered,
            deterministic_only=not ai_considered,
        )

    # ---- not applicable -------------------------------------------------
    if deterministic.verdict is Verdict.NOT_APPLICABLE:
        return finish(
            Verdict.NOT_APPLICABLE,
            "; ".join(deterministic.applicability_reasons) or "requirement does not apply",
        )

    det_authoritative = severity.value in policy.deterministic_authoritative
    ai_may_clear = severity.value in policy.ai_may_clear

    # ---- deterministic failure -----------------------------------------
    if deterministic.verdict is Verdict.FAIL:
        if opinion == "satisfied":
            if det_authoritative:
                return finish(
                    Verdict.FAIL,
                    f"{deterministic.summary}. The model considers the requirement met "
                    f"({ai_reason}), but this is a {severity.value} requirement and a "
                    "deterministic failure on one is final - the model is not permitted "
                    "to clear it. Human review is required to close this finding.",
                )
            if ai_may_clear:
                return finish(
                    Verdict.PASS,
                    f"{deterministic.summary}, but this is an {severity.value} "
                    f"requirement and the model cleared it: {ai_reason}.",
                )
            return finish(
                Verdict.REVIEW,
                f"The detectors disagree: {deterministic.summary}, while {ai_reason}. "
                f"On a {severity.value} requirement a disagreement is escalated to a "
                "human rather than resolved automatically.",
            )
        if opinion == "unverified":
            return finish(
                Verdict.FAIL,
                f"{deterministic.summary}. {ai_reason[0].upper()}{ai_reason[1:]}, so it "
                "does not disturb the deterministic finding.",
            )
        if opinion == "not_satisfied":
            return finish(
                Verdict.FAIL,
                f"Both detectors agree the requirement is unmet: {deterministic.summary}; "
                f"{ai_reason}.",
            )
        return finish(
            Verdict.FAIL,
            f"{deterministic.summary}. Semantic review did not run ({ai_reason}), so the "
            "deterministic verdict stands.",
        )

    # ---- deterministic pass --------------------------------------------
    if deterministic.verdict is Verdict.PASS:
        if opinion == "not_satisfied":
            return finish(
                Verdict.REVIEW,
                f"The deterministic checks passed ({deterministic.summary}), but the model "
                f"judges the requirement unmet in substance: {ai_reason}. This is the case "
                "the checks cannot see - required words present but not doing their job - "
                "so it is escalated for human review.",
                escalated=True,
            )
        if opinion == "satisfied" and concerns and severity is Severity.CRITICAL:
            return finish(
                Verdict.REVIEW,
                f"Both detectors consider the requirement met, but the model raised "
                f"{len(concerns)} concern(s) about it. On a critical requirement any "
                "unresolved concern is escalated rather than recorded and passed over.",
                escalated=True,
            )
        if opinion == "satisfied":
            return finish(Verdict.PASS, f"{deterministic.summary}; {ai_reason}.")
        if opinion == "unverified":
            return finish(
                Verdict.PASS,
                f"{deterministic.summary}. The model's confirmation was not usable "
                f"({ai_reason}), but the deterministic evidence stands on its own.",
            )
        if policy.require_ai_confirmation_for_critical and severity is Severity.CRITICAL:
            return finish(
                Verdict.REVIEW,
                f"{deterministic.summary}, but policy requires an affirmative semantic "
                f"confirmation before a critical requirement may pass, and semantic "
                f"review did not run ({ai_reason}).",
            )
        return finish(
            Verdict.PASS,
            f"{deterministic.summary}. Semantic review did not run ({ai_reason}); this "
            "verdict rests on deterministic evidence alone.",
        )

    # ---- deterministic UNKNOWN (only corroborating checks) --------------
    if opinion == "satisfied":
        return finish(
            Verdict.PASS,
            f"No required deterministic check applies to this requirement; {ai_reason}.",
        )
    if opinion == "not_satisfied":
        return finish(
            Verdict.FAIL,
            f"No required deterministic check applies to this requirement, and {ai_reason}.",
            escalated=True,
        )
    return finish(
        Verdict.UNKNOWN,
        f"This requirement has no required deterministic check and semantic review did "
        f"not run ({ai_reason}), so it could not be evaluated. It must be reviewed "
        "manually.",
    )


def overall_verdict(findings: list[Finding]) -> tuple[str, str]:
    """Roll findings up into one decision, weighted to the worst outcome."""
    blocking = [f for f in findings if f.blocking]
    if blocking:
        ids = ", ".join(f.requirement.id for f in blocking[:5])
        return "BLOCK", (
            f"{len(blocking)} critical requirement(s) failed ({ids}"
            f"{', ...' if len(blocking) > 5 else ''}). Do not execute until resolved."
        )

    fails = [f for f in findings if f.verdict is Verdict.FAIL]
    reviews = [f for f in findings if f.verdict in (Verdict.REVIEW, Verdict.UNKNOWN)]
    if fails or reviews:
        parts = []
        if fails:
            parts.append(f"{len(fails)} failed requirement(s)")
        if reviews:
            parts.append(f"{len(reviews)} requiring human review")
        return "REVIEW", " and ".join(parts) + "."

    return "PASS", (
        f"All {len(findings)} evaluated requirements passed. This is a completeness "
        "result against the loaded rule packs, not a legal opinion."
    )


__all__ = ["Finding", "merge", "overall_verdict"]
