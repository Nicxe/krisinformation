"""Synthetic SR v3 scenarios for coordinator tests. No network or wall clock."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from homeassistant.core import Event, HomeAssistant, callback
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import PRODUCTION_BASE_URL, TEST_BASE_URL

CAP_TIME = "2026-12-01T10:05:00Z"
CAP_EVENTS = (
    "krisinformation_new_alert",
    "krisinformation_updated_alert",
    "krisinformation_canceled_alert",
)


def snapshot(*messages: dict, timestamp: str = CAP_TIME) -> dict[str, Any]:
    """Build a complete response, including the valid empty snapshot."""
    return {"timestamp": timestamp, "alerts": deepcopy(list(messages))}


def followup(message: dict, kind: str, identifier: str, sent: str) -> dict:
    """Reference a prior CAP message using the full SR reference triple."""
    return {
        **deepcopy(message),
        "identifier": identifier,
        "msgType": kind,
        "sent": sent,
        "references": f"{message['sender']},{message['identifier']},{message['sent']}",
        "info": None if kind == "Cancel" else deepcopy(message["info"]),
    }


class VmaFeed:
    """Run one mocked poll at a time, retaining events across transitions."""

    def __init__(
        self, hass: HomeAssistant, http: AiohttpClientMocker, entry: MockConfigEntry
    ) -> None:
        self.hass = hass
        self.http = http
        self.entry = entry
        self.url = (
            TEST_BASE_URL
            if entry.options["api_environment"] == "test"
            else PRODUCTION_BASE_URL
        )
        self.events: list[Event] = []
        self.listen(*CAP_EVENTS)

    def listen(self, *names: str) -> None:
        for name in names:
            self.hass.bus.async_listen(name, self._record_event)

    @callback
    def _record_event(self, event: Event) -> None:
        """Record bus delivery order before executor scheduling can reorder events."""
        self.events.append(event)

    @property
    def coordinator(self):
        return self.entry.runtime_data.vma_coordinator

    async def start(self, response: dict) -> None:
        self.http.get(self.url, json=response)
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        assert self.http.call_count == 1
        assert not self.events

    async def poll(
        self, response: Any = None, *, status: int = 200, headers: dict | None = None
    ) -> None:
        self.http.clear_requests()
        self.http.get(self.url, json=response, status=status, headers=headers or {})
        await self.coordinator.async_refresh()
        await self.hass.async_block_till_done()
        assert self.http.call_count == 1
