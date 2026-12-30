"""A future VMA may be seen before the cancellation of just one incident."""

from __future__ import annotations

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.krisinformation.const import DOMAIN

from .cap import VmaFeed, followup, snapshot

_START = "2026-12-02T12:00:00Z"
_END = "2026-12-03T12:00:00Z"


def _assert_active(feed: VmaFeed, *incidents: str) -> None:
    assert feed.coordinator.last_update_success
    registry = er.async_get(feed.hass)
    for domain, suffix, expected in (
        ("sensor", "count", str(len(incidents))),
        ("binary_sensor", "active", "on" if incidents else "off"),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = feed.hass.states.get(entity_id)
        assert state is not None and state.state == expected
        assert sorted(row["incident_id"] for row in state.attributes["alerts"]) == list(
            incidents
        )


def _events(feed: VmaFeed) -> list[tuple[str, str]]:
    return [(e.data["reason"], e.data["incident_id"]) for e in feed.events]


@pytest.mark.parametrize("field", ["effective", "onset"])
@pytest.mark.parametrize(
    "order", ["future-first", "reload", "cancel-first", "together", "reversed"]
)
async def test_future_before_cancel(
    vma_feed: VmaFeed, cap_alert: dict, freezer, field: str, order: str
) -> None:
    """Only B may open after 24 hours, regardless of arrival or feed order."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    shared = {**cap_alert, "incidents": "incident-a incident-b"}
    shared["info"][0].update({field: _START, "expires": _END})
    cancel = followup(shared, "Cancel", "closed", "2026-12-01T10:05:30Z")
    cancel["incidents"] = "incident-a"
    await feed.start(snapshot())
    if order in ("future-first", "reload"):
        await feed.poll(snapshot(shared))
        _assert_active(feed)
        assert not feed.events
        if order == "reload":
            # The replacement has never seen this future revision.
            feed.http.clear_requests()
            feed.http.get(feed.url, json=snapshot())
            assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
            await feed.hass.async_block_till_done()
            _assert_active(feed)

    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    if order == "together":
        await feed.poll(snapshot(shared, cancel, timestamp=now))
    elif order == "reversed":
        await feed.poll(snapshot(cancel, shared, timestamp=now))
    else:
        await feed.poll(snapshot(cancel, timestamp=now))
        if order == "cancel-first":
            await feed.poll(snapshot(shared, timestamp=now))
    _assert_active(feed)
    assert _events(feed) == [("canceled", "incident-a")]

    # Do not let a second sighting refresh the deferred expiry during the gap.
    for now in ("2026-12-02T10:05:59Z", "2026-12-02T10:06:01Z"):
        freezer.move_to(now)
        await feed.poll(snapshot(timestamp=now))
        _assert_active(feed)
    freezer.move_to(_START)
    await feed.poll(snapshot(shared, timestamp=_START))
    _assert_active(feed, "incident-b")
    assert _events(feed) == [("canceled", "incident-a"), ("new", "incident-b")]

    update = followup(shared, "Update", "reopened", _START)
    update["incidents"] = "incident-a"
    await feed.poll(snapshot(shared, update, timestamp=_START))
    _assert_active(feed, "incident-a", "incident-b")
    assert _events(feed) == [
        ("canceled", "incident-a"),
        ("new", "incident-b"),
        ("updated", "incident-a"),
    ]


@pytest.mark.parametrize("field", ["effective", "onset"])
async def test_future_cancel_retains_longest_language_then_prunes(
    vma_feed: VmaFeed, cap_alert: dict, freezer, hass_storage: dict, field: str
) -> None:
    """English may return alone after both the Swedish expiry and 24 hours."""
    feed = vma_feed
    swedish = cap_alert["info"][0]
    swedish.update({field: _START, "expires": "2026-12-02T13:00:00Z"})
    english = {**swedish, "language": "en-US", "expires": _END}
    both = {**cap_alert, "info": [swedish, english]}
    await feed.start(snapshot(both))
    _assert_active(feed)
    cancel = followup(both, "Cancel", "closed", "2026-12-01T10:05:30Z")
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(cancel, timestamp=now))
    _assert_active(feed)

    before = "2026-12-03T11:59:59Z"
    freezer.move_to(before)
    await feed.poll(snapshot({**cap_alert, "info": [english]}, timestamp=before))
    _assert_active(feed)
    assert _events(feed) == [("canceled", "incident-a")]

    freezer.move_to(_END)
    await feed.poll(snapshot(timestamp=_END))
    _assert_active(feed)
    assert _events(feed) == [("canceled", "incident-a")]
    prefix = f"{DOMAIN}.{feed.entry.entry_id}."
    for key, stored in hass_storage.items():
        if key.startswith(prefix):
            assert "incident-a" not in str(stored)
            assert cap_alert["identifier"] not in str(stored)


async def test_deferred_compaction(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict
) -> None:
    """Only later revisions with a longer expiry need another cutoff."""
    shared = {**cap_alert, "incidents": "incident-a incident-b"}
    shared["info"][0].update(
        effective=_START, expires=_END, headline="private test text"
    )
    batch = [
        {**shared, "identifier": f"future-{i}", "sent": f"2026-12-01T10:04:{i:02}Z"}
        for i in range(10)
    ]
    last = followup(batch[-1], "Update", "next", "2026-12-01T10:04:59Z")
    last["info"][0]["expires"] = "2026-12-04T12:00:00Z"
    await vma_feed.start(snapshot(last, *reversed(batch)))
    await vma_feed.poll(snapshot(*batch, last))
    _assert_active(vma_feed)
    key = f"{DOMAIN}.{vma_feed.entry.entry_id}.vma_revisions"
    data = hass_storage[key]["data"]
    rows = [row for group in data.values() for row in group.values()]
    assert sorted(row["id"] for row in rows) == ["future-0", "future-0", "next", "next"]
    assert "private test text" not in str(data)
    assert not vma_feed.events


@pytest.mark.parametrize("start", ["sent", "effective", "onset"])
@pytest.mark.parametrize("reload_before_cancel", [False, True])
async def test_sole_future_update_then_cancel(
    vma_feed: VmaFeed, cap_alert: dict, freezer, start: str, reload_before_cancel: bool
) -> None:
    """Keep both cutoffs without publishing the incomplete response."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot(cap_alert))
    history = feed.coordinator._history
    before = history.records.copy()
    previous_time = history.source_time
    update = followup(cap_alert, "Update", "next", "2026-12-01T10:05:30Z")
    update["incidents"] = "incident-a incident-b"
    info = update["info"][0]
    info["expires"] = _END
    if start == "sent":
        update["sent"] = "2026-12-01T10:06:01Z"
    else:
        info[start] = _START
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(update, timestamp="2026-12-01T10:06:02Z"))
    assert not feed.coordinator.last_update_success
    assert history.records == before and history.source_time == previous_time
    assert sorted(key.split()[0] for key in history.deferred) == [
        "incident-a",
        "incident-b",
    ]
    assert not feed.events

    if reload_before_cancel:
        assert await feed.hass.config_entries.async_unload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        feed.hass.data.pop(f"{DOMAIN}_vma_history")
        feed.http.clear_requests()
        feed.http.get(feed.url, json=snapshot(cap_alert, timestamp=now))
        assert await feed.hass.config_entries.async_setup(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        _assert_active(feed, "incident-a")

    cancel = followup(update, "Cancel", "closed", "2026-12-01T10:06:30Z")
    cancel["incidents"] = "incident-a"
    now = "2026-12-01T10:07:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(cancel, timestamp=now))
    _assert_active(feed)
    assert _events(feed) == [("canceled", "incident-a")]
    for now in ("2026-12-02T10:07:00Z", _START):
        freezer.move_to(now)
        await feed.poll(snapshot(update, timestamp=now))
    _assert_active(feed, "incident-b")
    assert _events(feed) == [("canceled", "incident-a"), ("updated", "incident-b")]
    fresh = followup(update, "Update", "newer", _START)
    fresh["incidents"] = "incident-a"
    await feed.poll(snapshot(fresh, update, timestamp=_START))
    _assert_active(feed, "incident-a", "incident-b")
    assert _events(feed)[-1] == ("updated", "incident-a")


@pytest.mark.parametrize("retained", ["incident-a", "incident-b"])
async def test_shared_future_update_with_one_original(
    vma_feed: VmaFeed, cap_alert: dict, freezer, retained: str
) -> None:
    """A missing original rejects the response for both active incidents."""
    feed = vma_feed
    other = {**cap_alert, "identifier": "message-b", "incidents": "incident-b"}
    await feed.start(snapshot(cap_alert, other))
    _assert_active(feed, "incident-a", "incident-b")
    update = followup(cap_alert, "Update", "next", "2026-12-01T10:06:01Z")
    update["incidents"] = "incident-a incident-b"
    update["references"] += f" {other['sender']},{other['identifier']},{other['sent']}"
    update["info"][0]["expires"] = _END
    freezer.move_to("2026-12-01T10:06:00Z")
    original = cap_alert if retained == "incident-a" else other
    await feed.poll(snapshot(original, update, timestamp="2026-12-01T10:06:02Z"))
    assert not feed.coordinator.last_update_success
    assert not feed.events
    cancel = followup(update, "Cancel", "closed", "2026-12-01T10:06:30Z")
    now = "2026-12-01T10:07:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(cancel, timestamp=now))
    _assert_active(feed)
    freezer.move_to(_START)
    await feed.poll(snapshot(update, timestamp=_START))
    _assert_active(feed)
    assert _events(feed) == [("canceled", "incident-a"), ("canceled", "incident-b")]


@pytest.mark.parametrize("canceled", ["incident-b", "incident-a incident-b"])
async def test_cancel_hidden_shared_replacement(
    vma_feed: VmaFeed, cap_alert: dict, freezer, canceled: str
) -> None:
    """A shared future update cannot revive a canceled, temporarily hidden incident."""
    feed = vma_feed
    other = {**cap_alert, "identifier": "message-b", "incidents": "incident-b"}
    other["info"] = [{**cap_alert["info"][0], "language": "en-US"}]
    await feed.start(snapshot(cap_alert, other))
    _assert_active(feed, "incident-a", "incident-b")
    hidden = {
        **other,
        "info": [
            *other["info"],
            {**cap_alert["info"][0], "effective": "2026-12-01T10:20:00Z"},
        ],
    }
    await feed.poll(snapshot(cap_alert, hidden))
    _assert_active(feed, "incident-a")
    update = followup(cap_alert, "Update", "next", "2026-12-01T10:05:30Z")
    update["incidents"] = "incident-a incident-b"
    update["references"] += f" {other['sender']},{other['identifier']},{other['sent']}"
    update["info"][0].update(effective=_START, expires=_END)
    unrelated = {**update, "identifier": "other", "incidents": "incident-c"}
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(update, unrelated, timestamp=now))
    assert not feed.coordinator.last_update_success
    assert not feed.events
    assert all(
        row["id"] != "other" for row in feed.coordinator._history.deferred.values()
    )

    cancel = followup(update, "Cancel", "closed", "2026-12-01T10:06:30Z")
    cancel["incidents"] = canceled
    now = "2026-12-01T10:07:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot(cancel, timestamp=now))
    _assert_active(feed)
    expected = [("canceled", incident) for incident in canceled.split()]
    assert _events(feed) == expected
    freezer.move_to(_START)
    await feed.poll(snapshot(update, timestamp=_START))
    if canceled == "incident-b":
        _assert_active(feed, "incident-a")
        expected.append(("updated", "incident-a"))
    else:
        _assert_active(feed)
    assert _events(feed) == expected
