"""A damaged SR snapshot must never end or replay a VMA."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.krisinformation.const import DOMAIN

from .cap import CAP_EVENTS, CAP_TIME, VmaFeed, followup, snapshot


def _assert_states(feed: VmaFeed, count: str, active: str) -> None:
    """Check the two public states used by dashboards and automations."""
    registry = er.async_get(feed.hass)
    for domain, suffix, expected in (
        ("sensor", "count", count),
        ("binary_sensor", "active", active),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = feed.hass.states.get(entity_id)
        assert state is not None and state.state == expected


def _assert_invalid(feed: VmaFeed) -> None:
    """Reject the entire response as a source error without lifecycle events."""
    assert not feed.coordinator.last_update_success
    assert isinstance(feed.coordinator.last_exception, UpdateFailed)
    assert not feed.events
    _assert_states(feed, "unavailable", "unavailable")


async def test_partial_snapshot_recovery(vma_feed: VmaFeed, cap_alert: dict) -> None:
    """A failed poll neither forgets A nor consumes B before its first valid poll."""
    other = {**cap_alert, "incidents": "incident-b", "identifier": "message-b1"}
    await vma_feed.start(snapshot(cap_alert))
    _assert_states(vma_feed, "1", "on")
    previous = deepcopy(vma_feed.coordinator.data["alerts"])

    damaged = snapshot(other, timestamp="2026-12-01T10:06:00Z")
    damaged["alerts"].append(None)
    await vma_feed.poll(damaged)
    _assert_invalid(vma_feed)
    assert vma_feed.coordinator.data["alerts"] == previous

    # The timestamp of the invalid snapshot must not become the high-water mark.
    await vma_feed.poll(snapshot(cap_alert))
    _assert_states(vma_feed, "1", "on")
    assert not vma_feed.events
    await vma_feed.poll(snapshot(cap_alert, other))
    _assert_states(vma_feed, "2", "on")
    assert [(e.event_type, e.data["identifier"]) for e in vma_feed.events] == [
        (CAP_EVENTS[0], "message-b1")
    ]


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param([], id="not-an-object"),
        pytest.param({"alerts": []}, id="missing-timestamp"),
        pytest.param({"alerts": [], "timestamp": 123}, id="numeric-timestamp"),
        pytest.param(snapshot(timestamp="invalid"), id="malformed-timestamp"),
        pytest.param({"timestamp": CAP_TIME}, id="missing-alerts"),
        pytest.param({"timestamp": CAP_TIME, "alerts": None}, id="null-alerts"),
        pytest.param({"timestamp": CAP_TIME, "alerts": {}}, id="object-alerts"),
    ],
)
async def test_invalid_envelope_is_not_an_empty_snapshot(
    vma_feed: VmaFeed, cap_alert: dict, payload: object
) -> None:
    """Only a successful response can replace a previously active snapshot."""
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(payload)
    _assert_invalid(vma_feed)


@pytest.mark.parametrize(
    "field,value",
    [
        ("identifier", "  "),
        ("sender", None),
        ("sent", "not-a-date"),
        ("status", "UnexpectedStatus"),
        ("scope", "UnexpectedScope"),
        ("msgType", "UnexpectedType"),
        ("info", None),
        ("info", {}),
        ("info", [None]),
    ],
)
async def test_invalid_message_invalidates_whole_snapshot(
    vma_feed: VmaFeed, cap_alert: dict, field: str, value: object
) -> None:
    """An incomplete message cannot masquerade as an absent or filtered VMA."""
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot({**cap_alert, field: value}))
    _assert_invalid(vma_feed)


async def test_missing_incidents(vma_feed: VmaFeed, cap_alert: dict) -> None:
    """Losing the SR incident key must not generate a second alert identity."""
    await vma_feed.start(snapshot(cap_alert))
    damaged = snapshot(cap_alert)
    del damaged["alerts"][0]["incidents"]
    await vma_feed.poll(damaged)
    _assert_invalid(vma_feed)


@pytest.mark.parametrize("field", ["effective", "onset", "expires"])
async def test_invalid_time_in_second_language(
    vma_feed: VmaFeed, cap_alert: dict, field: str
) -> None:
    """Validate all language blocks, including one the user does not display."""
    await vma_feed.start(snapshot(cap_alert))
    damaged = snapshot(cap_alert)
    damaged["alerts"][0]["info"].append(
        {**cap_alert["info"][0], "language": "en-US", field: "not-a-date"}
    )
    await vma_feed.poll(damaged)
    _assert_invalid(vma_feed)


async def test_snapshot_time_compares_instants_and_allows_extensions(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """An older empty poll cannot override active alerts even with another offset."""
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(timestamp="2026-12-01T11:04:59+01:00"))
    _assert_invalid(vma_feed)

    same = snapshot(cap_alert, timestamp="2026-12-01T11:05:00+01:00")
    same["alerts"][0]["extension"] = True
    same["alerts"][0]["info"][0]["extension"] = {"new": 1}
    await vma_feed.poll(same)
    _assert_states(vma_feed, "1", "on")
    assert not vma_feed.events

    await vma_feed.poll({**snapshot(timestamp="2026-12-01T10:06:00Z"), "extra": 1})
    assert vma_feed.coordinator.last_update_success
    _assert_states(vma_feed, "0", "off")


@pytest.fixture
def observed_feed(vma_feed: VmaFeed) -> VmaFeed:
    """Include unconfirmed endings and translations in the replay checks."""
    vma_feed.listen(
        "krisinformation_missing_alert",
        "krisinformation_expired_alert",
        "krisinformation_translated_alert",
    )
    return vma_feed


async def test_repeated_old_response_across_expiry(
    observed_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """Identical older records cannot silently keep an expired warning available."""
    feed = observed_feed
    await feed.start(snapshot(cap_alert))
    stale = snapshot(cap_alert, timestamp="2026-12-01T10:04:59Z")
    await feed.poll(stale)
    _assert_invalid(feed)
    expiry = cap_alert["info"][0]["expires"]
    freezer.move_to(expiry)
    await feed.poll(stale)
    _assert_invalid(feed)
    assert len(feed.coordinator.data["alerts"]) == 1
    current = snapshot(cap_alert, timestamp=expiry)
    await feed.poll(current)
    await feed.poll(current)
    _assert_states(feed, "0", "off")
    (event,) = feed.events
    assert event.event_type == "krisinformation_expired_alert"
    assert event.data["confirmed"] is False


async def test_malformed_old_snapshot_is_not_classed_as_clock_lag(
    observed_feed: VmaFeed, cap_alert: dict
) -> None:
    """Measure timestamp lag only for complete CAP records."""
    await observed_feed.start(snapshot(cap_alert))
    stale = snapshot(cap_alert, timestamp="2026-12-01T10:04:59Z")
    del stale["alerts"][0]["sent"]
    await observed_feed.poll(stale)
    _assert_invalid(observed_feed)
    assert observed_feed.coordinator.health.error == "invalid_response"


@pytest.mark.parametrize(
    "conflict", ["description", "cancel", "same-language", "severity", "expires"]
)
@pytest.mark.parametrize("reverse", [False, True], ids=["original-first", "copy-first"])
async def test_conflicting_duplicates_reject_whole_snapshot(
    observed_feed: VmaFeed, cap_alert: dict, conflict: str, reverse: bool
) -> None:
    """Neither CAP record order nor info order may decide what users see."""
    feed = observed_feed
    await feed.start(snapshot(cap_alert))
    previous = deepcopy(feed.coordinator.data["alerts"])
    duplicate = deepcopy(cap_alert)
    if conflict == "cancel":
        duplicate.update(msgType="Cancel", info=None)
    elif conflict == "severity":
        duplicate["info"][0]["severity"] = "Minor"
    elif conflict == "expires":
        duplicate["info"][0]["expires"] = "2026-12-01T10:04:00Z"
    else:
        duplicate["info"][0]["description"] = "Motstridig information."
    pair = [duplicate, cap_alert] if reverse else [cap_alert, duplicate]
    if conflict == "same-language":
        pair = [{**cap_alert, "info": [message["info"][0] for message in pair]}]
    other = {**cap_alert, "incidents": "incident-b", "identifier": "message-b1"}
    await feed.poll(snapshot(other, *pair))
    _assert_invalid(feed)
    assert feed.coordinator.data["alerts"] == previous

    await feed.poll(snapshot(cap_alert))
    _assert_states(feed, "1", "on")
    assert feed.coordinator.data["alerts"] == previous
    assert not feed.events


async def test_duplicate_extensions_do_not_conflict(
    observed_feed: VmaFeed, cap_alert: dict
) -> None:
    """Unrecognised provider metadata does not change a public revision."""
    feed = observed_feed
    await feed.start(snapshot(cap_alert))
    extended = deepcopy(cap_alert)
    extended["extension"] = True
    extended["info"][0]["extension"] = {"new": 1}
    for pair in ((cap_alert, extended), (extended, cap_alert)):
        await feed.poll(snapshot(*pair))
        _assert_states(feed, "1", "on")
        assert not feed.events


async def test_future_snapshot_cannot_advance_clock_past_now(
    observed_feed: VmaFeed, cap_alert: dict
) -> None:
    """Reject more than a minute of skew and recover at the real source time."""
    feed = observed_feed
    await feed.start(snapshot(cap_alert))
    previous = deepcopy(feed.coordinator.data["alerts"])
    await feed.poll(snapshot(timestamp="2026-12-01T11:06:00.001+01:00"))
    _assert_invalid(feed)
    assert feed.coordinator.data["alerts"] == previous

    for timestamp in ("2026-12-01T11:06:00+01:00", CAP_TIME):
        await feed.poll(snapshot(cap_alert, timestamp=timestamp))
        _assert_states(feed, "1", "on")
        assert feed.coordinator.data["alerts"] == previous
        assert not feed.events


async def test_two_days_of_vma_transitions(
    observed_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """Replay 12 incidents with clock regressions and post-cancel replays."""
    feed = observed_feed
    start = datetime.fromisoformat(CAP_TIME)
    await feed.start(snapshot())
    for block in range(12):
        origin = start + timedelta(hours=4 * block, minutes=1)
        alert = deepcopy(cap_alert)
        alert.update(
            incidents=f"i-{block}", identifier=f"first-{block}", sent=origin.isoformat()
        )
        alert["info"][0]["expires"] = (origin + timedelta(hours=3)).isoformat()
        update = followup(
            alert,
            "Update",
            f"next-{block}",
            (origin + timedelta(minutes=16)).isoformat(),
        )
        cancel = followup(
            update,
            "Cancel",
            f"last-{block}",
            (origin + timedelta(minutes=100)).isoformat(),
        )
        for minute in range(240):
            now = origin + timedelta(minutes=minute)
            freezer.move_to(now)
            if minute < 16:
                records = [alert]
            elif minute < 100:
                records = [update]
            elif minute < 103:
                records = [cancel]
            elif minute < 112:
                records = [alert]  # Older revision in a new snapshot.
            else:
                records = []
            stale = minute in {6, 7, 28, 58, 101, 178}
            if minute in {28, 58}:
                records = []
            timestamp = now - timedelta(minutes=4) if stale else now
            await feed.poll(snapshot(*records, timestamp=timestamp.isoformat()))
            if stale:
                assert feed.coordinator.health.error == "older_snapshot"
                _assert_states(feed, "unavailable", "unavailable")
            elif minute < 100:
                _assert_states(feed, "1", "on")
                (current,) = feed.coordinator.data["alerts"]
                assert current["identifier"] == records[0]["identifier"]
            else:
                _assert_states(feed, "0", "off")

    stats = feed.coordinator.health.older_snapshots
    assert (stats.total, stats.longest, stats.consecutive, stats.different) == (
        72,
        2,
        0,
        24,
    )
    assert Counter(e.data["reason"] for e in feed.events) == {
        "new": 12,
        "updated": 12,
        "canceled": 12,
    }
    assert (
        len(
            {
                (e.data["incident_id"], e.data["revision"], e.data["reason"])
                for e in feed.events
            }
        )
        == 36
    )
    # Only the last day's six revision boundaries should remain.
    assert len(feed.coordinator._history.records) == 6


@pytest.mark.parametrize("reload_entry", [False, True])
async def test_cancel_before_longer_message(
    vma_feed: VmaFeed, cap_alert: dict, freezer, reload_entry: bool
) -> None:
    """Seeing a superseded alert later extends protection through its expiry."""
    feed = vma_feed
    start = datetime.fromisoformat(CAP_TIME)
    cap_alert["info"][0]["expires"] = (start + timedelta(hours=49)).isoformat()
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    await feed.start(snapshot(cancel))
    _assert_states(feed, "0", "off")
    for minute in (1, 1439, 1440, 1441):
        now = start + timedelta(minutes=minute)
        freezer.move_to(now)
        await feed.poll(snapshot(cap_alert, timestamp=now.isoformat()))
        _assert_states(feed, "0", "off")
        assert not feed.events
        if reload_entry and minute == 1:
            feed.http.clear_requests()
            feed.http.get(feed.url, json=snapshot(timestamp=now.isoformat()))
            assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
            await feed.hass.async_block_till_done()
            _assert_states(feed, "0", "off")
    later = followup(cap_alert, "Update", "new", now.isoformat())
    await feed.poll(snapshot(later, timestamp=now.isoformat()))
    _assert_states(feed, "1", "on")
    assert [event.data["reason"] for event in feed.events] == ["updated"]
