"""The semantic review layer.

Contract with the rest of the system: this module returns an *outcome* for every
requirement it is asked about, and never raises. Unavailable credentials, a
network failure, a refusal, a malformed response and a timeout all resolve to a
non-``OK`` status that the merge policy interprets as "no semantic opinion" -
which leaves the deterministic verdict standing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from lca.ai import prompts
from lca.ai.cache import ReviewCache, cache_key
from lca.ai.client import Availability, build_client, probe_credentials
from lca.config import CACHE_DIR, CFG, ModelConfig
from lca.rules.schema import Requirement

#: Rough characters-per-token for English legal prose. Used only to decide
#: whether whole-document context still fits, so a local estimate is enough and
#: avoids a network round trip before the audit has even started.
_CHARS_PER_TOKEN = 3.4
#: Leave generous headroom under the 1M window for the prompt and the response.
_MAX_CONTEXT_TOKENS = 300_000


class ClauseReview(BaseModel):
    """The model's structured answer for one requirement.

    Every field is required. An optional field would let a strict schema mark it
    absent, and "the model declined to say" is not a state this system knows how
    to merge.
    """

    model_config = ConfigDict(extra="forbid")

    satisfied: bool = Field(
        description="True only if the agreement's own text satisfies the requirement."
    )
    confidence: float = Field(description="0.0 to 1.0. Calibrated, not habitual.")
    reasoning: str = Field(description="Two to four sentences on what settled it.")
    quotes: list[str] = Field(
        description="Verbatim passages from the agreement supporting the answer. "
        "Empty if nothing relevant is present."
    )
    missing_elements: list[str] = Field(
        description="Specific required elements that are absent. Empty if none."
    )
    concerns: list[str] = Field(
        description="Loopholes, waivers, blanks or dilutions - even when satisfied is true."
    )


class ReviewStatus(StrEnum):
    OK = "ok"
    NO_CREDENTIALS = "no_credentials"
    DISABLED = "disabled"
    REFUSED = "refused"
    INVALID_OUTPUT = "invalid_output"
    API_ERROR = "api_error"


@dataclass
class ReviewOutcome:
    """One requirement's semantic result, successful or not."""

    requirement_id: str
    status: ReviewStatus
    review: ClauseReview | None = None
    detail: str = ""
    cached: bool = False
    usage: dict[str, int] = field(default_factory=dict)
    request_id: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is ReviewStatus.OK and self.review is not None

    def as_dict(self) -> dict:
        return {
            "requirement_id": self.requirement_id,
            "status": self.status.value,
            "detail": self.detail,
            "cached": self.cached,
            "usage": dict(self.usage),
            "request_id": self.request_id,
            "review": self.review.model_dump() if self.review else None,
        }


