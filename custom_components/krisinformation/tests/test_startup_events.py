"""Verify saved content changes reach an automation registered during startup."""

from __future__ import annotations

from copy import deepcopy

import pytest
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_mock_service
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import CAP_EVENTS, snapshot

_CONTENT_EVENTS = [
    f"krisinformation_{reason}_{source}"
    for reason in ("new", "updated", "removed")
    for source in ("news", "notice")
]


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep HA's default automation blueprints in a temporary directory."""
    return hass_tmp_config_dir


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={"name": "Krisinformation", "municipality": "Hela Sverige"},
        options={"include_news": True, "include_notices": True},
        version=5,
        minor_version=2,
    )


def _history_key(entry: MockConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}.content_events"


def _responses(
    http: AiohttpClientMocker, news: list[dict], notices: list[dict], vma: dict
) -> None:
    http.clear_requests()
    http.get(PRODUCTION_BASE_URL, json=vma)
    http.get(KRISINFORMATION_NEWS_URL, json=news)
    http.get(KRISINFORMATION_NOTICES_URL, json=notices)


async def _install_automation(hass: HomeAssistant):
    """Run HA's own event trigger and queued actions without sending notifications."""
    calls = async_mock_service(hass, "test", "record_content")
    automation = {
        "alias": "Count startup events",
        "mode": "queued",
        "triggers": [{"trigger": "event", "event_type": list(_CONTENT_EVENTS)}],
        "actions": [
            {
                "action": "test.record_content",
                "data": {"identifier": "{{ trigger.event.data.identifier }}"},
            }
        ],
    }
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()
    return calls


@pytest.mark.parametrize("scenario", ["changed", "unchanged", "unloaded"])
async def test_cold_start_automation_delivery(
    hass: HomeAssistant,
    hass_storage: dict,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    single_alert_response: dict,
    scenario: str,
) -> None:
    """Deliver changes after HA arms triggers, once, and only for a loaded entry."""
    entry = _entry()
    entry.add_to_hass(hass)
    _responses(aioclient_mock, news_response[:1], notices_response[:1], snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _history_key(entry) in hass_storage

    hass.set_state(CoreState.not_running)
    observed = []

    @callback
    def observe(event: Event) -> None:
        observed.append((hass.state, event.event_type, event.data["identifier"]))

    for event_type in (*_CONTENT_EVENTS, *CAP_EVENTS):
        hass.bus.async_listen(event_type, observe)

    # The integration starts before its consuming automation. The first VMA
    # snapshot must remain quiet even when a warning appeared while offline.
    size = 1 if scenario == "unchanged" else 2
    _responses(
        aioclient_mock,
        news_response[:size],
        notices_response[:size],
        single_alert_response,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 3
    # A slow startup may include a second poll before triggers are attached.
    await entry.runtime_data.news_coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not observed
    if scenario == "unloaded":
        assert await hass.config_entries.async_unload(entry.entry_id)

    calls = await _install_automation(hass)
    assert not calls and not observed
    await hass.async_start()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.state is CoreState.running
    (automation,) = hass.states.async_all("automation")
    assert automation.state == "on"
    if scenario == "unloaded":
        assert not calls and not observed
        # A canceled delivery may still be discovered on the next successful poll.
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    expected = (
        []
        if scenario == "unchanged"
        else [
            (CoreState.running, "krisinformation_new_news", "news-newer"),
            (CoreState.running, "krisinformation_new_notice", "notice-newer"),
        ]
    )
    assert sorted(observed) == expected
    assert sorted(call.data["identifier"] for call in calls) == sorted(
        event[2] for event in expected
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sorted(observed) == expected
    assert len(calls) == len(expected)


async def test_only_permanent_removal_deletes_own_history(
    hass: HomeAssistant,
    hass_storage: dict,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
) -> None:
    """Removing one entry must not erase the second entry's delivery history."""
    _responses(aioclient_mock, news_response, notices_response, snapshot())
    first, second = _entry(), _entry()
    for entry in (first, second):
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    first_history = deepcopy(hass_storage[_history_key(first)])
    second_history = deepcopy(hass_storage[_history_key(second)])

    assert await hass.config_entries.async_unload(first.entry_id)
    assert hass_storage[_history_key(first)] == first_history
    await hass.config_entries.async_remove(first.entry_id)
    await hass.async_block_till_done()
    assert _history_key(first) not in hass_storage
    assert hass_storage[_history_key(second)] == second_history
