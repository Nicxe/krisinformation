"""Verify server-directed waits with a fixed clock and mocked HA requests."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import CAP_TIME, snapshot

_START = datetime.fromisoformat(CAP_TIME)
_URL = {
    "vma": PRODUCTION_BASE_URL,
    "news": KRISINFORMATION_NEWS_URL,
    "notices": KRISINFORMATION_NOTICES_URL,
}
_INTERVAL = {"vma": 60, "news": 600, "notices": 300}


def _mock_success(http: AiohttpClientMocker) -> None:
    http.clear_requests()
    http.get(PRODUCTION_BASE_URL, json=snapshot())
    http.get(KRISINFORMATION_NEWS_URL, json=[])
    http.get(KRISINFORMATION_NOTICES_URL, json=[])


@pytest.fixture
async def enabled_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer,
) -> MockConfigEntry:
    """Drive refreshes manually so moving the clock cannot race HA's poll timers."""
    freezer.move_to(_START)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_config_entry.data),
        options={
            **mock_config_entry.options,
            "include_news": True,
            "include_notices": True,
        },
        pref_disable_polling=True,
        version=mock_config_entry.version,
    )
    _mock_success(aioclient_mock)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 3
    return entry


def _assert_wait(coordinator, source: str, seconds: int) -> None:
    assert not coordinator.last_update_success
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.retry_after == seconds
    assert coordinator.update_interval == timedelta(seconds=_INTERVAL[source])


@pytest.mark.parametrize("source", ["vma", "news", "notices"])
@pytest.mark.parametrize(
    "status,header,delay",
    [
        (429, "1800", 1800),
        (503, "Tue, 01 Dec 2026 10:35:00 GMT", 1800),
        (429, "0", 0),
        (503, "1", 1),
        (429, "60", 60),
        (503, "900", 900),
    ],
)
async def test_retry_after_prevents_early_requests(
    enabled_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer,
    source: str,
    status: int,
    header: str,
    delay: int,
) -> None:
    """Honor valid long waits and retain normal cadence for short ones."""
    coordinator = getattr(enabled_entry.runtime_data, f"{source}_coordinator")
    wait = max(_INTERVAL[source], delay)
    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], status=status, headers={"Retry-After": header})
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1
    _assert_wait(coordinator, source, wait)

    _mock_success(aioclient_mock)
    freezer.move_to(_START + timedelta(seconds=wait - 1))
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 0
    _assert_wait(coordinator, source, 1)

    freezer.move_to(_START + timedelta(seconds=wait))
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1
    assert coordinator.last_update_success
    assert coordinator.update_interval == timedelta(seconds=_INTERVAL[source])


@pytest.mark.parametrize("source", ["vma", "news", "notices"])
async def test_fallback_is_bounded_and_resets_after_success(
    enabled_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer,
    source: str,
) -> None:
    """An invalid or missing header cannot cause a busy loop or permanent slowdown."""
    coordinator = getattr(enabled_entry.runtime_data, f"{source}_coordinator")
    now = _START
    for attempt, header in enumerate((None, "-1", "invalid", "0.5", None), start=1):
        aioclient_mock.clear_requests()
        headers = {} if header is None else {"Retry-After": header}
        aioclient_mock.get(_URL[source], status=429, headers=headers)
        await coordinator.async_refresh()
        assert aioclient_mock.call_count == 1
        delay = min(_INTERVAL[source] * 2**attempt, 900)
        _assert_wait(coordinator, source, delay)
        now += timedelta(seconds=delay)
        freezer.move_to(now)

    _mock_success(aioclient_mock)
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1
    assert coordinator.last_update_success

    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], status=429)
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1
    _assert_wait(coordinator, source, min(2 * _INTERVAL[source], 900))


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_content_pause_survives_reload_and_other_sources_refresh(
    hass: HomeAssistant,
    enabled_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer,
    source: str,
) -> None:
    """Reloading must not bypass an active wait or suspend unrelated feeds."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], status=429, headers={"Retry-After": "1800"})
    before = getattr(enabled_entry.runtime_data, f"{source}_coordinator")
    await before.async_refresh()
    _assert_wait(before, source, 1800)

    _mock_success(aioclient_mock)
    freezer.move_to(_START + timedelta(seconds=600))
    assert await hass.config_entries.async_reload(enabled_entry.entry_id)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 2
    requested = {
        str(url.with_query(None)) for _, url, _, _ in aioclient_mock.mock_calls
    }
    assert requested == set(_URL.values()) - {_URL[source]}
    after = getattr(enabled_entry.runtime_data, f"{source}_coordinator")
    _assert_wait(after, source, 1200)
    for other in _URL.keys() - {source}:
        assert getattr(
            enabled_entry.runtime_data, f"{other}_coordinator"
        ).last_update_success

    freezer.move_to(_START + timedelta(seconds=1800))
    await after.async_refresh()
    assert aioclient_mock.call_count == 3
    assert after.last_update_success