class AIReviewer:
    """Reviews requirements against a contract, degrading rather than failing."""

    def __init__(
        self,
        contract_text: str,
        source_name: str,
        cfg: ModelConfig | None = None,
        *,
        offline: bool = False,
        use_cache: bool = True,
        cache_dir=None,
    ) -> None:
        self.cfg = cfg or CFG.model
        self.source_name = source_name
        self.cache = ReviewCache(cache_dir or CACHE_DIR, enabled=use_cache)
        self.notes: list[str] = []

        text, note = self._fit_context(contract_text)
        self.system_blocks = prompts.build_system_blocks(text, source_name, note)
        self._system_fingerprint = json.dumps(self.system_blocks, sort_keys=True)

        if offline:
            self.availability = Availability(False, "offline", "offline mode requested")
        else:
            self.availability = probe_credentials()

        self._client = (
            build_client(self.cfg.timeout_seconds, self.cfg.max_retries)
            if self.availability.available
            else None
        )
        if self.availability.available and self._client is None:
            self.availability = Availability(
                False, "client_error", "the Anthropic SDK client could not be constructed"
            )

    # ------------------------------------------------------------- context
    def _fit_context(self, text: str) -> tuple[str, str]:
        """Keep the whole agreement unless it genuinely cannot fit.

        Truncation is never silent. If it happens the report says so, because a
        requirement judged against a truncated document is a requirement that
        was not really reviewed.
        """
        estimated = int(len(text) / _CHARS_PER_TOKEN)
        if estimated <= _MAX_CONTEXT_TOKENS:
            return text, ""
        keep = int(_MAX_CONTEXT_TOKENS * _CHARS_PER_TOKEN)
        head, tail = int(keep * 0.7), keep - int(keep * 0.7)
        note = (
            f"WARNING: this agreement is approximately {estimated:,} tokens and has "
            f"been truncated to fit the context window. The middle of the document is "
            f"NOT shown. Treat any 'absent' conclusion as provisional."
        )
        self.notes.append(
            f"Agreement truncated for semantic review (~{estimated:,} estimated tokens); "
            "affected findings are marked provisional."
        )
        return text[:head] + "\n\n[... MIDDLE OF DOCUMENT OMITTED ...]\n\n" + text[-tail:], note

    @property
    def available(self) -> bool:
        return self.availability.available and self._client is not None

    # -------------------------------------------------------------- review
    def review(self, requirement: Requirement) -> ReviewOutcome:
        if not requirement.ai_review.enabled:
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.DISABLED,
                detail="semantic review is switched off for this requirement",
            )

        question = prompts.build_question(requirement)
        key = cache_key(
            model=self.cfg.model,
            system=self._system_fingerprint,
            question=question,
            requirement_id=requirement.id,
        )

        cached = self.cache.get(key)
        if cached is not None:
            try:
                return ReviewOutcome(
                    requirement.id,
                    ReviewStatus.OK,
                    review=ClauseReview.model_validate(cached["review"]),
                    detail="served from the review cache",
                    cached=True,
                    usage=cached.get("usage", {}),
                    request_id=cached.get("request_id"),
                )
            except Exception:  # noqa: BLE001 - stale schema, fall through to a live call
                pass

        if not self.available:
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.NO_CREDENTIALS,
                detail=self.availability.detail or "no Claude credential available",
            )

        return self._call(requirement, question, key)

    def _call(self, requirement: Requirement, question: str, key: str) -> ReviewOutcome:
        import anthropic

        try:
            response = self._client.beta.messages.parse(
                model=self.cfg.model,
                max_tokens=self.cfg.max_tokens,
                system=self.system_blocks,
                messages=[{"role": "user", "content": question}],
                output_format=ClauseReview,
                # effort survives alongside the injected schema: the SDK merges
                # output_config as {**output_config, "format": ...}.
                output_config={"effort": self.cfg.effort},
                thinking={"type": "adaptive"} if self.cfg.thinking else {"type": "disabled"},
                # A policy decline on a legal-compliance question is unlikely but
                # would silently cost a requirement its second opinion, so the
                # server-side fallback is on by default.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIStatusError as exc:
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.API_ERROR,
                detail=f"HTTP {exc.status_code}: {getattr(exc, 'message', str(exc))[:300]}",
            )
        except anthropic.APIConnectionError as exc:
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.API_ERROR,
                detail=f"connection error: {str(exc)[:300]}",
            )
        except Exception as exc:  # noqa: BLE001 - nothing here may abort an audit
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.API_ERROR,
                detail=f"{type(exc).__name__}: {str(exc)[:300]}",
            )

        # Check stop_reason before trusting content - a refusal returns HTTP 200.
        if getattr(response, "stop_reason", None) == "refusal":
            details = getattr(response, "stop_details", None)
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.REFUSED,
                detail=(
                    "the model declined this request"
                    + (f" (category: {details.category})" if details else "")
                    + "; the deterministic verdict stands"
                ),
                request_id=getattr(response, "_request_id", None),
            )

        review = getattr(response, "parsed_output", None)
        if review is None:
            return ReviewOutcome(
                requirement.id,
                ReviewStatus.INVALID_OUTPUT,
                detail="the response contained no parseable structured output",
                request_id=getattr(response, "_request_id", None),
            )

        review = review.model_copy(
            update={"confidence": max(0.0, min(1.0, float(review.confidence)))}
        )
        usage = self._usage(response)
        outcome = ReviewOutcome(
            requirement.id,
            ReviewStatus.OK,
            review=review,
            detail="reviewed",
            usage=usage,
            request_id=getattr(response, "_request_id", None),
        )
        self.cache.put(
            key,
            {
                "requirement_id": requirement.id,
                "model": self.cfg.model,
                "review": review.model_dump(),
                "usage": usage,
                "request_id": outcome.request_id,
            },
        )
        return outcome

    @staticmethod
    def _usage(response) -> dict[str, int]:
        u = getattr(response, "usage", None)
        if u is None:
            return {}
        return {
            k: int(v)
            for k, v in (
                ("input_tokens", getattr(u, "input_tokens", 0)),
                ("output_tokens", getattr(u, "output_tokens", 0)),
                ("cache_creation_input_tokens", getattr(u, "cache_creation_input_tokens", 0) or 0),
                ("cache_read_input_tokens", getattr(u, "cache_read_input_tokens", 0) or 0),
            )
            if v
        }

    def review_all(self, requirements: list[Requirement]) -> list[ReviewOutcome]:
        """One outcome per requirement, in order, always."""
        outcomes = [self.review(r) for r in requirements]
        if len(outcomes) != len(requirements):  # pragma: no cover - defensive
            raise AssertionError("reviewer dropped a requirement")
        return outcomes

    def stats(self) -> dict:
        return {
            "available": self.available,
            "credential_source": self.availability.source,
            "model": self.cfg.model,
            "effort": self.cfg.effort,
            "cache": self.cache.stats(),
            "notes": list(self.notes),
        }


__all__ = ["AIReviewer", "ClauseReview", "ReviewOutcome", "ReviewStatus"]
