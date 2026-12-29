"""Short-lived, per-entry SR revision boundaries, separate from event state."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import hashlib
import logging
import math

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .vma import parse_time

_LOGGER = logging.getLogger(__name__)
_SOURCE_TIMES = f"{DOMAIN}_vma_source_times"
_CHECKPOINT_SECONDS = 3600
_STORE_ERRORS = (
    HomeAssistantError,
    OSError,
    TypeError,
    ValueError,
    KeyError,
    NotImplementedError,
)


def _valid(record: dict) -> bool:
    def timestamp(value):
        return (
            type(value) in (float, int)
            and -1e12 < value < 1e12
            and math.isfinite(value)
        )

    return (
        isinstance(record, dict)
        and isinstance(record.get("id"), str)
        and record.get("kind") in ("Alert", "Update", "Cancel")
        and timestamp(record.get("sent"))
        and timestamp(record.get("until"))
        and "expires" in record
        and (
            record["expires"] is None
            if record["kind"] == "Cancel"
            else timestamp(record["expires"])
        )
        and isinstance(record.get("replaced"), list)
        and all(isinstance(item, str) for item in record["replaced"])
    )


class RevisionHistory:
    """Keep revision boundaries and source times, never text or event baselines."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, environment: str, area: str
    ) -> None:
        self.store = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.vma_revisions", atomic_writes=True
        )
        self._scope = hashlib.sha256(f"{environment}:{area}".encode()).hexdigest()
        # A separate store keeps the original revision format readable on downgrade.
        self._time_store = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.vma_source_times", atomic_writes=True
        )
        self._entry_id = entry_id
        self._entry_times = hass.data.setdefault(_SOURCE_TIMES, {})
        self._times: dict[str, datetime] = self._entry_times.setdefault(entry_id, {})
        self._time_writable = False
        self._time_pending = False
        self._advanced = False
        self.records: dict[str, dict] = {}
        self._saved: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._writable = False
        self._failed = False

    async def async_load(self) -> None:
        try:
            times = await self._time_store.async_load()
            if times is not None and not isinstance(times, dict):
                raise ValueError
            latest = dt_util.utcnow() + timedelta(minutes=1)
            self._time_writable = True
            for scope, raw in (times or {}).items():
                try:
                    value = parse_time(raw)
                    if value > latest:
                        raise ValueError
                except ValueError:
                    # Preserve the store and still protect other valid scopes.
                    self._time_writable = False
                    continue
                # The running HA instance may know more than the last checkpoint.
                self._times[scope] = max(value, self._times.get(scope, value))
        except _STORE_ERRORS:
            self._time_writable = False
        if not self._time_writable:
            _LOGGER.warning("Cannot read VMA source times, using memory only")
        try:
            data = await self.store.async_load()
            if data is not None:
                if not isinstance(data, dict) or not all(
                    isinstance(group, dict)
                    and all(_valid(row) for row in group.values())
                    for group in data.values()
                ):
                    raise ValueError
                self._saved = data
                self.records = dict(data.get(self._scope, {}))
            self._writable = True
        except _STORE_ERRORS:
            _LOGGER.warning("Cannot read VMA revision history, using memory only")

    async def async_save(self) -> None:
        if not self._writable:
            return
        async with self._lock:
            now = dt_util.utcnow().timestamp()
            groups = {**self._saved, self._scope: self.records.copy()}
            for key, group in list(groups.items()):
                active = {k: v for k, v in group.items() if v["until"] > now}
                if active:
                    groups[key] = active
                else:
                    del groups[key]
            if groups == self._saved and not self._failed:
                return
            try:
                await self.store.async_save(groups)
                if await self.store.async_load() != groups:
                    raise OSError
            except _STORE_ERRORS:
                if not self._failed:
                    _LOGGER.warning(
                        "Cannot save VMA revision history, retrying on next update"
                    )
                self._failed = True
                return
            if self._failed:
                _LOGGER.info("VMA revision history storage recovered")
            self._failed = False
            self._saved = groups

    @property
    def source_time(self) -> datetime | None:
        return self._times.get(self._scope)

    def _time_data(self) -> dict[str, str]:
        self._time_pending = False
        return {key: value.isoformat() for key, value in self._times.items()}

    def remember_time(self, timestamp: datetime, *, content_changed: bool) -> None:
        """Commit only after the whole response passes validation and entry checks."""
        if self.source_time == timestamp and not (
            self._time_pending and content_changed
        ):
            return
        self._times[self._scope] = timestamp
        self._advanced = True
        if not self._time_writable or (self._time_pending and not content_changed):
            return
        # Store also flushes on HA's final write. Never push a pending hourly
        # checkpoint further out with a stream of unchanged one-minute polls.
        self._time_pending = True
        self._time_store.async_delay_save(
            self._time_data, 0 if content_changed else _CHECKPOINT_SECONDS
        )

    async def async_close(self) -> None:
        self._writable = False
        async with self._lock:
            if self._time_writable and self._advanced:
                try:
                    await self._time_store.async_save(self._time_data())
                except _STORE_ERRORS:
                    _LOGGER.warning("Cannot save VMA source times on unload")
            self._time_writable = False

    async def async_remove(self) -> None:
        """Discard the entry's clocks only on permanent removal."""
        self._entry_times.pop(self._entry_id, None)
        await self._time_store.async_remove()
        await self.store.async_remove()
