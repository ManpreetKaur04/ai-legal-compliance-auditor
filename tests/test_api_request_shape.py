"""Verify the Claude request is built correctly, without calling the API.

``_call`` is the one code path that cannot be exercised offline, and it is
full of things that fail silently if wrong: a stale model id, a beta flag that
does not match the ``fallbacks`` form, a cache breakpoint in the wrong place, an
``output_config`` that clobbers the injected schema. A fake client asserts the
payload so those are caught here rather than on someone's first real audit.
"""

from __future__ import annotations

import types

import pytest

from lca.ai.reviewer import AIReviewer, ClauseReview, ReviewStatus


class _FakeResponse:
    def __init__(self, parsed=None, stop_reason="end_turn", stop_details=None):
        self.parsed_output = parsed
        self.stop_reason = stop_reason
        self.stop_details = stop_details
        self.usage = types.SimpleNamespace(
            input_tokens=120,
            output_tokens=310,
            cache_creation_input_tokens=4200,
            cache_read_input_tokens=0,
        )
        self._request_id = "req_test_0001"


class _FakeClient:
    """Captures the kwargs the reviewer sends."""

    def __init__(self, response):
        self.calls: list[dict] = []
        outer = self

        class _Parse:
            def parse(self, **kwargs):
                outer.calls.append(kwargs)
                if isinstance(response, Exception):
                    raise response
                return response

        self.beta = types.SimpleNamespace(messages=_Parse())


def _reviewer(tmp_path, response, text="THE AGREEMENT TEXT. Buyer and Seller agree."):
    r = AIReviewer(text, "x.txt", offline=True, use_cache=False, cache_dir=tmp_path)
    # Force the availability gate open, then swap in the fake transport.
    r.availability = type(r.availability)(True, "test")
    r._client = _FakeClient(response)
    return r


GOOD = ClauseReview(
    satisfied=True,
    confidence=0.91,
    reasoning="the clause is present",
    quotes=["Buyer and Seller agree"],
    missing_elements=[],
    concerns=[],
)


class TestRequestShape:
    @pytest.fixture
    def call(self, tmp_path, by_id):
        r = _reviewer(tmp_path, _FakeResponse(parsed=GOOD))
        outcome = r.review(by_id["FED-LEAD-001"])
        assert outcome.ok, outcome.detail
        return r._client.calls[0], outcome

    def test_uses_opus_5(self, call):
        kwargs, _ = call
        assert kwargs["model"] == "claude-opus-5"

    def test_requests_the_pydantic_schema(self, call):
        kwargs, _ = call
        assert kwargs["output_format"] is ClauseReview

    def test_effort_is_passed_without_clobbering_the_schema(self, call):
        """The SDK merges as {**output_config, 'format': ...}; effort must survive."""
        kwargs, _ = call
        assert kwargs["output_config"] == {"effort": "high"}
        assert "format" not in kwargs["output_config"]

    def test_adaptive_thinking(self, call):
        kwargs, _ = call
        assert kwargs["thinking"] == {"type": "adaptive"}
        assert "budget_tokens" not in kwargs["thinking"]

    def test_fallback_beta_matches_the_scalar_form(self, call):
        """`fallbacks="default"` pairs with -2026-07-01; the array form does not."""
        kwargs, _ = call
        assert kwargs["fallbacks"] == "default"
        assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]

    def test_contract_sits_in_a_cached_system_prefix(self, call):
        kwargs, _ = call
        system = kwargs["system"]
        assert isinstance(system, list) and len(system) == 2
        # Stable content first, breakpoint on the last stable block.
        assert "cache_control" not in system[0]
        assert system[1]["cache_control"] == {"type": "ephemeral"}
        assert "THE AGREEMENT TEXT" in system[1]["text"]

    def test_only_the_question_is_volatile(self, call):
        kwargs, _ = call
        assert len(kwargs["messages"]) == 1
        assert kwargs["messages"][0]["role"] == "user"
        assert "FED-LEAD-001" in kwargs["messages"][0]["content"]

    def test_review_is_blind_to_the_deterministic_verdict(self, call):
        """Detector independence: nothing about layer 1 may reach the prompt."""
        kwargs, _ = call
        blob = str(kwargs["system"]) + str(kwargs["messages"])
        for leak in ("deterministic", "regex", "check failed", "checks passed", "verdict"):
            assert leak not in blob.lower(), f"prompt leaks layer-1 state: {leak!r}"

    def test_usage_is_recorded(self, call):
        _, outcome = call
        assert outcome.usage["cache_creation_input_tokens"] == 4200
        assert outcome.request_id == "req_test_0001"


class TestResponseHandling:
    def test_refusal_is_detected_before_content_is_read(self, tmp_path, by_id):
        """A refusal returns HTTP 200, so stop_reason must be checked first."""
        details = types.SimpleNamespace(category="cyber", explanation="nope")
        r = _reviewer(tmp_path, _FakeResponse(stop_reason="refusal", stop_details=details))
        outcome = r.review(by_id["FED-LEAD-001"])
        assert outcome.status is ReviewStatus.REFUSED
        assert "cyber" in outcome.detail

    def test_missing_structured_output_is_reported(self, tmp_path, by_id):
        r = _reviewer(tmp_path, _FakeResponse(parsed=None))
        assert r.review(by_id["FED-LEAD-001"]).status is ReviewStatus.INVALID_OUTPUT

    def test_confidence_is_clamped(self, tmp_path, by_id):
        wild = GOOD.model_copy(update={"confidence": 4.2})
        r = _reviewer(tmp_path, _FakeResponse(parsed=wild))
        assert r.review(by_id["FED-LEAD-001"]).review.confidence == 1.0

    @pytest.mark.parametrize("exc", [RuntimeError("boom"), TimeoutError("slow")])
    def test_exceptions_never_escape(self, tmp_path, by_id, exc):
        r = _reviewer(tmp_path, exc)
        outcome = r.review(by_id["FED-LEAD-001"])
        assert outcome.status is ReviewStatus.API_ERROR
        assert not outcome.ok

    def test_successful_review_is_cached_for_replay(self, tmp_path, by_id):
        r = AIReviewer(
            "THE AGREEMENT TEXT.", "x.txt", offline=True, use_cache=True, cache_dir=tmp_path
        )
        r.availability = type(r.availability)(True, "test")
        r._client = _FakeClient(_FakeResponse(parsed=GOOD))
        first = r.review(by_id["FED-LEAD-001"])
        assert first.ok and not first.cached

        # A second reviewer with no transport at all must still get the answer.
        r2 = AIReviewer(
            "THE AGREEMENT TEXT.", "x.txt", offline=True, use_cache=True, cache_dir=tmp_path
        )
        second = r2.review(by_id["FED-LEAD-001"])
        assert second.ok and second.cached
        assert second.review.confidence == GOOD.confidence
