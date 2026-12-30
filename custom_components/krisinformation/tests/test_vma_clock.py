"""A stale first response must never clear and replay a delivered warning."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState

from .cap import VmaFeed, followup, snapshot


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
