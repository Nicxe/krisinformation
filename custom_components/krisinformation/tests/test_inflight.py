"""Ensure an old response cannot cross an options change."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.krisinformation.const import (
    DOMAIN,
    PRODUCTION_BASE_URL,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
)
from .cap import snapshot


@pytest.mark.parametrize(
    ("source", "url", "event"),
    [
        ("vma", PRODUCTION_BASE_URL, "krisinformation_new_alert"),
        ("news", KRISINFORMATION_NEWS_URL, "krisinformation_new_news"),
        ("notices", KRISINFORMATION_NOTICES_URL, "krisinformation_new_notice"),
    ],
)
async def test_response_from_unloaded_entry_is_discarded(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
    news_response: list[dict],
    notices_response: list[dict],
    source: str,
    url: str,
    event: str,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data={"municipality": "Hela Sverige"}, version=5, minor_version=2
    )
    entry.add_to_hass(hass)
    events = []
    hass.bus.async_listen(event, events.append)

    def mock_empty():
        aioclient_mock.clear_requests()
        aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
        aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
        aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])

    mock_empty()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed(method, url, data):
        started.set()
        await release.wait()
        payload = {
            "vma": snapshot(cap_alert),
            "news": news_response,
            "notices": notices_response,
        }
        return AiohttpClientMockResponse(method, url, json=payload[source])

    aioclient_mock.clear_requests()
    aioclient_mock.get(url, side_effect=delayed)
    previous = getattr(entry.runtime_data, f"{source}_coordinator")
    task = asyncio.create_task(previous.async_refresh())
    try:
        async with asyncio.timeout(3):
            await started.wait()
        mock_empty()
        assert await hass.config_entries.async_reload(entry.entry_id)
    finally:
        release.set()
        await task
    await hass.async_block_till_done()
    assert not events
    assert aioclient_mock.call_count == 3
    assert getattr(entry.runtime_data, f"{source}_coordinator") is not previous


async def test_adjacent_changes_only_schedule_one_reload(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entry = mock_config_entry
    entry.add_to_hass(hass)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        for severity in ("Moderate", "Severe"):
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, "severity_min": severity}
            )
        await hass.async_block_till_done()
        reload.assert_awaited_once_with(entry.entry_id)
    assert aioclient_mock.call_count == 2
    assert entry.runtime_data.vma_coordinator.options["severity_min"] == "Severe"


async def test_adjacent_edits_back_to_original_do_not_reload(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entry = mock_config_entry
    entry.add_to_hass(hass)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    original = entry.runtime_data
    for level in ("Severe", "Minor"):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "severity_min": level}
        )
    await hass.async_block_till_done()
    assert entry.runtime_data is original
    assert aioclient_mock.call_count == 1
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "severity_min": "Severe"}
    )
    await hass.async_block_till_done()
    assert entry.runtime_data is not original
    assert aioclient_mock.call_count == 2
