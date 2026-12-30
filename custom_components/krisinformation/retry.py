"""Bound upstream retries independently per source and config entry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from math import ceil

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_RETRIES = f"{DOMAIN}_source_retries"
_MAX_FALLBACK = 900


def retry_seconds(value: str | None, now: datetime) -> int | None:
    """Return a non-negative delay, or None for an unusable Retry-After."""
    if not value or not (value := value.strip()):
        return None
    try:
        if value.isascii() and value.isdecimal():
            delay = int(value)
            # Ignore values outside the range of a representable deadline.
            if (
                delay
                > (datetime.max.replace(tzinfo=now.tzinfo) - now).total_seconds() - 1
            ):
                return None
            return delay
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            return None
        return max(0, ceil((when - now).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return None


@dataclass(slots=True)
class RetryPolicy:
    """Keep the deadline even when Home Assistant recreates a coordinator."""

    interval: int
    deadline: datetime | None = None
    status: int | None = None
    _fallback: int = 0
    recheck_after: datetime | None = None

    def _error(self, delay: int) -> UpdateFailed:
        message = f"HTTP {self.status}, retrying in {delay} seconds"
        try:
            return UpdateFailed(message, retry_after=delay)
        except TypeError:
            # Earlier Core versions still respect the request guard below.
            return UpdateFailed(message)

    def check(self) -> None:
        """Protect manual refreshes, early timers and setup retries."""
        if self.deadline is not None:
            remaining = ceil((self.deadline - dt_util.utcnow()).total_seconds())
            if remaining > 0:
                raise self._error(remaining)

    def defer(self, status: int, header: str | None) -> UpdateFailed:
        now = dt_util.utcnow()
        delay = retry_seconds(header, now)
        if delay is None:
            self._fallback = min(_MAX_FALLBACK, 2 * (self._fallback or self.interval))
            delay = self._fallback
        delay = max(delay, self.interval)
        self.status = status
        self.deadline = now + timedelta(seconds=delay)
        return self._error(delay)

    def success(self) -> None:
        self.deadline = None
        self.status = None
        self._fallback = 0


def source_retry(
    hass: HomeAssistant, entry_id: str, source: str, interval: int
) -> RetryPolicy:
    """Scope to this HA runtime so unrelated entries and endpoints stay independent."""
    policies = hass.data.setdefault(_RETRIES, {}).setdefault(entry_id, {})
    return policies.setdefault(source, RetryPolicy(interval))


def remove_retries(hass: HomeAssistant, entry_id: str) -> None:
    """Discard deadlines when the entry itself is removed."""
    hass.data.get(_RETRIES, {}).pop(entry_id, None)
