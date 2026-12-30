"""Short-lived, per-entry SR revision boundaries, separate from event state."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hashlib
import json
import logging
import math

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CALLBACK_TYPE, CoreState, Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .vma import parse_time

_LOGGER = logging.getLogger(__name__)
_HISTORY = f"{DOMAIN}_vma_history"
_CHECKPOINT_SECONDS = 3600
_RETRY_SECONDS = 300
_STORE_ERRORS = (
    HomeAssistantError,
    OSError,
    TypeError,
    ValueError,
    KeyError,
    NotImplementedError,
)


def fallback_key(preferred: str, language: str) -> str:
    """Match a language pair without storing provider text or user settings."""
    return hashlib.sha256(json.dumps([preferred, language]).encode()).hexdigest()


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


@dataclass
class _EntryHistory:
    """Keep the two independent store locks across coordinator replacement."""

    times: dict[str, datetime] = field(default_factory=dict)
    revisions: dict[str, dict] = field(default_factory=dict)
    revision_error: bool = False
    revisions_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    time_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RevisionHistory:
    """Keep revision boundaries and source times, never text or event baselines."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, environment: str, area: str
    ) -> None:
        self.store = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.vma_revisions", atomic_writes=True
        )
        self._scope = hashlib.sha256(f"{environment}:{area}".encode()).hexdigest()
        # Older readers preserve unknown scopes. Keep deferred lifetimes out
        # of the active revision index, using the same validated row format.
        self._deferred_scope = f"deferred:{self._scope}"
        # A separate store keeps the original revision format readable on downgrade.
        self._time_store = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.vma_source_times", atomic_writes=True
        )
        self._hass = hass
        self._entry_id = entry_id
        self._entries = hass.data.setdefault(_HISTORY, {})
        self._entry: _EntryHistory = self._entries.setdefault(entry_id, _EntryHistory())
        self._times = self._entry.times
        self._time_writable = False
        self._saved_times: dict[str, datetime] = {}
        self._time_failures = 0
        self._time_lock = self._entry.time_lock
        self._queued_change: bool | None = None
        self._cancel_time: CALLBACK_TYPE | None = None
        self._cancel_final: CALLBACK_TYPE | None = None
        self.records: dict[str, dict] = {}
        self.deferred: dict[str, dict] = {}
        self._saved: dict[str, dict] = {}
        self._lock = self._entry.revisions_lock
        self._writable = False
        self._saving = False
        self._retry_after = 0.0

    @property
    def revision_storage_healthy(self) -> bool:
        """Report whether revision history can be read and checkpointed."""
        return self._writable and not self._entry.revision_error

    @property
    def source_time_storage_healthy(self) -> bool:
        """Report clock storage independently of revisions and content."""
        return self._time_writable and not self._time_failures

    async def async_load(self) -> None:
        # Unload can time out before the previous entry task has finished.
        # A new Store instance has its own lock, so wait across instances too.
        async with self._lock, self._time_lock:
            await self._async_load_stores()

    async def _async_load_stores(self) -> None:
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
                self._saved_times[scope] = value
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
                # Memory may contain a newer cancellation whose write failed.
                # Recover any previously unreadable scopes without discarding it.
                for scope, group in data.items():
                    known = self._entry.revisions.setdefault(scope, {})
                    for key, row in group.items():
                        prior = known.get(key)
                        if prior is None or row["sent"] > prior["sent"]:
                            known[key] = row
                        elif row["sent"] == prior["sent"] and row["kind"] == "Cancel":
                            known[key] = {
                                **row,
                                "until": max(row["until"], prior["until"]),
                            }
            self._writable = True
        except _STORE_ERRORS:
            if not self._entry.revision_error:
                _LOGGER.warning("Cannot read VMA revision history, using memory only")
            self._entry.revision_error = True
        self.records = dict(self._entry.revisions.get(self._scope, {}))
        self.deferred = dict(self._entry.revisions.get(self._deferred_scope, {}))

    def remember_fallbacks(
        self, preferred: str, fallbacks: dict[str, dict], selected: set[tuple[str, str]]
    ) -> None:
        """Bind continuity to the active revision, clearing it even on a short gap."""
        selection = fallback_key(preferred, preferred)
        for incident, row in self.records.items():
            # Never mutate a row that a concurrent Store write still owns.
            clean = row.copy()
            clean.pop("fallback", None)
            clean.pop("preferred_seen", None)
            clean.pop("selected_language", None)
            seen = (incident, row["id"]) in selected
            if message := fallbacks.get(incident):
                clean["fallback"] = fallback_key(preferred, message["info"]["language"])
                clean["preferred_seen"] = seen
            elif seen:
                # The preferred translation can remain present by itself.
                clean["selected_language"] = selection
            if clean != row:
                self.records[incident] = clean

    async def async_save(self) -> None:
        """Retain the latest accepted boundaries even when disk is unavailable."""
        now = dt_util.utcnow().timestamp()
        groups = {
            **self._entry.revisions,
            self._scope: self.records.copy(),
            self._deferred_scope: self.deferred.copy(),
        }
        for key, group in list(groups.items()):
            active = {k: v for k, v in group.items() if v["until"] > now}
            if active:
                groups[key] = active
            else:
                del groups[key]
        changed = groups != self._entry.revisions
        if changed:
            self._entry.revisions = groups
        if not self._writable or self._saving:
            return
        if not changed and now < self._retry_after:
            return
        async with self._lock:
            self._saving = True
            try:
                # Coalesce concurrent polls into a single follow-up snapshot.
                while True:
                    pending = self._entry.revisions
                    await self._async_write_revisions(pending)
                    if pending is self._entry.revisions:
                        break
            finally:
                self._saving = False

    async def _async_write_revisions(self, groups: dict[str, dict]) -> None:
        if groups == self._saved and not self._entry.revision_error:
            return
        try:
            await self.store.async_save(groups)
            if self._hass.state is CoreState.stopping:
                return
            if await self.store.async_load() != groups:
                raise OSError
        except _STORE_ERRORS:
            if self._entry.revision_error:
                self._retry_after = dt_util.utcnow().timestamp() + _RETRY_SECONDS
            else:
                _LOGGER.warning(
                    "Cannot save VMA revision history, keeping it in memory"
                )
            self._entry.revision_error = True
            return
        if self._entry.revision_error:
            _LOGGER.info("VMA revision history storage recovered")
        self._entry.revision_error = False
        self._retry_after = 0.0
        self._saved = groups

    @property
    def source_time(self) -> datetime | None:
        return self._times.get(self._scope)

    def remember_time(self, timestamp: datetime, *, content_changed: bool) -> None:
        """Commit only after the whole response passes validation and entry checks."""
        self._times[self._scope] = timestamp
        if not self._time_writable or self._times == self._saved_times:
            return
        if self._cancel_final is None:
            self._cancel_final = self._hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_FINAL_WRITE, self._async_final_write
            )
        if self._time_lock.locked():
            # Coalesce responses during a slow write, keeping only the latest
            # accepted times and whether any content changed in the meantime.
            self._queued_change = content_changed or bool(self._queued_change)
            return
        self._schedule_checkpoint(content_changed)

    def _schedule_checkpoint(self, content_changed: bool) -> None:
        if self._cancel_time is not None:
            # Keep the first deadline unless new content needs an earlier save.
            if not content_changed or self._time_failures:
                return
            self._cancel_time()
        delay = 0 if content_changed or self._time_failures else _CHECKPOINT_SECONDS
        if self._time_failures > 1:
            delay = _RETRY_SECONDS
        self._cancel_time = async_call_later(self._hass, delay, self._async_checkpoint)

    async def _async_checkpoint(self, _now: datetime) -> None:
        self._cancel_time = None
        if self._hass.state is CoreState.stopping:
            # The final-write listener will flush the latest copy once.
            return
        async with self._time_lock:
            await self._async_save_times()
        queued, self._queued_change = self._queued_change, None
        if (
            queued is not None
            and self._cancel_final is not None
            and self._times != self._saved_times
        ):
            self._schedule_checkpoint(queued)

    async def _async_save_times(self) -> None:
        """Acknowledge only a verified copy, never a newer time received mid-write."""
        if not self._time_writable or self._times == self._saved_times:
            return
        snapshot = self._times.copy()
        data = {key: value.isoformat() for key, value in snapshot.items()}
        try:
            await self._time_store.async_save(data)
            # During stop Core queues the write for its final-write phase.
            if self._hass.state is CoreState.stopping:
                return
            # Some Core versions log a failed atomic write without raising.
            if await self._time_store.async_load() != data:
                raise OSError
        except _STORE_ERRORS:
            if not self._time_failures:
                _LOGGER.warning("Cannot save VMA source times, keeping them in memory")
            self._time_failures += 1
            return
        if self._time_failures:
            _LOGGER.info("VMA source time storage recovered")
        self._time_failures = 0
        self._saved_times = snapshot

    async def _async_final_write(self, _event: Event) -> None:
        self._cancel_final = None
        await self.async_close()

    async def async_close(self) -> None:
        writable = self._writable
        self._writable = False
        if self._cancel_time is not None:
            self._cancel_time()
            self._cancel_time = None
        if self._cancel_final is not None:
            self._cancel_final()
            self._cancel_final = None
        async with self._lock, self._time_lock:
            if writable and self._entry.revision_error:
                await self._async_write_revisions(self._entry.revisions)
            await self._async_save_times()
            self._time_writable = False

    async def async_remove(self) -> None:
        """Stop pending writes and attempt each file on permanent removal."""
        self._time_writable = False
        self._writable = False
        await self.async_close()
        self._entries.pop(self._entry_id, None)
        for store, label in (
            (self._time_store, "source times"),
            (self.store, "revision history"),
        ):
            try:
                await store.async_remove()
            except _STORE_ERRORS:
                _LOGGER.warning("Cannot remove VMA %s", label)
