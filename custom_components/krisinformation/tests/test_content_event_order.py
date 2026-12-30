"""Verify what a content automation can read during a normal refresh."""

from __future__ import annotations

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_mock_service
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import snapshot


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep actual Store files and automation blueprints in a disposable directory."""
    return hass_tmp_config_dir


@pytest.fixture
def hass_storage() -> None:
    """Disable the default in-memory storage mock for this module."""


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("limit", [1, 1.0], ids=["integer", "integral-float"])
async def test_content_events_follow_state(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    source: str,
    limit: int | float,
) -> None:
    """Observe the count and headline even after a failure or outside the limit."""
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, f"include_{source}": True, "max_items": limit}
    )
    news = source == "news"
    url = KRISINFORMATION_NEWS_URL if news else KRISINFORMATION_NOTICES_URL
    suffix = "news" if news else "notice"
    changed = "Updated" if news else "ChangedDate"
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    aioclient_mock.get(url, json=[])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_{source}"
    )
    assert entity_id and hass.states.is_state(entity_id, "0")
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    observed = []

    @callback
    def observe(event: Event) -> None:
        state = hass.states.get(entity_id)
        latest = state.attributes.get("latest") or {}
        observed.append((event.data["identifier"], state.state, latest.get("headline")))

    calls = async_mock_service(hass, "test", "content_guarded")
    automations = []
    for reason, count in (("new", "1"), ("updated", "1"), ("removed", "0")):
        name = f"{DOMAIN}_{reason}_{suffix}"
        hass.bus.async_listen(name, observe)
        automations.append(
            {
                "alias": name,
                "mode": "queued",
                "triggers": [{"trigger": "event", "event_type": name}],
                "conditions": [
                    {"condition": "state", "entity_id": entity_id, "state": count}
                ],
                "actions": [
                    {
                        "action": "test.content_guarded",
                        "data": {"id": "{{ trigger.event.data.identifier }}"},
                    }
                ],
            }
        )
    assert await async_setup_component(hass, "automation", {"automation": automations})
    await hass.async_block_till_done()

    async def poll(*items: dict, status: int = 200) -> None:
        aioclient_mock.clear_requests()
        aioclient_mock.get(url, json=list(items), status=status)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    first = {"ContentId": 1, "Headline": "First", changed: "2026-12-01T10:01:00Z"}
    changed_item = {**first, "Headline": "Updated"}
    hidden = {"ContentId": 2, "Headline": "Hidden", changed: "2026-12-01T10:00:00Z"}
    await poll(first)
    await poll(status=500)
    assert hass.states.is_state(entity_id, "unavailable")
    await poll(changed_item)
    await poll(changed_item, hidden)
    await poll()
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert observed == [
        ("1", "1", "First"),
        ("1", "1", "Updated"),
        ("2", "1", "Updated"),
        ("1", "0", None),
        ("2", "0", None),
    ]
    assert [str(call.data["id"]) for call in calls] == ["1", "1", "2", "1", "2"]
