"""Content storage failures must stay independent of source availability."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation import event_tracker
from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)
from custom_components.krisinformation.helpers import news_unique_id, notices_unique_id
from custom_components.krisinformation.revision_history import RevisionHistory

from .cap import CAP_TIME, VmaFeed, followup, snapshot


@pytest.fixture
def history_store(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace only the integration's content store."""
    store = MagicMock(spec=Store)
    store.async_load.return_value = None
    monkeypatch.setattr(event_tracker, "Store", lambda *args, **kwargs: store)
    return store


async def _setup_and_refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
) -> MockConfigEntry:
    """Seed both feeds silently and announce a new article exactly once."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        version=5,
        minor_version=2,
    )
    aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=news_response[:1])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=notices_response)
    events: list[Event] = []
    for source in ("news", "notice"):
        for verb in ("new", "updated", "removed"):
            hass.bus.async_listen(f"krisinformation_{verb}_{source}", events.append)

    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not events
    assert entry.runtime_data.event_tracker.storage_healthy is False
    assert entry.runtime_data.vma_coordinator.last_update_success
    aioclient_mock.clear_requests()
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=news_response)
    for _ in range(2):
        await entry.runtime_data.news_coordinator.async_refresh()
        await hass.async_block_till_done()
    assert [(event.event_type, event.data["identifier"]) for event in events] == [
        ("krisinformation_new_news", "news-newer")
    ]
    for unique_id in (
        news_unique_id(entry.entry_id),
        notices_unique_id(entry.entry_id),
    ):
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "2"
    return entry


@pytest.mark.parametrize(
    "unreadable",
    [
        HomeAssistantError("private-message"),
        OSError("private-message"),
        ["private-message"],
        {"news": {"scope": "private-message", "items": {"id": None}}},
        {"notices": {"scope": "private-message", "items": []}},
        {"unexpected": "private-message"},
    ],
)
async def test_unreadable_history_is_never_overwritten(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    history_store: MagicMock,
    caplog: pytest.LogCaptureFixture,
    unreadable: Any,
) -> None:
    """Preserve unreadable data while tracking changes in memory."""
    if isinstance(unreadable, Exception):
        history_store.async_load.side_effect = unreadable
    else:
        history_store.async_load.return_value = unreadable
    await _setup_and_refresh(
        hass, aioclient_mock, empty_response, news_response, notices_response
    )
    history_store.async_save.assert_not_awaited()
    assert "private-message" not in caplog.text
    assert caplog.text.count("Cannot read content history") == 1


@pytest.mark.parametrize("silent_failure", [False, True])
async def test_write_failures_recover_on_unchanged_refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    history_store: MagicMock,
    caplog: pytest.LogCaptureFixture,
    silent_failure: bool,
) -> None:
    """Retry even when Core only logged a write error and returned normally."""
    caplog.set_level(logging.INFO, logger=event_tracker.__name__)
    if not silent_failure:
        history_store.async_save.side_effect = OSError("private-message")
    entry = await _setup_and_refresh(
        hass, aioclient_mock, empty_response, news_response, notices_response
    )
    assert "private-message" not in caplog.text
    assert caplog.text.count("Cannot save content history") == 1
    assert entry.runtime_data.event_tracker.storage_healthy is False

    async def persist(snapshot):
        history_store.async_load.return_value = snapshot

    history_store.async_save.side_effect = persist
    history_store.async_save.reset_mock()
    for _ in range(2):
        await entry.runtime_data.news_coordinator.async_refresh()
        await hass.async_block_till_done()
    history_store.async_save.assert_awaited_once()
    assert entry.runtime_data.event_tracker.storage_healthy is True
    assert caplog.text.count("Content history storage recovered") == 1
    for source in ("news", "notices"):
        assert len(history_store.async_load.return_value[source]["items"]) == 2


async def test_failed_hourly_clock_write_retries_unchanged_time(
    hass: HomeAssistant, freezer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent hourly write failure must not acknowledge the old stored time."""
    history = RevisionHistory(hass, "clock", "production", "Stockholm")
    await history.async_load()
    start = datetime.fromisoformat(CAP_TIME)
    freezer.move_to(start)
    history.remember_time(start, content_changed=True)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    store = history._time_store
    initial = await store.async_load()
    assert list(initial.values()) == [start.isoformat()]

    save = store.async_save
    attempts = []

    async def drop_first_write(data):
        attempts.append(data)
        if len(attempts) > 1:
            await save(data)

    monkeypatch.setattr(store, "async_save", drop_first_write)
    later = start + timedelta(minutes=1)
    freezer.move_to(later)
    history.remember_time(later, content_changed=False)
    freezer.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(attempts) == 1
    assert await store.async_load() == initial
    assert history.source_time == later
    assert not history.source_time_storage_healthy
    assert history.revision_storage_healthy

    history.remember_time(later, content_changed=False)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert list((await store.async_load()).values()) == [later.isoformat()]
    assert history.source_time_storage_healthy
    await history.async_close()
    assert len(attempts) == 2


