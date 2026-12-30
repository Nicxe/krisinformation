"""Verify startup and recovery when the three public feeds fail independently."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import CAP_EVENTS, CAP_TIME, snapshot

_URL = {
    "vma": PRODUCTION_BASE_URL,
    "news": KRISINFORMATION_NEWS_URL,
    "notices": KRISINFORMATION_NOTICES_URL,
}


def _entry(template: MockConfigEntry, *, news=True, notices=True) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data=dict(template.data),
        options={
            **template.options,
            "include_news": news,
            "include_notices": notices,
        },
        version=template.version,
    )


def _assert_states(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    unavailable: tuple[str, ...] = (),
    *,
    active: bool = False,
) -> None:
    """Resolve the public entity IDs independently of localized display names."""
    registry = er.async_get(hass)
    for domain, suffix, source, expected in (
        ("sensor", "vma_count", "vma", "1" if active else "0"),
        ("binary_sensor", "vma_active", "vma", "on" if active else "off"),
        ("sensor", "news", "news", "0"),
        ("sensor", "notices", "notices", "0"),
    ):
        unique_id = f"{DOMAIN}_{entry.entry_id}_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        if source != "vma" and not entry.options[f"include_{source}"]:
            assert entity_id is None
            continue
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == ("unavailable" if source in unavailable else expected)


def _assert_calls(http: AiohttpClientMocker, expected: set[str]) -> None:
    assert http.call_count == len(expected)
    assert {str(url.with_query(None)) for _, url, _, _ in http.mock_calls} == expected


@pytest.mark.parametrize(
    "down",
    [
        ("vma",),
        ("news",),
        ("notices",),
        ("vma", "news"),
        ("vma", "notices"),
        ("news", "notices"),
    ],
)
async def test_partial_outage_only_affects_failed_sources(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    down: tuple[str, ...],
) -> None:
    """Every enabled source gets a chance to start, including when SR returns 429."""
    for source, url in _URL.items():
        if source in down:
            aioclient_mock.get(
                url,
                status=429 if source == "vma" else 503,
                headers={"Retry-After": "1800"},
            )
        else:
            aioclient_mock.get(url, json=snapshot() if source == "vma" else [])

    entry = _entry(mock_config_entry)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _assert_calls(aioclient_mock, set(_URL.values()))
    _assert_states(hass, entry, down)


async def test_first_valid_vma_after_failed_start_is_a_quiet_baseline(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
) -> None:
    """Recover VMA without reloading or announcing an already active incident."""
    events = []
    for name in CAP_EVENTS:
        hass.bus.async_listen(name, events.append)
    aioclient_mock.get(PRODUCTION_BASE_URL, json={"alerts": []})
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])
    entry = _entry(mock_config_entry)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _assert_states(hass, entry, ("vma",))

    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    await entry.runtime_data.vma_coordinator.async_refresh()
    await hass.async_block_till_done()
    _assert_calls(aioclient_mock, {PRODUCTION_BASE_URL})
    _assert_states(hass, entry, active=True)
    assert not events


@pytest.mark.parametrize(
    "news,notices", [(True, True), (False, True), (True, False), (False, False)]
)
async def test_all_enabled_sources_down_then_reload(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer,
    news: bool,
    notices: bool,
) -> None:
    """Disabled feeds cannot mask a total outage or register unused entities."""
    freezer.move_to(CAP_TIME)
    entry = _entry(mock_config_entry, news=news, notices=notices)
    enabled = {PRODUCTION_BASE_URL}
    if news:
        enabled.add(KRISINFORMATION_NEWS_URL)
    if notices:
        enabled.add(KRISINFORMATION_NOTICES_URL)
    for url in _URL.values():
        aioclient_mock.get(url, status=503, headers={"Retry-After": "900"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    _assert_calls(aioclient_mock, enabled)
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    aioclient_mock.clear_requests()
    for source, url in _URL.items():
        aioclient_mock.get(url, json=snapshot() if source == "vma" else [])
    freezer.move_to(datetime.fromisoformat(CAP_TIME) + timedelta(seconds=901))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    _assert_calls(aioclient_mock, enabled)
    _assert_states(hass, entry)


async def test_requests_overlap_and_unload_stops_polling(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Hold each initial response until all requests have started."""
    started = set()
    all_started = asyncio.Event()

    async def respond(method, url, data):
        source_url = str(url.with_query(None))
        started.add(source_url)
        if started == set(_URL.values()):
            all_started.set()
        async with asyncio.timeout(3):
            await all_started.wait()
        payload = snapshot() if source_url == PRODUCTION_BASE_URL else []
        return AiohttpClientMockResponse(method, url, json=payload)

    for url in _URL.values():
        aioclient_mock.get(url, side_effect=respond)
    entry = _entry(mock_config_entry)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _assert_calls(aioclient_mock, set(_URL.values()))
    _assert_states(hass, entry)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=15))
    await hass.async_block_till_done()
    _assert_calls(aioclient_mock, set(_URL.values()))


async def test_failed_vma_start_retries_on_its_own_timer(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
    freezer,
) -> None:
    """A partial outage must recover without a manual refresh or config reload."""
    aioclient_mock.get(PRODUCTION_BASE_URL, status=429, headers={"Retry-After": "120"})
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])
    entry = _entry(mock_config_entry)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _assert_states(hass, entry, ("vma",))
    events = []
    hass.bus.async_listen(CAP_EVENTS[0], events.append)
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0
    freezer.tick(timedelta(seconds=62))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    _assert_calls(aioclient_mock, {PRODUCTION_BASE_URL})
    _assert_states(hass, entry, active=True)
    assert not events
