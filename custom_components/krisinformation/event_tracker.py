"""Persistent lifecycle tracking for Krisinformation content."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, Literal

from homeassistant.core import HomeAssistant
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


class ContentEventTracker:
    """Diff filtered API snapshots and persist fingerprints across restarts."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}.{entry_id}.content_events"
        )
        self._state: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        """Load the last successful snapshots."""
        loaded = await self._store.async_load()
        self._state = loaded if isinstance(loaded, dict) else {}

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
                await self._store.async_save(self._state)
                return

            previous: dict[str, str] = previous_source["items"]
            if current == previous:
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
            await self._store.async_save(self._state)
