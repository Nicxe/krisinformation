"""Diagnostics contain source health only. Keep user and provider data private."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    API_ENV_PRODUCTION,
    API_ENV_TEST,
    CONF_INCLUDE_NEWS,
    CONF_INCLUDE_NOTICES,
    INCLUDE_NEWS_DEFAULT,
    INCLUDE_NOTICES_DEFAULT,
)
from .runtime_data import KrisinformationRuntimeData

_ERRORS = frozenset(
    {
        "timeout",
        "network",
        "http",
        "invalid_response",
        "older_snapshot",
        "rate_limited",
        "unavailable",
    }
)


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when is not None else None


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Export a fixed set of fields without config, titles, URLs or item details."""
    runtime: KrisinformationRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        return {"sources": {}, "storage_healthy": None}

    def enabled(key: str, default: bool) -> bool:
        return bool(entry.options.get(key, entry.data.get(key, default)))

    now = dt_util.utcnow()

    def source_info(coordinator, active: bool, *, vma: bool = False) -> dict[str, Any]:
        health = coordinator.health
        retry = coordinator.retry
        deadline = retry.deadline
        paused = active and deadline is not None and deadline > now
        error = health.error
        if paused:
            # Rate limits survive a reload, unlike coordinator timestamps.
            error = "rate_limited" if retry.status == 429 else "unavailable"
        data = coordinator.data
        count = None
        if active and data is not None:
            count = len(data["alerts"]) if vma else len(data)
        environment = coordinator.environment if vma else API_ENV_PRODUCTION
        return {
            "enabled": active,
            "environment": environment
            if environment in (API_ENV_PRODUCTION, API_ENV_TEST)
            else None,
            "last_success": coordinator.last_update_success if active else None,
            "update_interval": coordinator.update_interval.total_seconds(),
            "count": count,
            "last_attempt_at": _iso(health.last_attempt_at),
            "last_success_at": _iso(health.last_success_at),
            "last_failure_at": _iso(health.last_failure_at),
            "error": error if error in _ERRORS else None,
            "retry_at": _iso(deadline) if paused else None,
            "retry_over_24h": paused and deadline - now > timedelta(days=1),
            "rate_limited": paused and retry.status == 429,
            "api_version": health.api_version,
            "latest_api_version": health.latest_api_version,
            "api_warning": health.api_warning,
            **(
                {
                    "older_snapshots": asdict(health.older_snapshots),
                    "revision_storage_healthy": coordinator._history.revision_storage_healthy,
                    "source_time_storage_healthy": coordinator._history.source_time_storage_healthy,
                }
                if vma
                else {}
            ),
        }

    return {
        "storage_healthy": runtime.event_tracker.storage_healthy,
        "sources": {
            "vma": source_info(runtime.vma_coordinator, True, vma=True),
            "news": source_info(
                runtime.news_coordinator,
                enabled(CONF_INCLUDE_NEWS, INCLUDE_NEWS_DEFAULT),
            ),
            "notices": source_info(
                runtime.notices_coordinator,
                enabled(CONF_INCLUDE_NOTICES, INCLUDE_NOTICES_DEFAULT),
            ),
        },
    }
