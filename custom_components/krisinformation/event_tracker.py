"""Persistent lifecycle tracking for Krisinformation content."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
import logging
import re
from typing import Any, Literal, TypeVar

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
from .content_revision import ContentEdits, content_revision
from .models import NewsItem, NoticeItem
from .runtime_data import EntryGuard

ContentSource = Literal["news", "notices"]
ContentItem = NewsItem | NoticeItem
_Item = TypeVar("_Item", NewsItem, NoticeItem)
ContentDelivery = Callable[[], asyncio.Task[None] | None]
_VERSION = 2
_HISTORY = f"{DOMAIN}_content_history"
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


@dataclass
class _ContentHistory:
    """Keep delivered revisions and their write order across entry reloads."""

    state: dict[str, Any] = field(default_factory=dict)
    news_edits: ContentEdits[NewsItem] = field(default_factory=ContentEdits)
    notice_edits: ContentEdits[NoticeItem] = field(default_factory=ContentEdits)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    writer: asyncio.Task[None] | None = None
    save_failed: bool = False

    async def drain(self) -> None:
        """A scheduled refresh may be canceled while its write is in flight."""
        if self.writer is not None:
            await asyncio.shield(self.writer)
            self.writer = None

    @asynccontextmanager
    async def access(self) -> AsyncIterator[None]:
        """Serialize reads and writes for both sources, even after cancellation."""
        async with self.lock:
            await self.drain()
            yield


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
        self._entries = hass.data.setdefault(_HISTORY, {})
        self._history: _ContentHistory = self._entries.setdefault(
            entry_id, _ContentHistory()
        )
        self._state = self._history.state
        self.news_edits = self._history.news_edits
        self.notice_edits = self._history.notice_edits
        self._guard = guard
        self._closed = False
        self._pending: dict[
            ContentSource,
            tuple[tuple[ContentItem, ...], str, frozenset[str], CALLBACK_TYPE | None],
        ] = {}
        self._cancel_start: CALLBACK_TYPE | None = None
        self._writable = False

    @property
    def storage_healthy(self) -> bool:
        """Return whether the on-disk history can be used across restarts."""
        return self._writable and not self._history.save_failed

    async def async_load(self) -> None:
        """Keep valid snapshots but never overwrite data we could not read."""
        async with self._history.access():
            await self._async_read()

    async def _async_read(self) -> None:
        try:
            loaded = await self._store.async_load()
        except _STORE_ERRORS:
            _LOGGER.warning("Cannot read content history, tracking changes in memory")
            return
        if loaded is None:
            loaded = {}
        if isinstance(loaded, dict):
            valid = {
                source: snapshot
                for source, snapshot in loaded.items()
                if source in _EVENT_TYPES and _valid_snapshot(snapshot)
            }
            for source, snapshot in valid.items():
                # This process may already have dispatched a newer revision.
                self._state.setdefault(source, snapshot)
            self._writable = len(valid) == len(loaded)
            if self._writable:
                self._history.save_failed = self._state != valid
        if not self._writable:
            _LOGGER.warning("Cannot read content history, tracking changes in memory")

    def _start_save(self) -> None:
        """Hand off an immutable-by-convention snapshot before the next yield."""
        if not self._writable:
            return
        write = self._async_write(self._state.copy())
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        name = "Save Krisinformation content history"
        self._history.writer = (
            entry.async_create_task(self._hass, write, name, eager_start=True)
            if entry is not None
            else self._hass.async_create_task(write, name, eager_start=True)
        )

    async def _async_finish_write(self) -> None:
        """Serialize this delivery with further polls, unload and removal."""
        async with self._history.lock:
            await self._history.drain()

    async def _async_write(self, snapshot: dict[str, Any]) -> None:
        """Verify the write so a subsequent successful poll can retry it."""
        try:
            await self._store.async_save(snapshot)
            # Core may log a write failure without raising it to the caller.
            saved = await self._store.async_load() == snapshot
        except _STORE_ERRORS:
            saved = False
        if not saved and not self._history.save_failed:
            _LOGGER.warning("Cannot save content history, tracking changes in memory")
        elif saved and self._history.save_failed:
            _LOGGER.info("Content history storage recovered")
        self._history.save_failed = not saved

    async def async_close(self) -> None:
        """Discard undelivered snapshots and wait for any active save on unload."""
        self._closed = True
        if self._cancel_start is not None:
            self._cancel_start()
            self._cancel_start = None
        async with self._history.access():
            self._pending.clear()

    async def async_remove(self) -> None:
        """Remove only this entry's history on permanent deletion."""
        await self.async_close()
        async with self._history.access():
            self._entries.pop(self._entry_id, None)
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
        async with self._history.access():
            while self._pending and self._active and hass.state is CoreState.running:
                source, snapshot = self._pending.popitem()
                self._apply(source, *snapshot)
                await self._history.drain()

    async def async_process(
        self,
        source: ContentSource,
        items: tuple[_Item, ...],
        *,
        scope: str,
        unfiltered_ids: frozenset[str] = frozenset(),
        edits: ContentEdits[_Item] | None = None,
        matches: Callable[[_Item], bool] | None = None,
        after_listeners: bool = False,
    ) -> tuple[tuple[_Item, ...], ContentDelivery | None]:
        """Select one snapshot for both the sensor and its lifecycle events."""
        async with self._history.access():
            # Startup may have accepted this source while the refresh waited
            # for the other source's write. Compare against that latest edit.
            commit = None
            if edits is not None:
                items, commit = edits.prepare(items, scope)
            if matches is not None:
                items = tuple(item for item in items if matches(item))
            if not self._active or self._hass.is_stopping:
                return items, None
            if self._hass.state in (CoreState.not_running, CoreState.starting):
                # Do not commit history before automations can observe the diff.
                self._pending[source] = (items, scope, unfiltered_ids, commit)
                if self._cancel_start is None:
                    self._cancel_start = async_at_started(
                        self._hass, self._async_started
                    )
                return items, None
            if self._hass.state is CoreState.running:
                # A newer response can arrive as the started callback is scheduled.
                self._pending.pop(source, None)
                apply = partial(
                    self._apply, source, items, scope, unfiltered_ids, commit
                )
                if after_listeners:
                    # Core writes the returned data and notifies listeners in
                    # this same loop turn, before a queued poll can run.
                    return items, partial(self._deliver, apply)
                apply()
                await self._history.drain()
        return items, None

    def _deliver(self, apply: CALLBACK_TYPE) -> asyncio.Task[None] | None:
        """Commit synchronously after entity state writes, then drain independently."""
        if not self._active or self._hass.state is not CoreState.running:
            return None
        apply()
        if self._history.writer is None:
            return None
        return self._hass.async_create_task(
            self._async_finish_write(), "Finish content delivery", eager_start=True
        )

    def _apply(
        self,
        source: ContentSource,
        items: tuple[ContentItem, ...],
        scope: str,
        unfiltered_ids: frozenset[str],
        commit: CALLBACK_TYPE | None,
    ) -> None:
        """Compare and commit one snapshot without yielding to another poll."""
        # A canceled wait or discarded startup snapshot must leave no trace.
        # Commit even when fingerprints match, e.g. for a pending older edit.
        if commit is not None:
            commit()
        current = {item.identifier: content_revision(item) for item in items}
        snapshot = {"scope": scope, "items": current, "version": _VERSION}
        previous_source = self._state.get(source)
        if previous_source is None or previous_source["scope"] != scope:
            self._state[source] = snapshot
            self._start_save()
            return

        previous: dict[str, str] = previous_source["items"]
        migrating = previous_source.get("version") != _VERSION
        if not migrating and current == previous:
            if self._history.save_failed:
                self._start_save()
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
        self._start_save()
