"""On-disk cache of model reviews.

Three jobs, in order of importance:

1. **Reproducibility.** A compliance report is a document someone may have to
   defend months later. Caching the exact model output behind a content hash
   means re-running the audit on the same contract and the same rule pack
   reproduces the same report rather than a differently-worded one.
2. **Testability.** The full semantic path can be exercised offline from
   recorded fixtures, so the merge policy is tested against real model output
   shapes without a network call or a bill.
3. **Cost.** Re-auditing after fixing one clause re-reviews one requirement.

The key covers everything that could change the answer: model, prompt, schema
and requirement. Bump ``SCHEMA_VERSION`` whenever the response model changes, or
old entries would deserialise into the new shape and look valid.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = "1"


def cache_key(*, model: str, system: str, question: str, requirement_id: str) -> str:
    digest = hashlib.sha256()
    for part in (SCHEMA_VERSION, model, requirement_id, system, question):
        digest.update(part.encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


@dataclass
class ReviewCache:
    directory: Path
    enabled: bool = True
    hits: int = 0
    misses: int = 0
    writes: int = 0

    def __post_init__(self) -> None:
        self.directory = Path(self.directory)
        if self.enabled:
            self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, key: str) -> dict | None:
        if not self.enabled:
            return None
        path = self._path(key)
        if not path.exists():
            self.misses += 1
            return None
        try:
            payload = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            # A corrupt cache entry must never fail an audit.
            self.misses += 1
            return None
        self.hits += 1
        return payload

    def put(self, key: str, payload: dict) -> None:
        if not self.enabled:
            return
        try:
            self._path(key).write_text(json.dumps(payload, indent=2, default=str))
            self.writes += 1
        except OSError:  # pragma: no cover - disk problems are not audit failures
            pass

    def stats(self) -> dict[str, int | bool]:
        return {
            "enabled": self.enabled,
            "hits": self.hits,
            "misses": self.misses,
            "writes": self.writes,
        }


__all__ = ["SCHEMA_VERSION", "ReviewCache", "cache_key"]
