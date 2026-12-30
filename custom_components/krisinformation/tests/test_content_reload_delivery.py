"""Verify content delivery across reloads while history is being saved."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    NEWS_UPDATE_INTERVAL_SECONDS,
    NOTICES_UPDATE_INTERVAL_SECONDS,
    PRODUCTION_BASE_URL,
)

from . import test_documented_automations as documented
from .cap import CAP_TIME, snapshot

# Use the README YAML with the same local-only services as the example tests.
hass_config_dir = documented.hass_config_dir
examples = documented.examples
notifications = documented.notifications


def _responses(
    http: AiohttpClientMocker, news: list[dict], notices: list[dict]
) -> None:
    http.clear_requests()
    http.get(PRODUCTION_BASE_URL, json=snapshot())
    http.get(KRISINFORMATION_NEWS_URL, json=news)
    http.get(KRISINFORMATION_NOTICES_URL, json=notices)


@pytest.fixture
async def delivery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    notifications,
    freezer,
):
    """Establish empty news and notices baselines with all automation guards active."""
    freezer.move_to(CAP_TIME)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "include_news": True, "include_notices": True},
    )
    events: list[Event] = []

    @callback
    def observe(event: Event) -> None:
        events.append(event)

    for source in ("news", "notice"):
        for action in ("new", "updated", "removed"):
            hass.bus.async_listen(f"{DOMAIN}_{action}_{source}", observe)
    _responses(aioclient_mock, [], [])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not events and not notifications[1]
    return entry, events, notifications[1]


@pytest.mark.parametrize("source", ["news", "notices", "both"])
async def test_reload_during_scheduled_save(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    freezer,
    delivery,
    source: str,
) -> None:
    """An interrupted poll must not resend a new item from either source."""
    entry, events, phone = delivery
    news = news_response[:1] if source != "notices" else []
    notices = notices_response[:1] if source != "news" else []
    _responses(aioclient_mock, news, notices)
    tracker = entry.runtime_data.event_tracker
    save = tracker._store.async_save
    writing = asyncio.Event()
    release = asyncio.Event()

    async def blocked_save(data: dict) -> None:
        writing.set()
        await release.wait()
        await save(data)

    # Core releases the writer and cancels scheduled polls in the same turn.
    entry.async_on_unload(release.set)
    with patch.object(tracker._store, "async_save", blocked_save):
        try:
            interval = max(
                NEWS_UPDATE_INTERVAL_SECONDS, NOTICES_UPDATE_INTERVAL_SECONDS
            )
            freezer.tick(timedelta(seconds=interval + 1))
            async_fire_time_changed(hass)
            async with asyncio.timeout(3):
                await writing.wait()
            assert events
            assert await hass.config_entries.async_reload(entry.entry_id)
        finally:
            release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.event_tracker is not tracker
    assert entry.runtime_data.event_tracker.storage_healthy
    expected = [("news", item["Identifier"]) for item in news]
    expected.extend(("notices", item["Id"]) for item in notices)
    assert sorted((e.data["source"], e.data["identifier"]) for e in events) == expected
    assert all(e.data["reason"] == "new" for e in events)
    assert [call.data["title"] for call in phone] == [item["Headline"] for item in news]
    saved = await Store(hass, 1, tracker._store.key).async_load()
    for event in events:
        data = event.data
        assert saved[data["source"]]["items"] == {data["identifier"]: data["revision"]}


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("failure", ["raise", "drop"])
async def test_failed_content_save_recovers_without_replay(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    delivery,
    source: str,
    failure: str,
) -> None:
    """Retain the delivered revision through an outage spanning two coordinators."""
    entry, events, phone = delivery
    news = news_response[:1] if source == "news" else []
    notices = notices_response[:1] if source == "notices" else []
    _responses(aioclient_mock, news, notices)
    key = f"{DOMAIN}.{entry.entry_id}.content_events"
    original = Store.async_save

    async def fail(store: Store, data: dict) -> None:
        if store.key != key:
            await original(store, data)
        elif failure == "raise":
            raise PermissionError("Temporary failure")
        # A dropped write silently leaves the previous baseline on disk.

    with patch.object(Store, "async_save", fail):
        await getattr(entry.runtime_data, f"{source}_coordinator").async_refresh()
        await hass.async_block_till_done()
        (delivered,) = events
        assert delivered.data["reason"] == "new"
        assert not entry.runtime_data.event_tracker.storage_healthy
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert events == [delivered]
        assert not entry.runtime_data.event_tracker.storage_healthy
        baseline = await Store(hass, 1, key).async_load()
        assert baseline[source]["items"] == {}

    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.event_tracker.storage_healthy
    saved = await Store(hass, 1, key).async_load()
    identifier = delivered.data["identifier"]
    assert saved[source]["items"] == {identifier: delivered.data["revision"]}
    assert events == [delivered]
    assert len(phone) == len(news)

    # Real changes must still be delivered once after storage recovers.
    (news or notices)[0]["Headline"] = "Revised text"
    _responses(aioclient_mock, news, notices)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    _responses(aioclient_mock, [], [])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["reason"] for e in events] == ["new", "updated", "not_in_feed"]
    assert all(e.data["identifier"] == identifier for e in events)
    assert len(phone) == len(news)


@pytest.mark.parametrize("remove", [False, True])
async def test_canceled_poll_cannot_undo_a_later_commit(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    delivery,
    remove: bool,
) -> None:
    """A second writer or permanent deletion waits for an abandoned refresh."""
    entry, events, phone = delivery
    tracker = entry.runtime_data.event_tracker
    save = tracker._store.async_save
    writing = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def hold_first(data: dict) -> None:
        if not writing.is_set():
            writing.set()
            await release.wait()
            await save(data)
            finished.set()
        else:
            assert finished.is_set()
            await save(data)

    _responses(aioclient_mock, news_response[:1], notices_response[:1])
    with patch.object(tracker._store, "async_save", hold_first):
        first = asyncio.create_task(entry.runtime_data.news_coordinator.async_refresh())
        try:
            async with asyncio.timeout(3):
                await writing.wait()
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                if remove:
                    entry.async_on_unload(release.set)
                    await hass.config_entries.async_remove(entry.entry_id)
                else:
                    second = hass.async_create_task(
                        entry.runtime_data.notices_coordinator.async_refresh(),
                        eager_start=True,
                    )
                    release.set()
                    await second
        finally:
            release.set()
    await hass.async_block_till_done()
    assert finished.is_set()
    saved = await Store(hass, 1, tracker._store.key).async_load()
    if remove:
        assert saved is None
        assert [e.data["source"] for e in events] == ["news"]
    else:
        assert [e.data["source"] for e in events] == ["news", "notices"]
        for event in events:
            data = event.data
            assert saved[data["source"]]["items"] == {
                data["identifier"]: data["revision"]
            }
    assert len(phone) == 1


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("older", [False, True], ids=["newer", "earlier"])
async def test_reload_discards_uncommitted_edit(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    notices_response: list[dict],
    freezer,
    delivery,
    source: str,
    older: bool,
) -> None:
    """A poll canceled behind the other source's write cannot affect a reload."""
    entry, events, _ = delivery
    news = source == "news"
    field = "Updated" if news else "ChangedDate"
    current = {
        **(news_response if news else notices_response)[0],
        field: "2026-12-01T10:05:00Z",
        "Headline": "Current",
    }
    candidate = {
        **current,
        field: "2026-12-01T10:03:00Z" if older else "2026-12-01T10:06:00Z",
        "Headline": "Canceled edit",
    }

    def respond(item: dict) -> None:
        _responses(
            aioclient_mock,
            [item] if news else news_response[:1],
            notices_response[:1] if news else [item],
        )

    def coordinator():
        return getattr(entry.runtime_data, f"{source}_coordinator")

    respond(current)
    await coordinator().async_refresh()
    await hass.async_block_till_done()
    assert [event.data["headline"] for event in events] == ["Current"]
    events.clear()

    tracker = entry.runtime_data.event_tracker
    save = tracker._store.async_save
    process = tracker.async_process
    writing = asyncio.Event()
    queued = asyncio.Event()
    release = asyncio.Event()

    async def hold_write(data: dict) -> None:
        writing.set()
        await release.wait()
        await save(data)

    async def wait_for_other_feed(name, *args, **kwargs):
        if name == source:
            await writing.wait()
            queued.set()
        return await process(name, *args, **kwargs)

    respond(candidate)
    entry.async_on_unload(release.set)
    with (
        patch.object(tracker._store, "async_save", hold_write),
        patch.object(tracker, "async_process", wait_for_other_feed),
    ):
        try:
            freezer.tick(timedelta(seconds=NEWS_UPDATE_INTERVAL_SECONDS + 1))
            async_fire_time_changed(hass)
            async with asyncio.timeout(3):
                await queued.wait()
            # A previously unseen older edit still needs two completed polls.
            respond(candidate if older else current)
            assert await hass.config_entries.async_reload(entry.entry_id)
        finally:
            release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator().data[0].headline == "Current"
    respond(current)
    await coordinator().async_refresh()
    await hass.async_block_till_done()
    assert coordinator().data[0].headline == "Current"
    assert [event.data["source"] for event in events] == ["notices" if news else "news"]
