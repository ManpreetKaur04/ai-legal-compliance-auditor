"""Load, validate and checksum rule packs.

Validation is strict and happens at load time. A pack with a broken regex, a
duplicate requirement id, or a critical requirement that has no deterministic
check fails immediately rather than silently under-checking a contract - a
silently degraded checklist is the exact failure this project exists to prevent.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from lca.config import PACK_DIR
from lca.rules.schema import RulePack, Severity


class RulePackError(RuntimeError):
    """A pack is missing, unreadable or invalid."""


@dataclass(frozen=True)
class LoadedPack:
    """A validated pack plus the provenance a report needs to cite it."""

    pack: RulePack
    path: Path
    checksum: str

    @property
    def label(self) -> str:
        return f"{self.pack.id}@{self.pack.version}"

    def provenance(self) -> dict[str, str | int]:
        return {
            "id": self.pack.id,
            "name": self.pack.name,
            "version": self.pack.version,
            "jurisdiction": self.pack.jurisdiction,
            "authority": self.pack.authority,
            "checksum_sha256": self.checksum,
            "source": self.path.name,
            "requirements": len(self.pack.requirements),
            "critical_requirements": len(self.pack.by_severity(Severity.CRITICAL)),
        }


def checksum_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def load_pack(path: str | Path) -> LoadedPack:
    """Load one YAML pack, validating it strictly."""
    path = Path(path)
    if not path.exists():
        raise RulePackError(f"rule pack not found: {path}")
    raw = path.read_bytes()
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise RulePackError(f"{path.name} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise RulePackError(f"{path.name} must contain a mapping at the top level")

    try:
        pack = RulePack.model_validate(data)
    except ValidationError as exc:
        raise RulePackError(f"{path.name} failed validation:\n{exc}") from exc

    return LoadedPack(pack=pack, path=path, checksum=checksum_bytes(raw))


def available_packs(pack_dir: str | Path | None = None) -> list[Path]:
    directory = Path(pack_dir or PACK_DIR)
    return sorted(p for p in directory.glob("*.yaml"))


def load_packs(
    ids: list[str] | None = None, pack_dir: str | Path | None = None
) -> list[LoadedPack]:
    """Load packs by id (filename stem), or every pack in the directory.

    Loading several packs is the normal case: federal requirements plus the
    state ones, which is how the law actually stacks.
    """
    paths = available_packs(pack_dir)
    if not paths:
        raise RulePackError(f"no rule packs found in {pack_dir or PACK_DIR}")
    if ids:
        by_stem = {p.stem: p for p in paths}
        missing = [i for i in ids if i not in by_stem]
        if missing:
            raise RulePackError(
                f"unknown rule pack(s): {', '.join(missing)}. "
                f"Available: {', '.join(sorted(by_stem))}"
            )
        paths = [by_stem[i] for i in ids]
    return [load_pack(p) for p in paths]


def merge_packs(packs: list[LoadedPack]) -> tuple[list, list[dict]]:
    """Flatten several packs into one requirement list plus their provenance.

    Requirement ids must be globally unique across packs. Two packs claiming the
    same id would make a finding ambiguous about which authority it came from.
    """
    requirements: list = []
    seen: dict[str, str] = {}
    for loaded in packs:
        for req in loaded.pack.requirements:
            if req.id in seen:
                raise RulePackError(
                    f"requirement id {req.id!r} appears in both {seen[req.id]!r} and "
                    f"{loaded.pack.id!r}; ids must be unique across loaded packs"
                )
            seen[req.id] = loaded.pack.id
            requirements.append(req)
    return requirements, [p.provenance() for p in packs]


__all__ = [
    "LoadedPack",
    "RulePackError",
    "available_packs",
    "checksum_bytes",
    "load_pack",
    "load_packs",
    "merge_packs",
]
