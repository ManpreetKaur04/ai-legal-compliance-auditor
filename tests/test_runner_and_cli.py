"""End-to-end behaviour, the completeness guarantee, and the AI cache path."""

from __future__ import annotations

import json

import pytest

from lca.ai.cache import ReviewCache, cache_key
from lca.ai.reviewer import AIReviewer, ClauseReview, ReviewStatus
from lca.audit.runner import audit, critical_failures, estimate_cost
from lca.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_PASS, build_parser, main
from lca.rules.schema import Severity, Verdict
from lca.sampledata import SEEDED_DEFECTS


@pytest.fixture(scope="module")
def defective_report(samples_dir, tmp_path_factory):
    return audit(samples_dir / "defective_agreement.txt", offline=True, use_cache=False)


@pytest.fixture(scope="module")
def compliant_report(samples_dir):
    return audit(samples_dir / "compliant_agreement.txt", offline=True, use_cache=False)


class TestCompletenessGuarantee:
    """Every requirement gets a verdict, always. This is the core promise."""

    def test_every_requirement_has_a_finding(self, defective_report, requirements):
        ids = {f.requirement.id for f in defective_report.findings}
        assert ids == {r.id for r in requirements}

    def test_every_finding_has_a_rationale(self, defective_report):
        for f in defective_report.findings:
            assert f.rationale.strip(), f.requirement.id

    def test_report_counts_reconcile(self, defective_report):
        counts = defective_report.counts()
        total = sum(counts[s.value]["total"] for s in Severity)
        assert total == len(defective_report.findings)

    def test_offline_run_still_reaches_block(self, defective_report):
        """The whole point of the fallback: no AI, still a blocking verdict."""
        assert defective_report.verdict == "BLOCK"
        assert critical_failures(defective_report)

    def test_offline_run_is_marked_degraded(self, defective_report):
        assert defective_report.degraded
        assert any("Semantic review did not run" in d for d in defective_report.degraded)

    def test_deterministic_only_criticals_are_surfaced(self, defective_report):
        """Passing a critical on patterns alone must be stated, not implied."""
        flagged = defective_report.deterministic_only_critical
        assert flagged
        assert all(f.deterministic_only for f in flagged)

    def test_clean_contract_passes_offline(self, compliant_report):
        assert compliant_report.verdict == "PASS"
        assert not [f for f in compliant_report.findings if f.verdict is Verdict.FAIL]

    def test_seeded_defects_appear_in_the_report(self, defective_report):
        failing = {f.requirement.id for f in defective_report.findings if f.verdict is Verdict.FAIL}
        assert {d.requirement_id for d in SEEDED_DEFECTS} <= failing


class TestReportOutput:
    def test_json_is_serialisable_and_complete(self, defective_report, tmp_path):
        path = defective_report.save_json(tmp_path / "r.json")
        data = json.loads(path.read_text())
        assert data["verdict"] == "BLOCK"
        assert len(data["findings"]) == len(defective_report.findings)
        assert data["completeness"]["requirements_in_scope"] == len(defective_report.findings)
        assert data["disclaimer"]
        assert all(p["checksum_sha256"] for p in data["rule_packs"])

    def test_markdown_contains_the_essentials(self, defective_report, tmp_path):
        md = defective_report.save_markdown(tmp_path / "r.md").read_text()
        assert "**Verdict: BLOCK**" in md
        assert "degraded" in md.lower()
        assert "Rule packs applied" in md
        assert "not legal advice" in md
        for f in defective_report.blocking:
            assert f.requirement.id in md

    def test_passing_requirements_are_listed_too(self, compliant_report, tmp_path):
        """A compliance record must show what was checked, not just failures."""
        md = compliant_report.save_markdown(tmp_path / "c.md").read_text()
        assert "## Passed" in md
        assert "CORE-PRICE-001" in md

    def test_remediation_present_for_failures(self, defective_report, tmp_path):
        md = defective_report.save_markdown(tmp_path / "r.md").read_text()
        assert "**Remediation:**" in md

    def test_cost_estimate_empty_without_usage(self, defective_report):
        assert estimate_cost(defective_report) == {}


