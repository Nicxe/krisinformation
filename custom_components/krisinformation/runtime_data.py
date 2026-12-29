"""Runtime data for the Krisinformation integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback

if TYPE_CHECKING:
    from . import KrisinformationDataUpdateCoordinator
    from .api import KrisinformationApiClient
    from .coordinator import (
        KrisinformationNewsCoordinator,
        KrisinformationNoticesCoordinator,
    )
    from .event_tracker import ContentEventTracker


@dataclass
class KrisinformationRuntimeData:
    """Runtime objects belonging to a config entry."""

    vma_coordinator: KrisinformationDataUpdateCoordinator
    api_client: KrisinformationApiClient
    news_coordinator: KrisinformationNewsCoordinator
    notices_coordinator: KrisinformationNoticesCoordinator
    event_tracker: ContentEventTracker


class EntryGuard:
    """Identify late responses from a previous config, including a manual reload."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._data = entry.data
        self._options = entry.options
        self._closed = False
        entry.async_on_unload(self.close)

    @callback
    def close(self) -> None:
        self._closed = True

    @property
    def current(self) -> bool:
        return (
            not self._closed
            and self._entry.data == self._data
            and self._entry.options == self._options
        )
