"""VMA delivery boundaries across an options edit and a scheduled reload."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.krisinformation.const import DOMAIN

from .cap import VmaFeed, followup, snapshot


async def _reload(feed: VmaFeed, response: dict) -> None:
    feed.http.clear_requests()
    feed.http.get(feed.url, json=response)
    await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done(wait_background_tasks=True)
    assert feed.http.call_count == 1


def _assert_active(feed: VmaFeed, expected: str) -> None:
    entity_id = er.async_get(feed.hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{DOMAIN}_{feed.entry.entry_id}_vma_active"
    )
    assert entity_id is not None
    assert feed.hass.states.is_state(entity_id, expected)


async def test_edit_during_revision_save_cannot_replay_new(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """An edit after delivery cannot discard the accepted source time."""
    feed = vma_feed
    await feed.start(snapshot(timestamp="2026-12-01T10:04:58Z"))
    entry = feed.entry
    manager = feed.hass.config_entries
    store = feed.coordinator._history.store
    save = store.async_save

    async def save_and_edit(data: dict) -> None:
        await save(data)
        manager.async_update_entry(
            entry, options={**entry.options, "severity_min": "Moderate"}
        )

    with (
        patch.object(store, "async_save", save_and_edit),
        patch.object(manager, "async_schedule_reload") as schedule,
    ):
        await feed.poll(snapshot(cap_alert))
        schedule.assert_called_once_with(entry.entry_id)
    assert not feed.coordinator.last_update_success
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await _reload(feed, snapshot(timestamp="2026-12-01T10:04:59Z"))
    assert entry.state is ConfigEntryState.SETUP_RETRY
    await _reload(feed, snapshot(cap_alert))
    assert entry.state is ConfigEntryState.LOADED
    _assert_active(feed, "on")
    assert [event.data["reason"] for event in feed.events] == ["new"]


@pytest.mark.parametrize("scheduled", [False, True])
async def test_reload_before_acceptance_discards_response(
    vma_feed: VmaFeed, cap_alert: dict, freezer, scheduled: bool
) -> None:
    """A discarded response must neither advance time nor cancel the incident."""
    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    started = asyncio.Event()
    release = asyncio.Event()
    poll_time = "2026-12-01T10:06:01Z"
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:05:45Z")

    async def delayed(method, url, data):
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(
            method, url, json=snapshot(cancel, timestamp=poll_time)
        )

    feed.http.clear_requests()
    feed.http.get(feed.url, side_effect=delayed)
    feed.entry.async_on_unload(release.set)
    freezer.move_to(poll_time)
    manual = None
    if scheduled:
        async_fire_time_changed(feed.hass)
    else:
        manual = asyncio.create_task(feed.coordinator.async_refresh())
    try:
        async with asyncio.timeout(3):
            await started.wait()
        await _reload(feed, snapshot(cap_alert, timestamp="2026-12-01T10:05:31Z"))
    finally:
        release.set()
        if manual is not None:
            await manual
    assert feed.entry.state is ConfigEntryState.LOADED
    _assert_active(feed, "on")
    assert not feed.events
    await feed.poll(snapshot(cancel, timestamp=poll_time))
    _assert_active(feed, "off")
    assert [event.data["reason"] for event in feed.events] == ["canceled"]


@pytest.mark.parametrize(
    ("reason", "older_empty"),
    [("new", True), ("canceled", True), ("canceled", False)],
)
async def test_scheduled_refresh_interrupted_while_saving(
    vma_feed: VmaFeed, cap_alert: dict, freezer, reason: str, older_empty: bool
) -> None:
    """The delivered time and cancellation both survive a real HA reload."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    canceled = reason == "canceled"
    await feed.start(snapshot(cap_alert) if canceled else snapshot())
    message = (
        followup(cap_alert, "Cancel", "closed", "2026-12-01T10:05:45Z")
        if canceled
        else cap_alert
    )
    poll_time = "2026-12-01T10:06:01Z"
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(message, timestamp=poll_time))
    store = feed.coordinator._history.store
    save = store.async_save
    writing = asyncio.Event()
    release = asyncio.Event()

    async def blocked_save(data: dict) -> None:
        writing.set()
        await release.wait()
        await save(data)

    # Core runs unload callbacks before cancelling scheduled background tasks
    # in the same loop turn. An independent writer can finish at that point.
    feed.entry.async_on_unload(release.set)
    with patch.object(store, "async_save", blocked_save):
        try:
            freezer.move_to(poll_time)
            async_fire_time_changed(feed.hass)
            async with asyncio.timeout(3):
                await writing.wait()
            newer = "2026-12-01T10:06:02Z"
            freezer.move_to(newer)
            timestamp = "2026-12-01T10:05:31Z" if older_empty else newer
            await _reload(feed, snapshot(timestamp=timestamp))
        finally:
            release.set()

    if older_empty:
        assert feed.entry.state is ConfigEntryState.SETUP_RETRY
        await _reload(feed, snapshot(message, timestamp=poll_time))
    assert feed.entry.state is ConfigEntryState.LOADED
    expected = "off" if canceled else "on"
    _assert_active(feed, expected)
    replay_time = "2026-12-01T10:07:01Z"
    freezer.move_to(replay_time)
    await feed.poll(snapshot(cap_alert, timestamp=replay_time))
    _assert_active(feed, expected)
    assert [event.data["reason"] for event in feed.events] == [reason]

    # The retained boundary must still allow a genuinely newer revision.
    update = followup(cap_alert, "Update", "reopened", "2026-12-01T10:07:00Z")
    await feed.poll(snapshot(update, timestamp=replay_time))
    _assert_active(feed, "on")
    assert [event.data["reason"] for event in feed.events] == [reason, "updated"]