class TestCachedSemanticPath:
    """Exercise the full AI path offline, from a pre-seeded cache."""

    def test_cached_review_is_used_without_credentials(self, samples_dir, tmp_path, by_id):
        req = by_id["CA-SUPPTAX-001"]
        text = (samples_dir / "defective_agreement.txt").read_text()

        reviewer = AIReviewer(
            text, "defective_agreement.txt", offline=True, use_cache=True, cache_dir=tmp_path
        )
        # Seed the cache with a recorded review under the reviewer's own key.
        from lca.ai import prompts

        question = prompts.build_question(req)
        key = cache_key(
            model=reviewer.cfg.model,
            system=reviewer._system_fingerprint,
            question=question,
            requirement_id=req.id,
        )
        ReviewCache(tmp_path).put(
            key,
            {
                "requirement_id": req.id,
                "review": ClauseReview(
                    satisfied=False,
                    confidence=0.92,
                    reasoning="no supplemental tax notice appears anywhere",
                    quotes=[],
                    missing_elements=["supplemental property tax notice"],
                    concerns=["the agreement is silent on reassessment"],
                ).model_dump(),
                "usage": {"input_tokens": 4000, "output_tokens": 200},
            },
        )

        outcome = reviewer.review(req)
        assert outcome.ok and outcome.cached
        assert outcome.review.satisfied is False
        assert outcome.usage["input_tokens"] == 4000

    def test_stale_cache_entry_falls_through(self, tmp_path, by_id):
        req = by_id["CA-SUPPTAX-001"]
        reviewer = AIReviewer("text", "x.txt", offline=True, use_cache=True, cache_dir=tmp_path)
        from lca.ai import prompts

        key = cache_key(
            model=reviewer.cfg.model,
            system=reviewer._system_fingerprint,
            question=prompts.build_question(req),
            requirement_id=req.id,
        )
        ReviewCache(tmp_path).put(key, {"review": {"bogus": "shape"}})
        outcome = reviewer.review(req)
        assert outcome.status is ReviewStatus.NO_CREDENTIALS

    def test_corrupt_cache_file_does_not_break_the_audit(self, tmp_path):
        cache = ReviewCache(tmp_path)
        (tmp_path / "deadbeef.json").write_text("{not json")
        assert cache.get("deadbeef") is None

    def test_cache_key_is_sensitive_to_every_input(self):
        base = dict(model="m", system="s", question="q", requirement_id="R-1")
        keys = {
            cache_key(**base),
            cache_key(**{**base, "model": "m2"}),
            cache_key(**{**base, "system": "s2"}),
            cache_key(**{**base, "question": "q2"}),
            cache_key(**{**base, "requirement_id": "R-2"}),
        }
        assert len(keys) == 5

    def test_disabled_requirement_is_not_reviewed(self, tmp_path, requirements):
        from dataclasses import replace  # noqa: F401

        req = (
            next(r for r in requirements if not r.ai_review.enabled)
            if any(not r.ai_review.enabled for r in requirements)
            else None
        )
        if req is None:
            pytest.skip("every shipped requirement enables semantic review")
        reviewer = AIReviewer("text", "x.txt", offline=True, cache_dir=tmp_path)
        assert reviewer.review(req).status is ReviewStatus.DISABLED


class TestReviewerDegradation:
    def test_offline_reviewer_reports_unavailable(self, tmp_path):
        reviewer = AIReviewer(
            "some text", "x.txt", offline=True, use_cache=False, cache_dir=tmp_path
        )
        assert not reviewer.available
        assert reviewer.stats()["available"] is False

    def test_review_all_returns_one_outcome_per_requirement(self, tmp_path, requirements):
        reviewer = AIReviewer("t", "x.txt", offline=True, use_cache=False, cache_dir=tmp_path)
        outcomes = reviewer.review_all(requirements)
        assert len(outcomes) == len(requirements)
        assert [o.requirement_id for o in outcomes] == [r.id for r in requirements]

    def test_oversized_document_is_truncated_with_a_notice(self, tmp_path):
        huge = "PURCHASE AGREEMENT. " * 300_000
        reviewer = AIReviewer(huge, "big.txt", offline=True, use_cache=False, cache_dir=tmp_path)
        assert reviewer.notes
        assert "truncated" in reviewer.notes[0]


class TestCLI:
    def test_exit_codes(self, samples_dir, tmp_path):
        assert (
            main(
                [
                    "audit",
                    str(samples_dir / "defective_agreement.txt"),
                    "--offline",
                    "--quiet",
                    "--out",
                    str(tmp_path),
                ]
            )
            == EXIT_BLOCK
        )
        assert (
            main(
                [
                    "audit",
                    str(samples_dir / "compliant_agreement.txt"),
                    "--offline",
                    "--quiet",
                    "--out",
                    str(tmp_path),
                ]
            )
            == EXIT_PASS
        )

    def test_missing_file_exits_error(self, tmp_path):
        assert main(["audit", str(tmp_path / "nope.txt"), "--quiet"]) == EXIT_ERROR

    def test_unknown_pack_exits_error(self, samples_dir):
        assert (
            main(
                [
                    "audit",
                    str(samples_dir / "compliant_agreement.txt"),
                    "--packs",
                    "nope",
                    "--quiet",
                ]
            )
            == EXIT_ERROR
        )

    def test_subcommands_reachable(self):
        parser = build_parser()
        for cmd in ("audit", "packs", "explain", "policy", "samples", "doctor"):
            args = parser.parse_args([cmd] + (["x"] if cmd in ("audit", "explain") else []))
            assert args.command == cmd

    def test_informational_commands_succeed(self, capsys):
        assert main(["packs"]) == EXIT_PASS
        assert main(["policy"]) == EXIT_PASS
        assert main(["doctor"]) == EXIT_PASS
        out = capsys.readouterr().out
        assert "never clear" in out

    def test_explain_shows_checks(self, capsys):
        assert main(["explain", "FED-LEAD-001"]) == EXIT_PASS
        out = capsys.readouterr().out
        assert "lead-ack-signatures" in out
        assert "fail-open" in out

    def test_explain_unknown_id_lists_known(self, capsys):
        assert main(["explain", "NOPE-1"]) == EXIT_ERROR
        assert "Known ids" in capsys.readouterr().out

    def test_json_only_output_is_parseable(self, samples_dir, tmp_path, capsys):
        main(
            [
                "audit",
                str(samples_dir / "compliant_agreement.txt"),
                "--offline",
                "--quiet",
                "--json-only",
                "--out",
                str(tmp_path),
            ]
        )
        assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"
