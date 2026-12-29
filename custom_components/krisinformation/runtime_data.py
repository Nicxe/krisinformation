"""Runtime data for the Krisinformation integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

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

    def ensure_current(self, source: DataUpdateCoordinator) -> None:
        """A discarded result must never mark a coordinator successfully refreshed."""
        if not self.current:
            # The old source is being replaced. Avoid logging a provider outage
            # for a user edit, but still let Core handle an unsuccessful refresh.
            source.last_update_success = False
            raise UpdateFailed("Configuration changed during refresh") from None

    @property
    def current(self) -> bool:
        return (
            not self._closed
            and self._entry.data == self._data
            and self._entry.options == self._options
        )
