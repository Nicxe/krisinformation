"""A stale first response must never clear and replay a delivered warning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant.common import async_fire_time_changed

from .cap import CAP_TIME, VmaFeed, followup, snapshot


@pytest.mark.parametrize("offset", [-60, -2, -1, 0, 1, 2, 60, 60.001])
async def test_exact_source_clock_boundary(
    vma_feed: VmaFeed, cap_alert: dict, offset: float
) -> None:
    """Keep the offset instant, including a non-UTC representation of SR time."""
    feed = vma_feed
    await feed.start(snapshot(timestamp="2026-12-01T10:03:00Z"))
    instant = datetime.fromisoformat(CAP_TIME) + timedelta(seconds=offset)
    stamp = instant.astimezone(timezone(timedelta(hours=1))).isoformat()
    await feed.poll(snapshot(cap_alert, timestamp=stamp))
    if offset > 60:
        assert feed.coordinator.health.error == "invalid_response"
        assert not feed.events
        assert feed.coordinator._history.source_time == datetime.fromisoformat(
            "2026-12-01T10:03:00Z"
        )
        return
    assert feed.coordinator._history.source_time == instant
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await feed.poll(snapshot(cap_alert, timestamp=instant.isoformat()))
    assert feed.coordinator.last_update_success
    assert len(feed.events) == 1


async def test_clock_correction_retries_the_original_checkpoint(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """An accepted correction can retry storage but never commit the older time."""
    feed = vma_feed
    await feed.start(snapshot())
    history = feed.coordinator._history
    current = "2026-12-01T10:05:02Z"
    with (
        patch.object(history.store, "async_save", side_effect=OSError),
        patch.object(history._time_store, "async_save", side_effect=OSError),
    ):
        await feed.poll(snapshot(cap_alert, timestamp=current))
        async_fire_time_changed(feed.hass)
        await feed.hass.async_block_till_done()
    assert not history.source_time_storage_healthy
    assert not history.revision_storage_healthy
    await feed.poll(snapshot(cap_alert, timestamp="2026-12-01T10:05:01Z"))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert feed.coordinator.last_update_success
    assert history.source_time_storage_healthy
    assert history.revision_storage_healthy
    assert history.source_time == datetime.fromisoformat(current)
    clocks = await history._time_store.async_load()
    assert datetime.fromisoformat(clocks[history._scope]) == history.source_time
    assert (await history.store.async_load())[history._scope] == history.records
    assert [event.data["reason"] for event in feed.events] == ["new"]
    assert feed.coordinator.health.older_snapshots.rechecks == 0


async def test_clock_correction_checks_other_languages(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """A changed non-selected translation makes an older response ineligible."""
    feed = vma_feed
    other = {**cap_alert["info"][0], "language": "en-US"}
    cap_alert["info"].append(other)
    current = snapshot(cap_alert, timestamp="2026-12-01T10:05:02Z")
    await feed.start(current)
    other["description"] = "Changed translation"
    await feed.poll(snapshot(cap_alert, timestamp="2026-12-01T10:05:01Z"))
    assert feed.coordinator.health.error == "older_snapshot"
    assert feed.coordinator.health.older_snapshots.last_content_changed is True
    await feed.poll(current)
    assert feed.coordinator.last_update_success
    assert not feed.events


async def _reject_then_recover(feed: VmaFeed, stale: dict, current: dict) -> None:
    """With only VMA enabled, wait for a valid baseline without sending events."""
    for response, expected in (
        (stale, ConfigEntryState.SETUP_RETRY),
        (current, ConfigEntryState.LOADED),
    ):
        feed.http.clear_requests()
        feed.http.get(feed.url, json=response)
        await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        assert feed.entry.state is expected
        assert [event.data["reason"] for event in feed.events] == ["new"]
        assert not any(
            state.state == "off"
            for state in feed.hass.states.async_all("binary_sensor")
        )
    assert len(feed.coordinator.data["alerts"]) == 1


@pytest.mark.parametrize("stale_kind", ["empty", "cancel"])
async def test_sr_clock_ahead_does_not_allow_older_clear(
    vma_feed: VmaFeed, cap_alert: dict, freezer, stale_kind: str
) -> None:
    """Preserve the actual source time when SR is two seconds ahead of HA."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot())
    current = snapshot(cap_alert, timestamp="2026-12-01T10:05:02Z")
    await feed.poll(current)
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:05:01Z")
    stale = snapshot(
        *([cancel] if stale_kind == "cancel" else []), timestamp="2026-12-01T10:05:01Z"
    )
    # A corrected local instant for identical content may not lower the boundary.
    await feed.poll(snapshot(cap_alert))
    assert feed.coordinator.last_update_success
    await feed.poll(stale)
    assert feed.coordinator.health.error == "older_snapshot"
    assert feed.coordinator.health.older_snapshots.last_lag_seconds == 1
    assert len(feed.coordinator.data["alerts"]) == 1
    freezer.move_to("2026-12-01T10:06:00Z")
    await feed.poll(current)
    assert feed.coordinator.last_update_success
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await _reject_then_recover(feed, stale, current)
    await feed.poll(snapshot(cancel, timestamp="2026-12-01T10:06:00Z"))
    assert [event.data["reason"] for event in feed.events] == ["new", "canceled"]


@pytest.mark.parametrize("clock_change", ["backwards", "cancel", "expiry"])
async def test_identical_clock_correction_cannot_change_incidents(
    vma_feed: VmaFeed, cap_alert: dict, freezer, clock_change: str
) -> None:
    """Identical CAP records may change meaning as the local clock moves."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot())
    cap_alert["sent"] = "2026-12-01T10:05:00Z"
    records = [cap_alert]
    boundary = "2026-12-01T10:05:01Z"
    if clock_change == "cancel":
        records.append(followup(cap_alert, "Cancel", "closed", boundary))
    elif clock_change == "expiry":
        cap_alert["info"][0]["expires"] = boundary
    current = snapshot(*records, timestamp="2026-12-01T10:05:02Z")
    await feed.poll(current)
    freezer.move_to("2026-12-01T10:04:59Z" if clock_change == "backwards" else boundary)
    await feed.poll(snapshot(*records, timestamp=boundary))
    assert feed.coordinator.health.error == "older_snapshot"
    assert feed.coordinator.health.older_snapshots.last_content_changed is False
    assert [event.data["reason"] for event in feed.events] == ["new"]

    freezer.move_to(current["timestamp"])
    await feed.poll(current)
    assert feed.coordinator.last_update_success
    expected = {
        "backwards": ["new"],
        "cancel": ["new", "canceled"],
        "expiry": ["new", "expired"],
    }
    assert [event.data["reason"] for event in feed.events] == expected[clock_change]


async def test_edit_during_revision_save_cannot_replay_new(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """An option change after delivery must not lose the delivered SR time."""
    feed = vma_feed
    await feed.start(snapshot(timestamp="2026-12-01T10:04:58Z"))
    entry = feed.entry
    manager = feed.hass.config_entries
    history = feed.coordinator._history
    save = history.async_save

    async def save_and_edit() -> None:
        await save()
        manager.async_update_entry(
            entry, options={**entry.options, "severity_min": "Moderate"}
        )

    current = snapshot(cap_alert)
    with (
        patch.object(history, "async_save", save_and_edit),
        patch.object(manager, "async_schedule_reload") as schedule,
    ):
        await feed.poll(current)
        schedule.assert_called_once_with(entry.entry_id)
    assert not feed.coordinator.last_update_success
    await _reject_then_recover(
        feed, snapshot(timestamp="2026-12-01T10:04:59Z"), current
    )
