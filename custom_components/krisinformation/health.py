"""Small, in-memory observations kept out of entity states and the Recorder."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
import re

from homeassistant.util import dt as dt_util


def _version(value: str | None) -> str | None:
    """Never export arbitrary upstream header text."""
    if value and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){1,2}", value):
        return value
    return None


@dataclass(slots=True)
class SourceHealth:
    """Observe actual requests, excluding refreshes blocked by Retry-After."""

    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    error: str | None = None
    api_version: str | None = None
    latest_api_version: str | None = None
    api_warning: bool = False

    def attempt(self) -> None:
        self.last_attempt_at = dt_util.utcnow()

    def observe_headers(self, headers: Mapping[str, str]) -> None:
        """Keep only version numbers and the presence of a warning."""
        self.api_version = _version(headers.get("X-API-Version"))
        self.latest_api_version = _version(headers.get("X-API-Latest-Version"))
        self.api_warning = any(
            key in headers
            for key in ("Warning", "X-API-Warning", "Deprecation", "Sunset")
        )

    def failure(self, error: str) -> None:
        self.last_failure_at = dt_util.utcnow()
        self.error = error

    def success(self) -> None:
        self.last_success_at = dt_util.utcnow()
        self.error = None


@dataclass(slots=True)
class OlderSnapshots:
    """Bounded counters only. Never export CAP data or identifiers."""

    total: int = 0
    consecutive: int = 0
    longest: int = 0
    different: int = 0
    rechecks: int = 0
    confirmed: int = 0
    last_lag_seconds: float | None = None
    last_content_changed: bool | None = None


@dataclass(slots=True)
class VmaHealth(SourceHealth):
    """Measure timestamp regressions separately from other failed requests."""

    older_snapshots: OlderSnapshots = field(default_factory=OlderSnapshots)

    def older(
        self, lag_seconds: float, changed: bool | None, *, pending: bool = False
    ) -> None:
        stats = self.older_snapshots
        stats.total += 1
        stats.consecutive += 1
        stats.longest = max(stats.longest, stats.consecutive)
        stats.different += int(changed is True)
        stats.last_lag_seconds = lag_seconds
        stats.last_content_changed = changed
        if not pending:
            self.failure("older_snapshot")

    def success(self) -> None:
        self.older_snapshots.consecutive = 0
        super(VmaHealth, self).success()

    def failure(self, error: str) -> None:
        if error != "older_snapshot":
            self.older_snapshots.consecutive = 0
        super(VmaHealth, self).failure(error)
