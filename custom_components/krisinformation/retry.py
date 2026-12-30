"""Bound upstream retries independently per source and config entry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_RETRIES = f"{DOMAIN}_source_retries"
_MAX_FALLBACK = 900
_MAX_WAKE_SECONDS = 86400
_LAST_UTC = datetime.max.replace(tzinfo=UTC)
_SECOND = timedelta(seconds=1)


def _seconds_until(deadline: datetime, now: datetime) -> int:
    """Round up without losing microseconds over multi-century waits."""
    whole, fraction = divmod(deadline - now, _SECOND)
    return max(0, whole + bool(fraction))


def retry_seconds(value: str | None, now: datetime) -> int | None:
    """Return a non-negative delay, or None for an unusable Retry-After."""
    if not value or not (value := value.strip()):
        return None
    try:
        if value.isascii() and value.isdecimal():
            delay = int(value)
        else:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                return None
            delay = _seconds_until(when.astimezone(UTC), now)
        # Check the final whole-second addition for both forms of Retry-After.
        return delay if delay <= (_LAST_UTC - now) // _SECOND else None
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
            # Only bound Core's timer. The source remains paused until deadline.
            return UpdateFailed(message, retry_after=min(delay, _MAX_WAKE_SECONDS))
        except TypeError:
            # Earlier Core versions still respect the request guard below.
            return UpdateFailed(message)

    def check(self) -> None:
        """Protect manual refreshes, early timers and setup retries."""
        if self.deadline is not None:
            remaining = _seconds_until(self.deadline, dt_util.utcnow())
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
        # The local interval or fallback may itself exceed the clock's range.
        self.deadline = now + min(timedelta(seconds=delay), _LAST_UTC - now)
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
