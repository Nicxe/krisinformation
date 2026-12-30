"""Invalid content must not become a local notification or replace valid history."""

from __future__ import annotations

from copy import deepcopy

import pytest
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from . import test_documented_automations as documented
from .cap import snapshot

hass_config_dir = documented.hass_config_dir
examples = documented.examples
notifications = documented.notifications
_URL = {"news": KRISINFORMATION_NEWS_URL, "notices": KRISINFORMATION_NOTICES_URL}
_LOCAL = {"Type": "County", "Description": "Stockholms län"}
_DISTANT = {"Type": "County", "Description": "Västra Götalands län"}


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize(
    "problem",
    [
        "area_object",
        "blank_area",
        "typed_id",
        "id_as_object",
        "mixed_list",
        "impossible_date",
        "date_as_list",
        "date_as_number",
    ],
)
async def test_invalid_content_cannot_change_local_membership(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    cap_alert: dict,
    notifications,
    source: str,
    problem: str,
) -> None:
    """Keep the other sources live and recover without any false lifecycle events."""
    local, phone = notifications
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "include_news": True, "include_notices": True},
    )
    events: list[Event] = []
    for suffix in ("news", "notice"):
        for action in ("new", "updated", "removed"):
            hass.bus.async_listen(f"{DOMAIN}_{action}_{suffix}", events.append)

    active = {
        "news": {**news_response[0], "Area": [_LOCAL]},
        "notices": {**notices_response[0], "Area": [_LOCAL]},
    }
    original = active[source]
    key = "Identifier" if source == "news" else "Id"
    candidate = {
        **original,
        key: "another-item",
        "ContentId": 404,
        "Headline": "Another article",
    }
    remote = {**candidate, "Area": [_DISTANT]}
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    for name, url in _URL.items():
        rows = [original, remote] if name == source else [active[name]]
        aioclient_mock.get(url, json=rows)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    history = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.content_events")
    baseline = deepcopy(await history.async_load())
    assert set(baseline[source]["items"]) == {original[key]}

    def assert_states(expected: str) -> None:
        registry = er.async_get(hass)
        for suffix in ("news", "notices", "vma_count", "vma_active"):
            domain = "binary_sensor" if suffix == "vma_active" else "sensor"
            unique_id = f"{DOMAIN}_{entry.entry_id}_{suffix}"
            entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
            assert entity_id is not None
            healthy = "on" if suffix == "vma_active" else "1"
            assert hass.states.is_state(
                entity_id, expected if suffix == source else healthy
            )

    async def poll(rows: list[dict]) -> None:
        aioclient_mock.clear_requests()
        aioclient_mock.get(_URL[source], json=rows)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 1

    assert_states("1")
    assert not events and not local and not phone
    damaged = dict(original)
    if problem == "area_object":
        # A non-list must not be interpreted as unlocated content for Stockholm.
        rows = [original, {**remote, "Area": _DISTANT}]
    elif problem == "mixed_list":
        # No partial commit, even if a valid new local item precedes the bad one.
        rows = [candidate, {**original, "Area": [_LOCAL, None]}]
    elif problem in {"impossible_date", "date_as_list", "date_as_number"}:
        field = "Updated" if source == "news" else "ChangedDate"
        damaged[field] = {
            "impossible_date": "2026-02-31T10:03:00Z",
            "date_as_list": [2026, 12, 1],
            "date_as_number": 20261201,
        }[problem]
        damaged["Headline"] = "Discard this revision"
        rows = [damaged]
    else:
        if problem == "blank_area":
            damaged["Area"] = [{"Type": "County"}]
        elif problem == "typed_id":
            del damaged[key]
            damaged["ContentId"] = True
        else:
            damaged[key] = {"value": original[key]}
        rows = [damaged, remote]
    await poll(rows)
    assert not coordinator.last_update_success
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.health.error == "invalid_response"
    assert_states("unavailable")
    assert not events and not local and not phone
    assert await history.async_load() == baseline

    await poll([original, remote])
    assert coordinator.last_update_success
    assert_states("1")
    assert not events and not local and not phone
    assert await history.async_load() == baseline

    # A real local match still goes to exactly the intended consumers.
    await poll([original, candidate])
    assert_states("2")
    (event,) = events
    assert event.data["source"] == source
    assert event.data["reason"] == "new" and event.data["confirmed"] is True
    assert event.data["identifier"] == candidate[key]
    assert not local
    expected_titles = [candidate["Headline"]] if source == "news" else []
    assert [call.data["title"] for call in phone] == expected_titles
