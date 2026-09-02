"""Shared fixtures.

The AI layer is exercised through recorded reviews rather than live calls: the
merge policy is the safety-critical code, and it must be tested against every
combination of detector opinions - including ones a live model would rarely
produce, like a confident "satisfied" backed entirely by fabricated quotes.
"""

from __future__ import annotations

import pytest

from lca.ai.reviewer import ClauseReview, ReviewOutcome, ReviewStatus
from lca.ingest.facts import extract_facts
from lca.ingest.loaders import load_document
from lca.ingest.normalize import normalize_document
from lca.ingest.parse import parse_contract
from lca.rules.loader import load_packs, merge_packs
from lca.sampledata import compliant_agreement, defective_agreement, write_samples


@pytest.fixture(scope="session")
def samples_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("samples")
    write_samples(directory)
    return directory


@pytest.fixture(scope="session")
def requirements():
    reqs, _ = merge_packs(load_packs())
    return reqs


@pytest.fixture(scope="session")
def by_id(requirements):
    return {r.id: r for r in requirements}


def _parse(text: str, tmp_path, name: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    doc = normalize_document(load_document(path))
    return parse_contract(doc), extract_facts(doc.text)


@pytest.fixture(scope="session")
def compliant(tmp_path_factory):
    return _parse(compliant_agreement(), tmp_path_factory.mktemp("c"), "compliant.txt")


@pytest.fixture(scope="session")
def defective(tmp_path_factory):
    return _parse(defective_agreement(), tmp_path_factory.mktemp("d"), "defective.txt")


def review(
    requirement_id: str = "X-1",
    *,
    satisfied: bool = True,
    confidence: float = 0.9,
    quotes: list[str] | None = None,
    concerns: list[str] | None = None,
    missing: list[str] | None = None,
    status: ReviewStatus = ReviewStatus.OK,
) -> ReviewOutcome:
    """Build a recorded model outcome for merge-policy tests."""
    if status is not ReviewStatus.OK:
        return ReviewOutcome(requirement_id, status, detail="synthetic failure")
    return ReviewOutcome(
        requirement_id,
        ReviewStatus.OK,
        review=ClauseReview(
            satisfied=satisfied,
            confidence=confidence,
            reasoning="synthetic review for testing",
            quotes=quotes or [],
            missing_elements=missing or [],
            concerns=concerns or [],
        ),
        detail="reviewed",
    )


@pytest.fixture
def make_review():
    return review
