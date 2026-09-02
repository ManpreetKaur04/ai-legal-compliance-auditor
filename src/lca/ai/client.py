"""Client construction and, more importantly, honest unavailability.

Every failure mode here resolves the same way: the audit continues on
deterministic evidence and the report says the semantic layer did not run. There
is no path in this module that raises out into the audit, because a compliance
run that aborts because an API call failed is worse than one that completes with
a stated limitation.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Availability:
    available: bool
    source: str
    detail: str = ""

    def __bool__(self) -> bool:
        return self.available


def probe_credentials(allow_cli_probe: bool = True) -> Availability:
    """Work out whether a Claude credential is reachable, without a network call.

    An unset ``ANTHROPIC_API_KEY`` does not mean there are no credentials - the
    SDK also resolves ``ANTHROPIC_AUTH_TOKEN`` and an ``ant auth login`` profile
    on disk, so checking only the env var would report "no AI" on a perfectly
    configured machine.
    """
    if os.environ.get("LCA_OFFLINE"):
        return Availability(False, "offline", "LCA_OFFLINE is set")

    if os.environ.get("ANTHROPIC_API_KEY"):
        return Availability(True, "ANTHROPIC_API_KEY")
    if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return Availability(True, "ANTHROPIC_AUTH_TOKEN")

    profile_dir = Path.home() / ".config" / "anthropic"
    if profile_dir.is_dir() and any(profile_dir.iterdir()):
        return Availability(True, "ant auth profile", str(profile_dir))

    if allow_cli_probe and shutil.which("ant"):
        try:
            proc = subprocess.run(
                ["ant", "auth", "status"], capture_output=True, text=True, timeout=10
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return Availability(True, "ant auth status", proc.stdout.strip()[:200])
        except (subprocess.SubprocessError, OSError):
            pass

    return Availability(
        False,
        "none",
        "No Claude credential found. Set ANTHROPIC_API_KEY, or run `ant auth login`. "
        "The audit will still run on deterministic checks alone.",
    )


def build_client(timeout: float, max_retries: int):
    """Construct an SDK client, or return ``None`` if that is not possible.

    The zero-argument constructor is deliberate: it lets the SDK resolve
    whichever credential source is configured rather than forcing an env var.
    """
    try:
        import anthropic
    except ImportError:  # pragma: no cover - anthropic is a hard dependency
        return None
    try:
        return anthropic.Anthropic(timeout=timeout, max_retries=max_retries)
    except Exception:  # noqa: BLE001 - any construction failure means "no AI"
        return None


__all__ = ["Availability", "build_client", "probe_credentials"]
