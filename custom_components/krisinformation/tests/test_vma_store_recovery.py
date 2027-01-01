"""VMA cancellation boundaries survive a temporary Store outage and reload."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.krisinformation.const import DOMAIN
from custom_components.krisinformation.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .cap import VmaFeed, followup, snapshot


async def _reload_empty(feed: VmaFeed, freezer, timestamp: str) -> None:
    freezer.move_to(timestamp)
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(timestamp=timestamp))
    assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    assert feed.http.call_count == 1


def _assert_canceled(feed: VmaFeed) -> None:
    assert [event.data["reason"] for event in feed.events] == ["canceled"]
    assert feed.coordinator.last_update_success
    registry = er.async_get(feed.hass)
    for domain, suffix, expected in (
        ("sensor", "count", "0"),
        ("binary_sensor", "active", "off"),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id and feed.hass.states.is_state(entity_id, expected)


def _assert_health(report: dict, *, revisions: bool, clock: bool = True) -> None:
    assert report["storage_healthy"] is True
    vma = report["sources"]["vma"]
    assert vma["revision_storage_healthy"] is revisions
    assert vma["source_time_storage_healthy"] is clock


@pytest.mark.parametrize("failure", ["ok", "raise", "drop", "read"])
async def test_cancel_save_reload(
    vma_feed: VmaFeed, cap_alert: dict, freezer, hass_storage: dict, failure: str
) -> None:
    """A later response can still contain the original, already canceled alert."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot(cap_alert))
    key = feed.coordinator._history.store.key
    original = hass_storage[key]
    save = Store.async_save
    load = Store.async_load

    async def write(store: Store, data: dict) -> None:
        if store.key == key:
            if failure == "raise":
                raise PermissionError("Temporary failure")
            if failure == "drop":
                return
        await save(store, data)

    async def read(store: Store):
        if store.key == key and failure == "read":
            raise PermissionError("Temporary failure")
        return await load(store)

    # Keep the outage active through unload and the replacement's first poll.
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:04:00Z")
    with patch.object(Store, "async_save", write):
        await feed.poll(snapshot(cancel))
        _assert_canceled(feed)
        delivered = await async_get_config_entry_diagnostics(feed.hass, feed.entry)
        before_reload = hass_storage[key]
        if failure in ("raise", "drop"):
            assert before_reload is original
        with patch.object(Store, "async_load", read):
            await _reload_empty(feed, freezer, "2026-12-01T10:06:00Z")
            _assert_canceled(feed)
            timestamp = "2026-12-01T10:07:00Z"
            freezer.move_to(timestamp)
            await feed.poll(snapshot(cap_alert, timestamp=timestamp))
            _assert_canceled(feed)
            if failure == "read":
                # Never replace a file whose contents could not be verified.
                assert hass_storage[key] is before_reload
            reloaded = await async_get_config_entry_diagnostics(feed.hass, feed.entry)

    _assert_health(delivered, revisions=failure in ("ok", "read"))
    _assert_health(reloaded, revisions=failure == "ok")
    await _reload_empty(feed, freezer, "2026-12-01T10:08:00Z")
    _assert_canceled(feed)
    restored = await async_get_config_entry_diagnostics(feed.hass, feed.entry)
    _assert_health(restored, revisions=True)
    # Also verify the actual checkpoint, independently of the in-memory copy.
    (group,) = hass_storage[key]["data"].values()
    assert group["incident-a"]["kind"] == "Cancel"
    assert group["incident-a"]["id"] == "closed"
    timestamp = "2026-12-01T10:09:00Z"
    freezer.move_to(timestamp)
    await feed.poll(snapshot(cap_alert, timestamp=timestamp))
    _assert_canceled(feed)


async def test_clock_health_is_independent(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """An unreadable clock affects neither content nor revision diagnostics."""
    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    key = feed.coordinator._history._time_store.key
    load = Store.async_load

    async def read(store: Store):
        if store.key == key:
            raise PermissionError("Temporary failure")
        return await load(store)

    with patch.object(Store, "async_load", read):
        await _reload_empty(feed, freezer, "2026-12-01T10:06:00Z")
        report = await async_get_config_entry_diagnostics(feed.hass, feed.entry)
        _assert_health(report, revisions=True, clock=False)
    await _reload_empty(feed, freezer, "2026-12-01T10:07:00Z")
    report = await async_get_config_entry_diagnostics(feed.hass, feed.entry)
    _assert_health(report, revisions=True)


async def test_failed_writes_do_not_spin_or_delay_new_boundaries(
    vma_feed: VmaFeed, cap_alert: dict, freezer, caplog: pytest.LogCaptureFixture
) -> None:
    """Back off repeated failures, but try a new cancellation immediately."""
    feed = vma_feed
    await feed.start(snapshot())
    history = feed.coordinator._history
    with patch.object(history.store, "async_save", side_effect=OSError) as write:
        for _ in range(4):
            await feed.poll(snapshot(cap_alert))
        assert write.await_count == 2
        freezer.move_to("2026-12-01T10:09:59Z")
        await feed.poll(snapshot(cap_alert))
        assert write.await_count == 2
        freezer.move_to("2026-12-01T10:10:00Z")
        await feed.poll(snapshot(cap_alert))
        assert write.await_count == 3
    assert caplog.text.count("Cannot save VMA revision history") == 1
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:04:00Z")
    await feed.poll(snapshot(cancel))
    assert history.revision_storage_healthy
    assert (await history.store.async_load())[history._scope]["incident-a"][
        "kind"
    ] == "Cancel"