@pytest.mark.parametrize("fail_first", [False, True], ids=["unload", "early-retry"])
async def test_newer_clock_during_inflight_write(
    hass: HomeAssistant, freezer, monkeypatch: pytest.MonkeyPatch, fail_first: bool
) -> None:
    """Unload or a failed checkpoint must flush the newer time before the hour."""
    history = RevisionHistory(hass, "clock", "production", "Stockholm")
    await history.async_load()
    store = history._time_store
    save = store.async_save
    started = asyncio.Event()
    release = asyncio.Event()
    writes = []

    async def delay_write(data):
        writes.append(list(data.values()))
        if len(writes) == 1:
            started.set()
            await release.wait()
            if fail_first:
                return
        await save(data)

    monkeypatch.setattr(store, "async_save", delay_write)
    start = datetime.fromisoformat(CAP_TIME)
    later = start + timedelta(minutes=1)
    freezer.move_to(start)
    history.remember_time(start, content_changed=True)
    async_fire_time_changed(hass)
    closing = None
    try:
        async with asyncio.timeout(3):
            await started.wait()
            # The next poll's revision check must not wait on the clock store.
            await history.async_save()
        freezer.move_to(later)
        history.remember_time(later, content_changed=False)
        if not fail_first:
            closing = asyncio.create_task(history.async_close())
            await asyncio.sleep(0)
            assert not closing.done()
    finally:
        release.set()
    if closing is not None:
        await closing
    else:
        await hass.async_block_till_done()
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert list((await store.async_load()).values()) == [later.isoformat()]
    if closing is None:
        await history.async_close()
    freezer.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert writes == [[start.isoformat()], [later.isoformat()]]


async def test_newer_cancellation_during_revision_save(
    vma_feed: VmaFeed, cap_alert: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the latest boundary if another arrival races a slow disk write."""
    feed = vma_feed
    await feed.start(snapshot())
    history = feed.coordinator._history
    started = asyncio.Event()
    release = asyncio.Event()
    save = history.store.async_save
    writes = []

    async def delayed(groups):
        writes.append(groups[history._scope]["incident-a"]["kind"])
        if len(writes) == 1:
            started.set()
            await release.wait()
        await save(groups)

    monkeypatch.setattr(history.store, "async_save", delayed)
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(cap_alert))
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:04:00Z")
    try:
        async with asyncio.timeout(3):
            await feed.coordinator.async_refresh()
            await started.wait()
            feed.http.clear_requests()
            feed.http.get(feed.url, json=snapshot(cancel))
            await feed.coordinator.async_refresh()
            assert history.records["incident-a"]["kind"] == "Cancel"
            assert writes == ["Alert"]
    finally:
        release.set()
    await feed.hass.async_block_till_done()
    assert writes == ["Alert", "Cancel"]
    stored = await history.store.async_load()
    assert stored[history._scope]["incident-a"]["kind"] == "Cancel"
    assert [event.data["reason"] for event in feed.events] == ["new", "canceled"]
    assert history.revision_storage_healthy
    await feed.hass.config_entries.async_remove(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    assert await history.store.async_load() is None
    removed = RevisionHistory(feed.hass, feed.entry.entry_id, "production", "Stockholm")
    await removed.async_load()
    assert not removed.records
