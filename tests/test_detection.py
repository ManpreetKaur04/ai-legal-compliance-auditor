"""The deterministic engine, and the exact-defect contract on the samples."""

from __future__ import annotations

from lca.detect.deterministic import DeterministicEngine
from lca.detect.money import find_numeric_near
from lca.detect.signatures import find_signature_blocks
from lca.rules.schema import Party, Verdict
from lca.sampledata import SEEDED_DEFECTS


class TestSampleContract:
    """The headline assertion: exactly the seeded defects, and nothing else."""

    def test_clean_contract_has_no_false_positives(self, compliant, requirements):
        parsed, facts = compliant
        results = DeterministicEngine(parsed, facts).evaluate_all(requirements)
        failed = [r.requirement_id for r in results if r.verdict is Verdict.FAIL]
        assert failed == [], f"false positives on a compliant contract: {failed}"

    def test_defective_contract_finds_every_seeded_defect(self, defective, requirements):
        parsed, facts = defective
        results = DeterministicEngine(parsed, facts).evaluate_all(requirements)
        failed = {r.requirement_id for r in results if r.verdict is Verdict.FAIL}
        seeded = {d.requirement_id for d in SEEDED_DEFECTS}
        assert seeded - failed == set(), f"missed: {seeded - failed}"

    def test_defective_contract_reports_nothing_extra(self, defective, requirements):
        parsed, facts = defective
        results = DeterministicEngine(parsed, facts).evaluate_all(requirements)
        failed = {r.requirement_id for r in results if r.verdict is Verdict.FAIL}
        seeded = {d.requirement_id for d in SEEDED_DEFECTS}
        assert failed - seeded == set(), f"unexpected findings: {failed - seeded}"

    def test_one_result_per_requirement(self, defective, requirements):
        parsed, facts = defective
        results = DeterministicEngine(parsed, facts).evaluate_all(requirements)
        assert len(results) == len(requirements)
        assert {r.requirement_id for r in results} == {r.id for r in requirements}

    def test_findings_carry_locatable_evidence(self, defective, requirements):
        parsed, facts = defective
        results = DeterministicEngine(parsed, facts).evaluate_all(requirements)
        prohibited = next(r for r in results if r.requirement_id == "FED-FAIRHOUSING-001")
        evidence = prohibited.evidence
        assert evidence, "a prohibited-language finding must quote the offending text"
        for e in evidence:
            assert parsed.text[e.start : e.end]
            assert e.page == 1


class TestCheckTypes:
    def test_any_phrase_tolerates_a_line_wrap(self, compliant, by_id):
        """The phrase spans a newline in the source; it must still be found."""
        parsed, facts = compliant
        engine = DeterministicEngine(parsed, facts)
        result = engine.evaluate(by_id["FED-LEAD-001"])
        assert result.verdict is Verdict.PASS

    def test_absent_phrase_flags_a_prohibited_waiver(self, defective, by_id):
        parsed, facts = defective
        engine = DeterministicEngine(parsed, facts)
        result = engine.evaluate(by_id["CA-TDS-001"])
        waiver = next(c for c in result.checks if c.check_id == "tds-not-waived")
        assert not waiver.passed
        assert waiver.evidence

    def test_prohibited_regex_passes_on_clean_text(self, compliant, by_id):
        """Regression: written as a positive regex, this failed clean contracts."""
        parsed, facts = compliant
        engine = DeterministicEngine(parsed, facts)
        result = engine.evaluate(by_id["FED-FAIRHOUSING-001"])
        steering = next(c for c in result.checks if c.check_id == "no-steering-language")
        assert steering.passed
        assert result.verdict is Verdict.PASS

    def test_combine_any_needs_only_one(self, compliant, by_id):
        parsed, facts = compliant
        result = DeterministicEngine(parsed, facts).evaluate(by_id["CA-DETECTORS-001"])
        assert result.verdict is Verdict.PASS

    def test_gated_requirement_marked_not_applicable(self, compliant, by_id, tmp_path):
        """A 2005-built property is outside the lead-paint rule."""
        from lca.ingest.facts import DocumentFacts

        parsed, _ = compliant
        modern = DocumentFacts(year_built=2005)
        result = DeterministicEngine(parsed, modern).evaluate(by_id["FED-LEAD-001"])
        assert result.verdict is Verdict.NOT_APPLICABLE

    def test_unknown_year_keeps_the_requirement_in_scope(self, compliant, by_id):
        from lca.ingest.facts import DocumentFacts

        parsed, _ = compliant
        result = DeterministicEngine(parsed, DocumentFacts()).evaluate(by_id["FED-LEAD-001"])
        assert result.verdict is not Verdict.NOT_APPLICABLE
        assert result.applicability_uncertain


class TestNumericNear:
    def test_finds_a_currency_amount(self):
        hits, notes = find_numeric_near(
            "Documentary Transfer Tax. The tax is $1,413.50, computed at",
            ["documentary transfer tax"],
            "currency",
            300,
        )
        assert hits and hits[0].value == 1413.50

    def test_blank_field_is_reported_distinctly(self):
        """Naming a tax and leaving the amount blank discloses nothing."""
        hits, notes = find_numeric_near(
            "Documentary Transfer Tax. The tax is $____, computed",
            ["documentary transfer tax"],
            "currency",
            300,
        )
        assert not hits
        assert notes and "blank fill-in rule" in notes[0]

    def test_min_value_filters_noise(self):
        hits, _ = find_numeric_near(
            "Purchase price of $5.00 administrative fee",
            ["purchase price"],
            "currency",
            200,
            min_value=1000,
        )
        assert not hits

    def test_finds_a_date(self):
        hits, _ = find_numeric_near(
            "Closing shall occur on or before May 29, 2026, or within",
            ["closing shall occur"],
            "date",
            200,
        )
        assert hits


class TestSignatures:
    def test_labelled_ruled_line_detected(self):
        hits = find_signature_blocks("Buyer: ____ Date: ____", [Party.BUYER])
        assert hits[Party.BUYER]
        assert hits[Party.BUYER][0].has_date

    def test_mark_before_label_detected(self):
        hits = find_signature_blocks("______________, Seller", [Party.SELLER])
        assert hits[Party.SELLER]

    def test_conformed_signature_detected(self):
        hits = find_signature_blocks("/s/ Buyer", [Party.BUYER])
        assert hits[Party.BUYER]

    def test_synonyms_accepted(self):
        hits = find_signature_blocks("Purchaser: ____", [Party.BUYER])
        assert hits[Party.BUYER]

    def test_missing_party_reported(self):
        hits = find_signature_blocks("Buyer: ____", [Party.BUYER, Party.SELLER])
        assert hits[Party.BUYER] and not hits[Party.SELLER]

    def test_undated_signature_detected(self):
        hits = find_signature_blocks("Buyer: ____________", [Party.BUYER])
        assert hits[Party.BUYER] and not hits[Party.BUYER][0].has_date
