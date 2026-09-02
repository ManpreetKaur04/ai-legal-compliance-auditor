"""Configuration: paths, model settings, and the safety policy.

The policy block is the most important thing in this file. It encodes *how much
authority the language model is given*, and every value in it defaults to the
cautious side.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("LCA_ROOT", Path(__file__).resolve().parents[2]))

PACK_DIR = Path(__file__).resolve().parent / "rules" / "packs"
SAMPLE_DIR = PROJECT_ROOT / "samples"
REPORT_DIR = PROJECT_ROOT / "reports"
CACHE_DIR = Path(os.environ.get("LCA_CACHE_DIR", PROJECT_ROOT / ".cache"))


def ensure_dirs() -> None:
    for d in (SAMPLE_DIR, REPORT_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class ModelConfig:
    """Claude API settings.

    Opus 5 with adaptive thinking: this is long, dense legal text where a missed
    cross-reference is the whole failure mode, so it is the wrong place to trade
    capability for unit cost.
    """

    model: str = os.environ.get("LCA_MODEL", "claude-opus-5")
    max_tokens: int = 8000
    effort: str = os.environ.get("LCA_EFFORT", "high")
    # Adaptive thinking is on by default on Opus 5; stated explicitly so the
    # intent survives a model swap.
    thinking: bool = True
    timeout_seconds: float = 300.0
    max_retries: int = 3
    #: Requirements reviewed per API call. One at a time keeps each judgement
    #: independent and each cited quote attributable to a single requirement.
    batch_size: int = 1


@dataclass(frozen=True)
class ParserConfig:
    """LlamaIndex hierarchical parsing.

    Three levels: a coarse level that keeps a whole clause together, a mid level
    for paragraph context, and a fine level for precise evidence location. The
    coarse tier is what gets sent to the model - a disclosure requirement is
    almost always satisfied by a clause, not by a sentence, and splitting mid
    clause is how you get a false "missing" verdict.
    """

    chunk_sizes: tuple[int, ...] = (2048, 512, 128)
    # No overlap. The hierarchy already supplies context at the coarser tiers,
    # and overlapping chunks duplicate text - which makes "which node did this
    # quote come from" ambiguous by construction. Unambiguous provenance is
    # worth more here than a little context bleed.
    chunk_overlap: int = 0
    #: Nodes handed to the model per requirement, ranked by lexical relevance.
    context_nodes: int = 6


@dataclass(frozen=True)
class PolicyConfig:
    """How much authority the model gets. Every default is the cautious one.

    The single rule this whole project is built around: **the model may escalate
    a concern but may never clear a deterministic failure on a critical
    requirement.** A regex that cannot find a legally mandated phrase is a fact;
    a model's opinion that the requirement is "substantially met" is not the
    kind of evidence that should close out a finding whose failure mode is a
    multi-million-dollar suit.
    """

    #: Severities where a deterministic FAIL is final, whatever the model says.
    deterministic_authoritative: tuple[str, ...] = ("critical",)
    #: Severities where the model may clear a deterministic FAIL outright.
    ai_may_clear: tuple[str, ...] = ("advisory",)
    #: Require an affirmative model confirmation before a critical requirement
    #: may pass. Off by default: with no API key every critical row would read
    #: NEEDS_REVIEW, and a report that is all warnings trains people to ignore
    #: warnings. The report header carries the caveat instead - see
    #: AuditReport.degraded.
    require_ai_confirmation_for_critical: bool = False
    #: A quote the model attributes to the document must appear in it verbatim.
    #: Unverifiable evidence is discarded and the finding drops to REVIEW.
    verify_ai_evidence: bool = True
    #: Model confidence below this cannot, on its own, clear anything.
    min_ai_confidence_to_clear: float = 0.75


@dataclass(frozen=True)
class Config:
    model: ModelConfig = field(default_factory=ModelConfig)
    parser: ParserConfig = field(default_factory=ParserConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    #: Written into every report. This tool is a checklist, not counsel.
    disclaimer: str = (
        "This report is an automated completeness check against a configured rule "
        "pack. It is not legal advice, it is not a substitute for review by a "
        "licensed attorney in the relevant jurisdiction, and a PASS verdict is not "
        "a representation that the agreement is legally compliant."
    )


CFG = Config()

__all__ = [
    "CACHE_DIR",
    "CFG",
    "PACK_DIR",
    "PROJECT_ROOT",
    "REPORT_DIR",
    "SAMPLE_DIR",
    "Config",
    "ModelConfig",
    "ParserConfig",
    "PolicyConfig",
    "ensure_dirs",
]
