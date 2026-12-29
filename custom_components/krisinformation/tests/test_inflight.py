"""Ensure an old response cannot cross an options change."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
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
    ("late_status", "replacement_status"),
    [
        (200, 200),
        (429, 200),
        (503, 200),
        (200, 429),
        pytest.param(200, None, id="removed"),
    ],
)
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
    hass_storage: dict,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer,
    cap_alert: dict,
    news_response: list[dict],
    notices_response: list[dict],
    source: str,
    url: str,
    event: str,
    late_status: int,
    replacement_status: int | None,
) -> None:
    """A superseded refresh cannot recover, pause or repopulate the active entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        pref_disable_polling=True,
        version=5,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    events = []
    hass.bus.async_listen(event, events.append)

    def mock_empty(status: int = 200) -> None:
        aioclient_mock.clear_requests()
        for endpoint in (
            PRODUCTION_BASE_URL,
            KRISINFORMATION_NEWS_URL,
            KRISINFORMATION_NOTICES_URL,
        ):
            if endpoint == url and status == 429:
                aioclient_mock.get(url, status=429, headers={"Retry-After": "1800"})
            else:
                aioclient_mock.get(
                    endpoint, json=snapshot() if endpoint == PRODUCTION_BASE_URL else []
                )

    mock_empty()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    history = f"{DOMAIN}.{entry.entry_id}.content_events"
    assert history in hass_storage
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed(method, url, data):
        started.set()
        await release.wait()
        if late_status != 200:
            return AiohttpClientMockResponse(
                method, url, status=late_status, headers={"Retry-After": "3600"}
            )
        payload = {
            "vma": snapshot(cap_alert),
            "news": news_response,
            "notices": notices_response,
        }
        return AiohttpClientMockResponse(method, url, json=payload[source])

    aioclient_mock.clear_requests()
    aioclient_mock.get(url, side_effect=delayed)
    previous = getattr(entry.runtime_data, f"{source}_coordinator")
    assert previous.last_update_success
    before = previous.health.last_success_at
    task = asyncio.create_task(previous.async_refresh())
    try:
        async with asyncio.timeout(3):
            await started.wait()
        freezer.tick(timedelta(seconds=1))
        if replacement_status is None:
            await hass.config_entries.async_remove(entry.entry_id)
        else:
            mock_empty(replacement_status)
            assert await hass.config_entries.async_reload(entry.entry_id)
            current = getattr(entry.runtime_data, f"{source}_coordinator")
            assert current is not previous
            assert current.last_update_success is (replacement_status == 200)
            success = current.health.last_success_at
            deadline = current.retry.deadline
        # A genuine failure of the replacement may have logged during setup.
        caplog.clear()
    finally:
        release.set()
        await task
    await hass.async_block_till_done()
    assert not events
    assert not previous.last_update_success
    assert previous.health.last_success_at == before
    assert not [
        record.message
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith("custom_components.krisinformation")
    ]
    if replacement_status is None:
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        assert history not in hass_storage
        return

    assert aioclient_mock.call_count == 3
    assert current.health.last_success_at == success
    assert current.retry.deadline == deadline
    suffix = "vma_count" if source == "vma" else source
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_{suffix}"
    )
    assert entity_id is not None
    mock_empty()
    if replacement_status == 429:
        assert success is None and deadline is not None
        assert hass.states.is_state(entity_id, "unavailable")
        freezer.tick(timedelta(seconds=1799))
        await current.async_refresh()
        assert aioclient_mock.call_count == 0
        assert not current.last_update_success
        freezer.tick(timedelta(seconds=1))
    else:
        assert success is not None and deadline is None
        assert hass.states.is_state(entity_id, "0")

    await current.async_refresh()
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert current.last_update_success
    assert hass.states.is_state(entity_id, "0")
    assert not events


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


async def test_edit_before_unload_cannot_restore_previous_clear_state(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    cap_alert: dict,
) -> None:
    """An old refresh can complete after the edit, while sensors still listen."""
    from homeassistant.helpers import entity_registry as er

    entry = mock_config_entry
    entry.add_to_hass(hass)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    source = entry.runtime_data.vma_coordinator
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, status=500)
    await source.async_refresh()
    assert not source.last_update_success

    async def edited(method, url, data):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "severity_min": "Severe"}
        )
        return AiohttpClientMockResponse(method, url, json=snapshot(cap_alert))

    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, side_effect=edited)
    with patch.object(hass.config_entries, "async_schedule_reload") as schedule:
        await source.async_refresh()
        await hass.async_block_till_done()
        schedule.assert_called_once_with(entry.entry_id)
    assert not source.last_update_success
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(rows) == 2
    assert all(hass.states.is_state(row.entity_id, "unavailable") for row in rows)
