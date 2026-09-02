"""Orchestration: load, normalise, parse, check, review, merge, report.

The completeness guarantee is enforced here, in code rather than in prose:
``len(findings) == len(requirements)``, asserted every run. A requirement cannot
be dropped by a retrieval miss, a context limit, an API failure or an exception -
if the audit returns at all, every requirement in every loaded pack has a
verdict and a reason.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from lca.ai.reviewer import AIReviewer, ReviewOutcome, ReviewStatus
from lca.audit.merge import Finding, merge
from lca.audit.report import AuditReport
from lca.audit.verify import QuoteVerifier
from lca.config import CFG, Config
from lca.detect.deterministic import DeterministicEngine
from lca.ingest.facts import extract_facts
from lca.ingest.loaders import load_document
from lca.ingest.normalize import normalize_document
from lca.ingest.parse import parse_contract
from lca.rules.loader import load_packs, merge_packs
from lca.rules.schema import Severity, Verdict


class CompletenessError(AssertionError):
    """A requirement went unevaluated. This must never happen."""


def audit(
    contract_path: str | Path,
    pack_ids: list[str] | None = None,
    *,
    cfg: Config | None = None,
    offline: bool = False,
    use_cache: bool = True,
    use_ai: bool = True,
    progress=None,
) -> AuditReport:
    """Audit one contract against the selected rule packs."""
    cfg = cfg or CFG

    # ---- rules ---------------------------------------------------------
    packs = load_packs(pack_ids)
    requirements, provenance = merge_packs(packs)

    # ---- document ------------------------------------------------------
    loaded = load_document(contract_path)
    normalised = normalize_document(loaded)
    parsed = parse_contract(normalised, cfg.parser)
    facts = extract_facts(normalised.text)

    document = {
        "name": loaded.path.name,
        "path": str(loaded.path),
        "pages": len(loaded.pages),
        "characters": len(normalised.text),
        "sections_detected": len(parsed.sections),
        "nodes": len(parsed.nodes),
        "node_chunk_sizes": list(cfg.parser.chunk_sizes),
    }

    # ---- layer 1: deterministic (always runs) --------------------------
    engine = DeterministicEngine(parsed, facts)
    det_results = engine.evaluate_all(requirements)

    # ---- layer 2: semantic (may not run) -------------------------------
    reviewer = AIReviewer(
        normalised.text,
        loaded.path.name,
        cfg.model,
        offline=offline or not use_ai,
        use_cache=use_cache,
    )
    verifier = QuoteVerifier(parsed)

    outcomes: list[ReviewOutcome] = []
    for i, requirement in enumerate(requirements, start=1):
        if progress:
            progress(i, len(requirements), requirement.id)
        outcomes.append(reviewer.review(requirement))

    # ---- merge ---------------------------------------------------------
    findings: list[Finding] = [
        merge(req, det, outcome, verifier, cfg.policy)
        for req, det, outcome in zip(requirements, det_results, outcomes, strict=True)
    ]

    if len(findings) != len(requirements):  # pragma: no cover - defensive
        raise CompletenessError(f"{len(findings)} findings for {len(requirements)} requirements")
    covered = {f.requirement.id for f in findings}
    expected = {r.id for r in requirements}
    if covered != expected:  # pragma: no cover - defensive
        raise CompletenessError(f"requirements without a verdict: {expected - covered}")

    # ---- degradation notices -------------------------------------------
    degraded: list[str] = []
    if not reviewer.available:
        reason = reviewer.availability.detail or "no Claude credential available"
        degraded.append(
            f"Semantic review did not run: {reason} Every verdict below rests on "
            "deterministic pattern checks alone."
        )
    else:
        failed = [o for o in outcomes if o.status not in (ReviewStatus.OK, ReviewStatus.DISABLED)]
        if failed:
            kinds = sorted({o.status.value for o in failed})
            degraded.append(
                f"Semantic review failed for {len(failed)} of {len(outcomes)} requirements "
                f"({', '.join(kinds)}). Those verdicts rest on deterministic checks alone."
            )
    degraded.extend(reviewer.notes)

    unknown = [f for f in findings if f.verdict is Verdict.UNKNOWN]
    if unknown:
        degraded.append(
            f"{len(unknown)} requirement(s) could not be evaluated by either layer and "
            "must be reviewed manually: " + ", ".join(f.requirement.id for f in unknown)
        )
    if facts.unknown:
        degraded.append(
            f"These document facts could not be read: {', '.join(facts.unknown)}. "
            "Requirements gated on them were treated as applicable rather than skipped."
        )

    ai_stats = reviewer.stats()
    ai_stats["outcomes"] = {
        status.value: sum(1 for o in outcomes if o.status is status) for status in ReviewStatus
    }
    ai_stats["total_usage"] = _sum_usage(outcomes)

    return AuditReport(
        document=document,
        packs=provenance,
        findings=findings,
        facts=facts.as_dict(),
        ai=ai_stats,
        normalisation=normalised.transformations,
        degraded=degraded,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        disclaimer=cfg.disclaimer,
    )


def _sum_usage(outcomes: list[ReviewOutcome]) -> dict[str, int]:
    total: dict[str, int] = {}
    for outcome in outcomes:
        for key, value in outcome.usage.items():
            total[key] = total.get(key, 0) + value
    return total


def estimate_cost(report: AuditReport) -> dict[str, float]:
    """Approximate spend for the semantic layer, at Claude Opus 5 list prices."""
    usage = report.ai.get("total_usage", {})
    if not usage:
        return {}
    # $/1M tokens: input 5.00, output 25.00; cache write ~1.25x input,
    # cache read ~0.1x input.
    dollars = (
        usage.get("input_tokens", 0) * 5.00
        + usage.get("cache_creation_input_tokens", 0) * 6.25
        + usage.get("cache_read_input_tokens", 0) * 0.50
        + usage.get("output_tokens", 0) * 25.00
    ) / 1_000_000
    return {**{k: float(v) for k, v in usage.items()}, "estimated_usd": round(dollars, 4)}


def critical_failures(report: AuditReport) -> list[Finding]:
    return [
        f for f in report.findings if f.severity is Severity.CRITICAL and f.verdict is Verdict.FAIL
    ]


__all__ = ["CompletenessError", "audit", "critical_failures", "estimate_cost"]
