"""The safety argument, cell by cell.

Every row of the policy table in :mod:`lca.audit.merge` gets a test. The one
that matters most is :class:`TestCriticalCannotBeCleared` - if that ever goes
green-to-red, the central promise of this project is broken.
"""

from __future__ import annotations

import pytest

from lca.ai.reviewer import ReviewStatus
from lca.audit.merge import merge, overall_verdict
from lca.audit.verify import QuoteVerifier
from lca.config import CFG
from lca.detect.deterministic import DeterministicEngine
from lca.rules.schema import Severity, Verdict
from tests.conftest import review

# Quotes that really are in each sample, plus one that is in neither. Using a
# quote from the wrong sample makes a "satisfied" review verify as *unverified*
# and silently tests a different policy cell than intended - which is exactly
# what happened the first time these were written.
COMPLIANT_QUOTE = "Buyer has received the federally approved"
DEFECTIVE_QUOTE = "Buyer accepts the Property AS-IS, WHERE-IS"
FAKE_QUOTE = "Seller warrants the roof is free from all defects whatsoever"


def _evaluate(parsed, facts, requirement):
    return DeterministicEngine(parsed, facts).evaluate(requirement)


class TestCriticalCannotBeCleared:
    """The promise: the model may never clear a critical deterministic failure."""

    def test_confident_model_cannot_clear_a_critical_failure(self, defective, by_id):
        parsed, facts = defective
        req = by_id["FED-LEAD-001"]
        assert req.severity is Severity.CRITICAL

        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.FAIL, "sample must fail this requirement"

        verifier = QuoteVerifier(parsed)
        # The quote must actually be in *this* document, or the review lands in
        # the "unverified" branch and this test would not exercise the promise.
        assert verifier.check(DEFECTIVE_QUOTE).verified

        finding = merge(
            req,
            det,
            review(req.id, satisfied=True, confidence=1.0, quotes=[DEFECTIVE_QUOTE]),
            verifier,
        )
        assert finding.verdict is Verdict.FAIL
        assert finding.blocking
        assert "not permitted to clear" in finding.rationale

    def test_model_agreement_does_not_change_a_critical_failure(self, defective, by_id):
        parsed, facts = defective
        req = by_id["FED-LEAD-001"]
        det = _evaluate(parsed, facts, req)
        for outcome in (
            review(req.id, satisfied=False),
            review(req.id, satisfied=True, confidence=1.0, quotes=[DEFECTIVE_QUOTE]),
            review(req.id, status=ReviewStatus.NO_CREDENTIALS),
            review(req.id, status=ReviewStatus.API_ERROR),
            review(req.id, status=ReviewStatus.REFUSED),
        ):
            finding = merge(req, det, outcome, QuoteVerifier(parsed))
            assert finding.verdict is Verdict.FAIL, outcome.status

    def test_advisory_may_be_cleared(self, defective, by_id):
        """Contrast: on an advisory requirement the model *is* allowed to clear."""
        parsed, facts = defective
        req = by_id["CA-WATERFIXTURE-001"]
        assert req.severity is Severity.ADVISORY
        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.FAIL

        finding = merge(
            req,
            det,
            review(req.id, satisfied=True, confidence=0.95, quotes=[DEFECTIVE_QUOTE]),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.PASS
        assert "advisory" in finding.rationale

    def test_major_disagreement_escalates_rather_than_resolving(self, defective, by_id):
        parsed, facts = defective
        req = by_id["CA-SUPPTAX-001"]
        assert req.severity is Severity.MAJOR
        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.FAIL

        finding = merge(
            req,
            det,
            review(
                req.id,
                satisfied=True,
                confidence=0.99,
                quotes=["Documentary Transfer Tax. The county documentary transfer tax"],
            ),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.REVIEW
        assert "disagree" in finding.rationale


class TestModelCanEscalate:
    """The other direction: the model must be able to add concerns."""

    def test_model_can_escalate_a_deterministic_pass(self, compliant, by_id):
        parsed, facts = compliant
        req = by_id["FED-LEAD-001"]
        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.PASS

        finding = merge(
            req, det, review(req.id, satisfied=False, confidence=0.9), QuoteVerifier(parsed)
        )
        assert finding.verdict is Verdict.REVIEW
        assert finding.escalated_by_ai

    def test_concerns_on_a_critical_pass_escalate(self, compliant, by_id):
        parsed, facts = compliant
        req = by_id["FED-LEAD-001"]
        det = _evaluate(parsed, facts, req)
        finding = merge(
            req,
            det,
            review(
                req.id,
                satisfied=True,
                confidence=0.95,
                quotes=[COMPLIANT_QUOTE],
                concerns=["an as-is clause three sections later disclaims this"],
            ),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.REVIEW
        assert finding.escalated_by_ai
        assert finding.concerns

    def test_concerns_on_a_major_pass_are_recorded_not_escalated(self, compliant, by_id):
        parsed, facts = compliant
        req = by_id["CA-SUPPTAX-001"]
        assert req.severity is Severity.MAJOR
        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.PASS
        finding = merge(
            req,
            det,
            review(
                req.id,
                satisfied=True,
                confidence=0.9,
                quotes=["Buyer is hereby notified that, because this"],
                concerns=["the notice is brief"],
            ),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.PASS
        assert finding.concerns, "the concern must still be recorded"


class TestFabricatedEvidence:
    """A quote that is not in the document cannot support anything."""

    def test_fabricated_quotes_cannot_clear_a_finding(self, defective, by_id):
        parsed, facts = defective
        req = by_id["CA-SUPPTAX-001"]
        det = _evaluate(parsed, facts, req)
        assert det.verdict is Verdict.FAIL

        finding = merge(
            req,
            det,
            review(req.id, satisfied=True, confidence=1.0, quotes=[FAKE_QUOTE]),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.FAIL
        assert "no quote that could be located" in finding.rationale
        assert finding.verified is not None
        assert finding.verified.fabricated

    def test_satisfied_with_no_quotes_cannot_clear(self, defective, by_id):
        parsed, facts = defective
        req = by_id["CA-SUPPTAX-001"]
        det = _evaluate(parsed, facts, req)
        finding = merge(
            req,
            det,
            review(req.id, satisfied=True, confidence=1.0, quotes=[]),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.FAIL

    def test_negative_findings_need_no_evidence(self, compliant, by_id):
        """Absence has nothing to quote; demanding a quote would suppress it."""
        parsed, facts = compliant
        req = by_id["FED-LEAD-001"]
        det = _evaluate(parsed, facts, req)
        finding = merge(
            req,
            det,
            review(req.id, satisfied=False, confidence=0.85, quotes=[]),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.REVIEW
        assert finding.escalated_by_ai

    def test_low_confidence_cannot_clear(self, defective, by_id):
        parsed, facts = defective
        req = by_id["CA-SUPPTAX-001"]
        det = _evaluate(parsed, facts, req)
        low = CFG.policy.min_ai_confidence_to_clear - 0.2
        finding = merge(
            req,
            det,
            review(
                req.id,
                satisfied=True,
                confidence=low,
                quotes=["Documentary Transfer Tax. The county documentary transfer tax"],
            ),
            QuoteVerifier(parsed),
        )
        assert finding.verdict is Verdict.FAIL
        assert "below the" in finding.rationale


class TestDegradedOperation:
    """With no model at all, the deterministic verdict must stand unchanged."""

    @pytest.mark.parametrize(
        "status",
        [
            ReviewStatus.NO_CREDENTIALS,
            ReviewStatus.API_ERROR,
            ReviewStatus.REFUSED,
            ReviewStatus.INVALID_OUTPUT,
        ],
    )
    def test_every_failure_mode_preserves_the_deterministic_verdict(
        self, defective, compliant, by_id, status
    ):
        req = by_id["FED-LEAD-001"]
        for parsed, facts, expected in (
            (*defective, Verdict.FAIL),
            (*compliant, Verdict.PASS),
        ):
            det = _evaluate(parsed, facts, req)
            finding = merge(req, det, review(req.id, status=status), QuoteVerifier(parsed))
            assert finding.verdict is expected
            assert finding.deterministic_only

    def test_no_outcome_at_all_is_handled(self, defective, by_id):
        parsed, facts = defective
        req = by_id["FED-LEAD-001"]
        det = _evaluate(parsed, facts, req)
        finding = merge(req, det, None, QuoteVerifier(parsed))
        assert finding.verdict is Verdict.FAIL
        assert finding.deterministic_only


class TestOverallVerdict:
    def test_critical_failure_blocks(self, defective, requirements, by_id):
        parsed, facts = defective
        engine = DeterministicEngine(parsed, facts)
        findings = [merge(r, engine.evaluate(r), None, QuoteVerifier(parsed)) for r in requirements]
        verdict, reason = overall_verdict(findings)
        assert verdict == "BLOCK"
        assert "critical" in reason

    def test_clean_contract_passes(self, compliant, requirements):
        parsed, facts = compliant
        engine = DeterministicEngine(parsed, facts)
        findings = [merge(r, engine.evaluate(r), None, QuoteVerifier(parsed)) for r in requirements]
        verdict, _ = overall_verdict(findings)
        assert verdict == "PASS"

    def test_review_when_only_non_critical_problems(self, compliant, by_id):
        parsed, facts = compliant
        req = by_id["CA-SUPPTAX-001"]
        det = _evaluate(parsed, facts, req)
        finding = merge(req, det, review(req.id, satisfied=False), QuoteVerifier(parsed))
        verdict, _ = overall_verdict([finding])
        assert verdict == "REVIEW"
