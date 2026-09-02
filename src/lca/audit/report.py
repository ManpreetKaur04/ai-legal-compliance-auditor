"""The audit report: the artefact someone actually has to act on.

Design constraints that come from the use case rather than from taste:

* **Every applicable requirement appears.** Not just the failures. A report that
  lists only problems cannot be used to demonstrate that a requirement was
  checked, which is half of what a compliance record is for.
* **Degradation is stated at the top, not buried.** If the semantic layer did
  not run, the header says so and names how many critical requirements passed on
  deterministic evidence alone.
* **Every verdict carries its reason.** ``rationale`` explains which detector
  said what and which policy rule resolved it.
* **Provenance is citable.** Rule-pack id, version and SHA-256 for every pack,
  so a report can be reproduced or challenged months later.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from lca.audit.merge import Finding, overall_verdict
from lca.config import CFG
from lca.rules.schema import Severity, Verdict

_VERDICT_MARK = {
    Verdict.PASS: "PASS",
    Verdict.FAIL: "FAIL",
    Verdict.REVIEW: "REVIEW",
    Verdict.UNKNOWN: "UNKNOWN",
    Verdict.NOT_APPLICABLE: "N/A",
}
_SEVERITY_ORDER = {Severity.CRITICAL: 0, Severity.MAJOR: 1, Severity.ADVISORY: 2}
_VERDICT_ORDER = {
    Verdict.FAIL: 0,
    Verdict.REVIEW: 1,
    Verdict.UNKNOWN: 2,
    Verdict.PASS: 3,
    Verdict.NOT_APPLICABLE: 4,
}


@dataclass
class AuditReport:
    document: dict
    packs: list[dict]
    findings: list[Finding]
    facts: dict
    ai: dict
    normalisation: list[str] = field(default_factory=list)
    #: Reasons this run was less than a full audit. Empty means fully evaluated.
    degraded: list[str] = field(default_factory=list)
    generated_at: str | None = None
    disclaimer: str = CFG.disclaimer

    # ------------------------------------------------------------- rollups
    @property
    def verdict(self) -> str:
        return overall_verdict(self.findings)[0]

    @property
    def verdict_reason(self) -> str:
        return overall_verdict(self.findings)[1]

    def of(self, verdict: Verdict) -> list[Finding]:
        return [f for f in self.findings if f.verdict is verdict]

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.blocking]

    @property
    def evaluated(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict is not Verdict.NOT_APPLICABLE]

    @property
    def deterministic_only_critical(self) -> list[Finding]:
        return [
            f
            for f in self.findings
            if f.deterministic_only
            and f.severity is Severity.CRITICAL
            and f.verdict is Verdict.PASS
        ]

    @property
    def escalated(self) -> list[Finding]:
        return [f for f in self.findings if f.escalated_by_ai]

    def counts(self) -> dict:
        out: dict[str, dict[str, int]] = {}
        for severity in Severity:
            rows = [f for f in self.findings if f.severity is severity]
            out[severity.value] = {v.value: sum(1 for f in rows if f.verdict is v) for v in Verdict}
            out[severity.value]["total"] = len(rows)
        return out

    def sorted_findings(self) -> list[Finding]:
        return sorted(
            self.findings,
            key=lambda f: (
                _VERDICT_ORDER[f.verdict],
                _SEVERITY_ORDER[f.severity],
                f.requirement.id,
            ),
        )

    # -------------------------------------------------------------- output
    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "verdict_reason": self.verdict_reason,
            "generated_at": self.generated_at,
            "degraded": list(self.degraded),
            "document": self.document,
            "rule_packs": self.packs,
            "document_facts": self.facts,
            "ai": self.ai,
            "normalisation": list(self.normalisation),
            "counts": self.counts(),
            "completeness": {
                "requirements_in_scope": len(self.findings),
                "evaluated": len(self.evaluated),
                "not_applicable": len(self.of(Verdict.NOT_APPLICABLE)),
                "critical_passed_without_semantic_review": len(self.deterministic_only_critical),
                "escalated_by_model": len(self.escalated),
            },
            "findings": [f.as_dict() for f in self.sorted_findings()],
            "disclaimer": self.disclaimer,
        }

    def save_json(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str))
        return path

    def save_markdown(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_markdown())
        return path

    # ------------------------------------------------------------ markdown
    def to_markdown(self) -> str:
        d = self.document
        lines: list[str] = [
            "# Contract compliance audit",
            "",
            f"**Verdict: {self.verdict}** - {self.verdict_reason}",
            "",
            "| | |",
            "|---|---|",
            f"| Document | `{d.get('name')}` |",
            f"| Pages | {d.get('pages')} |",
            f"| Characters | {d.get('characters'):,} |" if d.get("characters") else "| | |",
            f"| Generated | {self.generated_at or 'n/a'} |",
            f"| Requirements in scope | {len(self.findings)} "
            f"({len(self.evaluated)} evaluated, "
            f"{len(self.of(Verdict.NOT_APPLICABLE))} not applicable) |",
            "",
        ]

        if self.degraded:
            lines += ["> ### This audit was degraded", ">"]
            lines += [f"> - {reason}" for reason in self.degraded]
            lines += [""]

        if self.deterministic_only_critical:
            ids = ", ".join(f"`{f.requirement.id}`" for f in self.deterministic_only_critical)
            lines += [
                f"> **{len(self.deterministic_only_critical)} critical requirement(s) "
                f"passed on deterministic evidence alone**, without semantic "
                f"confirmation: {ids}. The pattern checks found the required language; "
                "no model reviewed whether that language is adequate.",
                "",
            ]

        # ---- summary table -------------------------------------------
        counts = self.counts()
        lines += [
            "## Summary",
            "",
            "| Severity | Fail | Review | Unknown | Pass | N/A | Total |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for severity in Severity:
            c = counts[severity.value]
            lines.append(
                f"| {severity.value.title()} | {c['fail']} | {c['review']} | "
                f"{c['unknown']} | {c['pass']} | {c['not_applicable']} | {c['total']} |"
            )
        lines += [""]

        if self.escalated:
            lines += [
                f"The model escalated {len(self.escalated)} finding(s) that the "
                "deterministic checks passed: "
                + ", ".join(f"`{f.requirement.id}`" for f in self.escalated)
                + ".",
                "",
            ]

        # ---- findings -------------------------------------------------
        groups = [
            ("Blocking - critical failures", [f for f in self.sorted_findings() if f.blocking]),
            (
                "Failed",
                [f for f in self.sorted_findings() if f.verdict is Verdict.FAIL and not f.blocking],
            ),
            (
                "Needs human review",
                [
                    f
                    for f in self.sorted_findings()
                    if f.verdict in (Verdict.REVIEW, Verdict.UNKNOWN)
                ],
            ),
            ("Passed", self.of(Verdict.PASS)),
            ("Not applicable", self.of(Verdict.NOT_APPLICABLE)),
        ]
        for title, group in groups:
            if not group:
                continue
            lines += [f"## {title} ({len(group)})", ""]
            for f in group:
                lines += self._finding_markdown(f)

        # ---- appendix -------------------------------------------------
        lines += [
            "## Rule packs applied",
            "",
            "| Pack | Version | Jurisdiction | Requirements | SHA-256 |",
            "|---|---|---|---:|---|",
        ]
        for p in self.packs:
            lines.append(
                f"| {p['name']} (`{p['id']}`) | {p['version']} | {p['jurisdiction']} | "
                f"{p['requirements']} | `{str(p['checksum_sha256'])[:16]}...` |"
            )
        lines += [""]

        if self.facts:
            lines += ["## Document facts used for applicability", ""]
            for key in ("year_built", "property_type", "purchase_price", "state"):
                lines.append(
                    f"- **{key}**: {self.facts.get(key) if self.facts.get(key) is not None else '_could not be read_'}"
                )
            if self.facts.get("unknown"):
                lines.append(
                    f"- Unreadable facts: {', '.join(self.facts['unknown'])}. "
                    "Requirements gated on an unreadable fact are treated as "
                    "**applicable**, never skipped."
                )
            lines += [""]

        lines += [
            "## How to read this report",
            "",
            "- A **deterministic** check is a mechanical test of the document text: "
            "a phrase, a pattern, a signature line, a number near an anchor. It "
            "cannot judge adequacy, and it cannot miss a requirement.",
            "- The **model** judges whether present language actually does the job. "
            "It may escalate a finding; it may never clear a deterministic failure "
            "on a critical requirement.",
            "- Quotes attributed to the model are verified verbatim against the "
            "document. Unverifiable quotes are discarded and cannot support a pass.",
            "",
            "---",
            "",
            f"_{self.disclaimer}_",
            "",
        ]
        return "\n".join(lines)

    def _finding_markdown(self, f: Finding) -> list[str]:
        r = f.requirement
        out = [
            f"### `{r.id}` {r.title}",
            "",
            f"**{_VERDICT_MARK[f.verdict]}** · {r.severity.value} · "
            + (f"{r.citation}" if r.citation else "no citation in pack"),
            "",
            f"{f.rationale}",
            "",
        ]
        if f.missing_elements:
            out += ["**Missing or defective:**", ""]
            out += [f"- {m}" for m in f.missing_elements[:10]]
            out += [""]
        if f.concerns:
            out += ["**Concerns raised by the model:**", ""]
            out += [f"- {c}" for c in f.concerns[:10]]
            out += [""]
        if f.evidence:
            out += ["**Evidence:**", ""]
            for e in f.evidence[:6]:
                where = []
                if e.page:
                    where.append(f"p.{e.page}")
                if e.line:
                    where.append(f"line {e.line}")
                if e.section:
                    where.append(e.section[:60])
                locator = " · ".join(where) or "location unknown"
                quote = e.quote.replace("\n", " ").strip()
                out.append(f'- _{locator}_ - {e.label}: "{quote[:240]}"')
            out += [""]
        if f.verdict in (Verdict.FAIL, Verdict.REVIEW, Verdict.UNKNOWN) and r.remediation:
            out += [f"**Remediation:** {r.remediation.strip()}", ""]
        return out


__all__ = ["AuditReport"]
