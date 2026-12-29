"""Persistent lifecycle tracking for Krisinformation content."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import Any, Literal

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
from .models import NewsItem, NoticeItem

ContentSource = Literal["news", "notices"]
ContentItem = NewsItem | NoticeItem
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
        and snapshot.keys() == {"scope", "items"}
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

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.content_events", atomic_writes=True
        )
        self._state: dict[str, Any] = {}
        self._lock = asyncio.Lock()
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

    @staticmethod
    def _fingerprint(item: ContentItem) -> str:
        payload = json.dumps(
            item.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode()).hexdigest()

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
            current = {item.identifier: self._fingerprint(item) for item in items}
            previous_source = self._state.get(source)
            if (
                not isinstance(previous_source, dict)
                or previous_source.get("scope") != scope
                or not isinstance(previous_source.get("items"), dict)
            ):
                self._state[source] = {"scope": scope, "items": current}
                await self._async_save()
                return

            previous: dict[str, str] = previous_source["items"]
            if current == previous:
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
                ("updated", current.keys() & previous.keys()),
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

            self._state[source] = {"scope": scope, "items": current}
            await self._async_save()
