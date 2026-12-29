"""Persistent lifecycle tracking for Krisinformation content."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal

from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .const import (
    API_ENV_PRODUCTION,
    DOMAIN,
    EVENT_NEW_NEWS,
    EVENT_NEW_NOTICE,
    EVENT_REMOVED_NEWS,
    EVENT_REMOVED_NOTICE,
    EVENT_UPDATED_NEWS,
    EVENT_UPDATED_NOTICE,
)
from .content_revision import content_revision
from .models import NewsItem, NoticeItem
from .runtime_data import EntryGuard

ContentSource = Literal["news", "notices"]
ContentItem = NewsItem | NoticeItem
_VERSION = 2
_LOGGER = logging.getLogger(__name__)
_STORE_ERRORS = (
    HomeAssistantError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    NotImplementedError,
)

_EVENT_TYPES = {
    "news": {
        "new": EVENT_NEW_NEWS,
        "updated": EVENT_UPDATED_NEWS,
        "removed": EVENT_REMOVED_NEWS,
    },
    "notices": {
        "new": EVENT_NEW_NOTICE,
        "updated": EVENT_UPDATED_NOTICE,
        "removed": EVENT_REMOVED_NOTICE,
    },
}


def _valid_snapshot(snapshot: Any) -> bool:
    """Validate persisted identifiers and revisions before treating them as events."""
    return (
        isinstance(snapshot, dict)
        and (
            snapshot.keys() == {"scope", "items"}
            or (
                snapshot.keys() == {"scope", "items", "version"}
                and snapshot["version"] == _VERSION
            )
        )
        and isinstance(snapshot["scope"], str)
        and bool(snapshot["scope"])
        and isinstance(snapshot["items"], dict)
        and all(
            isinstance(key, str)
            and key.strip()
            and isinstance(value, str)
            and re.fullmatch(r"[a-f0-9]{64}", value)
            for key, value in snapshot["items"].items()
        )
    )


class ContentEventTracker:
    """Diff filtered API snapshots and persist fingerprints across restarts."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, guard: EntryGuard | None = None
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.content_events", atomic_writes=True
        )
        self._state: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._guard = guard
        self._closed = False
        self._pending: dict[
            ContentSource, tuple[tuple[ContentItem, ...], str, frozenset[str]]
        ] = {}
        self._cancel_start: CALLBACK_TYPE | None = None
        self._writable = False
        self._save_failed = False

    @property
    def storage_healthy(self) -> bool:
        """Return whether the on-disk history can be used across restarts."""
        return self._writable and not self._save_failed

    async def async_load(self) -> None:
        """Keep valid snapshots but never overwrite data we could not read."""
        try:
            loaded = await self._store.async_load()
        except _STORE_ERRORS:
            _LOGGER.warning("Cannot read content history, tracking changes in memory")
            return
        if loaded is None:
            self._writable = True
            return
        if isinstance(loaded, dict):
            self._state = {
                source: snapshot
                for source, snapshot in loaded.items()
                if source in _EVENT_TYPES and _valid_snapshot(snapshot)
            }
            self._writable = len(self._state) == len(loaded)
        if not self._writable:
            _LOGGER.warning("Cannot read content history, tracking changes in memory")

    async def _async_save(self) -> None:
        """Retry failed saves on the next successful poll, even if unchanged."""
        if not self._writable:
            return
        try:
            await self._store.async_save(self._state.copy())
            # Core may log a write failure without raising it to the caller.
            saved = await self._store.async_load() == self._state
        except _STORE_ERRORS:
            saved = False
        if not saved and not self._save_failed:
            _LOGGER.warning("Cannot save content history, tracking changes in memory")
        elif saved and self._save_failed:
            _LOGGER.info("Content history storage recovered")
        self._save_failed = not saved

    async def async_close(self) -> None:
        """Discard undelivered snapshots and wait for any active save on unload."""
        self._closed = True
        if self._cancel_start is not None:
            self._cancel_start()
            self._cancel_start = None
        async with self._lock:
            self._pending.clear()

    async def async_remove(self) -> None:
        """Remove only this entry's history on permanent deletion."""
        await self.async_close()
        try:
            await self._store.async_remove()
        except _STORE_ERRORS:
            _LOGGER.warning("Cannot remove content history")

    @property
    def _active(self) -> bool:
        return not self._closed and (self._guard is None or self._guard.current)

    async def _async_started(self, hass: HomeAssistant) -> None:
        """Deliver the latest snapshots after automation startup."""
        self._cancel_start = None
        async with self._lock:
            while self._pending and self._active and hass.state is CoreState.running:
                source, snapshot = self._pending.popitem()
                await self._async_apply(source, *snapshot)

    async def async_process(
        self,
        source: ContentSource,
        items: tuple[ContentItem, ...],
        *,
        scope: str,
        unfiltered_ids: frozenset[str] = frozenset(),
    ) -> None:
        """Emit lifecycle events for one successful filtered snapshot."""
        async with self._lock:
            if not self._active or self._hass.is_stopping:
                return
            if self._hass.state in (CoreState.not_running, CoreState.starting):
                # Do not commit history before automations can observe the diff.
                self._pending[source] = (items, scope, unfiltered_ids)
                if self._cancel_start is None:
                    self._cancel_start = async_at_started(
                        self._hass, self._async_started
                    )
                return
            if self._hass.state is CoreState.running:
                # A newer response can arrive as the started callback is scheduled.
                self._pending.pop(source, None)
                await self._async_apply(source, items, scope, unfiltered_ids)

    async def _async_apply(
        self,
        source: ContentSource,
        items: tuple[ContentItem, ...],
        scope: str,
        unfiltered_ids: frozenset[str],
    ) -> None:
        """Compare and commit one snapshot under the shared history lock."""
        current = {item.identifier: content_revision(item) for item in items}
        snapshot = {"scope": scope, "items": current, "version": _VERSION}
        previous_source = self._state.get(source)
        if previous_source is None or previous_source["scope"] != scope:
            self._state[source] = snapshot
            await self._async_save()
            return

        previous: dict[str, str] = previous_source["items"]
        migrating = previous_source.get("version") != _VERSION
        if not migrating and current == previous:
            if self._save_failed:
                await self._async_save()
            return

        context = {
            "config_entry_id": self._entry_id,
            "source": source,
            "environment": API_ENV_PRODUCTION,
            "incident_id": None,
        }
        current_items = {item.identifier: item for item in items}
        for reason, identifiers in (
            ("new", current.keys() - previous.keys()),
            # Legacy hashes include presentation fields. Only membership is
            # comparable on the first successful poll after an upgrade.
            ("updated", set() if migrating else current.keys() & previous.keys()),
        ):
            for identifier in sorted(identifiers):
                if current[identifier] == previous.get(identifier):
                    continue
                self._hass.bus.async_fire(
                    _EVENT_TYPES[source][reason],
                    {
                        **current_items[identifier].as_dict(),
                        **context,
                        "reason": reason,
                        "confirmed": True,
                        "revision": current[identifier],
                    },
                )
        for identifier in sorted(previous.keys() - current.keys()):
            # Absence alone cannot distinguish deletion from a moving API window.
            self._hass.bus.async_fire(
                _EVENT_TYPES[source]["removed"],
                {
                    **context,
                    "identifier": identifier,
                    "reason": "filtered_out"
                    if identifier in unfiltered_ids
                    else "not_in_feed",
                    "confirmed": False,
                    "revision": previous[identifier],
                },
            )

        self._state[source] = snapshot
        await self._async_save()
