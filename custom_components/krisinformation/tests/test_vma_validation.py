"""A damaged SR snapshot must never end or replay a VMA."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.krisinformation.const import DOMAIN, TEST_BASE_URL
from custom_components.krisinformation.revision_history import RevisionHistory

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


@pytest.mark.parametrize("language", ["sv-SE", "en-US"])
@pytest.mark.parametrize("explicit_start", [False, True])
async def test_inverted_validity_preserves_original_revision(
    vma_feed: VmaFeed, cap_alert: dict, language: str, explicit_start: bool
) -> None:
    """A bad Update cannot expire A, consume B or advance the SR clock."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot(cap_alert))
    history = feed.coordinator._history
    before = deepcopy(history.records)
    other = {**cap_alert, "identifier": "message-b", "incidents": "incident-b"}
    update = followup(cap_alert, "Update", "revised", "2026-12-01T10:02:00Z")
    bad = {
        **update["info"][0],
        "language": language,
        "expires": "2026-12-01T11:01:00+01:00",
    }
    if explicit_start:
        bad["expires"] = "2026-12-01T11:03:00+01:00"
        bad["effective"] = "2026-12-01T10:04:00Z"
    if language == "sv-SE":
        update["info"] = [bad]
    else:
        update["info"].append(bad)
    await feed.poll(
        snapshot(cap_alert, update, other, timestamp="2026-12-01T10:05:01Z")
    )
    _assert_invalid(feed)
    assert history.records == before
    assert history.source_time == datetime.fromisoformat(CAP_TIME)
    assert (await history.store.async_load())[history._scope] == before
    await feed.poll(snapshot(cap_alert))
    _assert_states(feed, "1", "on")
    assert not feed.events
    await feed.poll(snapshot(cap_alert, other))
    _assert_states(feed, "2", "on")
    assert [(e.data["incident_id"], e.data["reason"]) for e in feed.events] == [
        ("incident-b", "new")
    ]


@pytest.mark.parametrize(
    ("expires", "count", "active"),
    [("2026-12-01T10:04:00Z", "0", "off"), ("2026-12-01T10:06:00Z", "1", "on")],
)
async def test_validity_uses_offsets_and_exclusive_expiry(
    vma_feed: VmaFeed, cap_alert: dict, expires: str, count: str, active: str
) -> None:
    """A forecast onset can be later than an otherwise valid information period."""
    cap_alert["info"][0].update(
        effective="2026-12-01T11:04:00+01:00",
        onset="2026-12-01T10:07:00Z",
        expires=expires,
    )
    await vma_feed.start(snapshot(cap_alert))
    _assert_states(vma_feed, count, active)


@pytest.mark.parametrize("effective", [None, "2026-12-01T09:59:00Z"])
async def test_historical_period_can_end_at_sent(
    vma_feed: VmaFeed, cap_alert: dict, effective: str | None
) -> None:
    """An explicit earlier start or a zero duration is valid but no longer active."""
    cap_alert["info"][0].update(effective=effective, expires="2026-12-01T10:00:00Z")
    await vma_feed.start(snapshot(cap_alert))
    _assert_states(vma_feed, "0", "off")


@pytest.mark.parametrize("kind", ["Update", "Cancel"])
@pytest.mark.parametrize("original", [False, True])
async def test_future_replacement_never_means_missing(
    vma_feed: VmaFeed, cap_alert: dict, freezer, kind: str, original: bool
) -> None:
    """SR is two seconds ahead and the replacement is still one second away."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot(cap_alert))
    replacement = followup(cap_alert, kind, "later", "2026-12-01T10:05:01Z")
    items = [replacement, cap_alert] if original else [replacement]
    await feed.poll(snapshot(*items, timestamp="2026-12-01T10:05:02Z"))
    if original:
        _assert_states(feed, "1", "on")
    else:
        _assert_invalid(feed)
        assert feed.coordinator._history.source_time == datetime.fromisoformat(CAP_TIME)
    assert feed.coordinator.data["alerts"][0]["identifier"] == cap_alert["identifier"]
    assert not feed.events
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    for _ in range(2):
        await feed.poll(snapshot(replacement, timestamp=now))
    if kind == "Update":
        _assert_states(feed, "1", "on")
        expected = "updated"
    else:
        _assert_states(feed, "0", "off")
        expected = "canceled"
    assert [event.data["reason"] for event in feed.events] == [expected]


@pytest.mark.parametrize("field", ["sent", "effective", "onset"])
async def test_sole_future_update_protects_only_the_prior_incident(
    vma_feed: VmaFeed, cap_alert: dict, field: str
) -> None:
    """No early action or false gap, even if a different warning is present."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert")
    other = {**cap_alert, "identifier": "message-b", "incidents": "incident-b"}
    update = followup(cap_alert, "Update", "later", "2026-12-01T10:04:00Z")
    target = update if field == "sent" else update["info"][0]
    target[field] = "2026-12-01T10:05:01Z"
    await feed.start(snapshot(other, update))
    _assert_states(feed, "1", "on")
    await feed.poll(snapshot(other, cap_alert))
    _assert_states(feed, "2", "on")
    assert [event.data["reason"] for event in feed.events] == ["new"]
    feed.events.clear()
    await feed.poll(snapshot(other, update, timestamp="2026-12-01T10:05:02Z"))
    _assert_invalid(feed)
    await feed.poll(snapshot(other))
    _assert_states(feed, "1", "on")
    assert [event.data["reason"] for event in feed.events] == ["missing"]
    await feed.poll(snapshot(other, update))
    _assert_states(feed, "1", "on")
    assert len(feed.events) == 1


async def test_reload_during_future_cancel(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """An unexpired checkpoint protects a reload without restoring sensor data."""
    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:05:01Z")
    response = snapshot(cancel, timestamp="2026-12-01T10:05:02Z")
    feed.http.clear_requests()
    feed.http.get(feed.url, json=response)
    await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    assert feed.entry.state is ConfigEntryState.SETUP_RETRY
    freezer.move_to(response["timestamp"])
    assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    _assert_states(feed, "0", "off")
    assert not feed.events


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


async def test_older_empty_on_entry_reload(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """The latest accepted time survives failed setup, clock skew and reloads."""
    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    _assert_states(feed, "1", "on")
    # Advance only the source time so a checkpoint based on content alone
    # cannot protect against the following one-second regression.
    current = datetime.fromisoformat(CAP_TIME) + timedelta(minutes=4)
    freezer.move_to(current)
    await feed.poll(snapshot(cap_alert, timestamp=current.isoformat()))
    older = snapshot(timestamp=(current - timedelta(seconds=1)).isoformat())
    await feed.poll(older)
    _assert_invalid(feed)
    for now in (current, current - timedelta(seconds=1), current + timedelta(days=2)):
        freezer.move_to(now)
        feed.http.clear_requests()
        feed.http.get(feed.url, json=older)
        await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        assert feed.entry.state is ConfigEntryState.SETUP_RETRY
        assert not feed.events
        assert not any(
            state.state == "off"
            for state in feed.hass.states.async_all("binary_sensor")
        )
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(timestamp=current.isoformat()))
    assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    _assert_states(feed, "0", "off")
    assert not feed.events


async def test_source_time_scope_and_removal(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict
) -> None:
    """Keep independent clocks across edits and remove them with the entry."""
    feed = vma_feed
    entry = feed.entry
    manager = feed.hass.config_entries
    key = f"{DOMAIN}.{entry.entry_id}.vma_source_times"
    await feed.start(snapshot(cap_alert))
    for area, environment, expected in (
        ("Stockholm", "test", True),
        ("Hela Sverige", "production", True),
        ("Stockholm", "production", False),
    ):
        assert await manager.async_unload(entry.entry_id)
        manager.async_update_entry(
            entry,
            data={**entry.data, "municipality": area},
            options={**entry.options, "api_environment": environment},
        )
        feed.http.clear_requests()
        feed.http.get(
            TEST_BASE_URL if environment == "test" else feed.url,
            json=snapshot(timestamp="2026-12-01T10:04:59Z"),
        )
        assert await manager.async_setup(entry.entry_id) is expected
        await feed.hass.async_block_till_done()
        if expected:
            _assert_states(feed, "0", "off")
        else:
            assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not feed.events
    stored = hass_storage[key]["data"]
    assert len(stored) == 3
    assert all(len(scope) == 64 for scope in stored)
    assert {datetime.fromisoformat(v) for v in stored.values()} == {
        datetime.fromisoformat(CAP_TIME),
        datetime.fromisoformat("2026-12-01T10:04:59Z"),
    }
    other = RevisionHistory(feed.hass, "other", "production", "Stockholm")
    await other.async_load()
    assert other.source_time is None
    await manager.async_remove(entry.entry_id)
    await feed.hass.async_block_till_done()
    assert key not in hass_storage
    removed = RevisionHistory(feed.hass, entry.entry_id, "production", "Stockholm")
    await removed.async_load()
    assert removed.source_time is None


@pytest.mark.parametrize(
    "denied",
    [
        (),
        ("vma_source_times",),
        ("vma_revisions",),
        ("content_events",),
        ("vma_source_times", "vma_revisions"),
    ],
)
async def test_entry_removes_histories_independently(
    vma_feed: VmaFeed,
    cap_alert: dict,
    hass_storage: dict,
    monkeypatch,
    caplog,
    freezer,
    denied: tuple[str, ...],
) -> None:
    """Attempt each file once even if another removal fails during entry deletion."""
    feed = vma_feed
    entry_id = feed.entry.entry_id
    prefix = f"{DOMAIN}.{entry_id}."
    warnings = {
        "vma_source_times": "Cannot remove VMA source times",
        "vma_revisions": "Cannot remove VMA revision history",
        "content_events": "Cannot remove content history",
    }
    await feed.start(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert all(prefix + name in hass_storage for name in warnings)
    other = f"{DOMAIN}.other.vma_revisions"
    untouched = hass_storage[other] = deepcopy(hass_storage[prefix + "vma_revisions"])
    # Leave an hourly checkpoint pending when Home Assistant unloads the entry.
    now = datetime.fromisoformat(CAP_TIME) + timedelta(minutes=1)
    freezer.move_to(now)
    await feed.poll(snapshot(cap_alert, timestamp=now.isoformat()))
    original = Store.async_remove
    attempts = []

    async def remove(store: Store) -> None:
        if store.key.startswith(prefix):
            name = store.key.removeprefix(prefix)
            attempts.append(name)
            if name in denied:
                raise PermissionError("private storage path")
        await original(store)

    monkeypatch.setattr(Store, "async_remove", remove)
    await feed.hass.config_entries.async_remove(entry_id)
    await feed.hass.async_block_till_done()
    freezer.move_to(now + timedelta(hours=2))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert feed.hass.config_entries.async_get_entry(entry_id) is None
    assert Counter(attempts) == Counter(warnings.keys())
    assert {name for name in warnings if prefix + name in hass_storage} == set(denied)
    assert hass_storage[other] is untouched
    assert not feed.events
    assert "private storage path" not in caplog.text
    for name, message in warnings.items():
        assert caplog.messages.count(message) == int(name in denied)


async def test_permanent_removal_after_failed_unload(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict, monkeypatch, freezer
) -> None:
    """A pending checkpoint must not recreate data after a failed platform unload."""
    feed = vma_feed
    entry_id = feed.entry.entry_id
    prefix = f"{DOMAIN}.{entry_id}."
    await feed.start(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert prefix + "vma_source_times" in hass_storage
    now = datetime.fromisoformat(CAP_TIME) + timedelta(minutes=1)
    freezer.move_to(now)
    await feed.poll(snapshot(cap_alert, timestamp=now.isoformat()))
    manager = feed.hass.config_entries
    unload = manager.async_unload_platforms

    async def fail_unload(entry, platforms):
        await unload(entry, platforms)
        raise RuntimeError("Simulated platform unload failure")

    monkeypatch.setattr(manager, "async_unload_platforms", fail_unload)
    runtime = feed.entry.runtime_data
    result = await manager.async_remove(entry_id)
    await feed.hass.async_block_till_done()
    assert result["require_restart"]
    assert manager.async_get_entry(entry_id) is None
    assert not any(key.startswith(prefix) for key in hass_storage)
    feed.http.clear_requests()
    for source in (
        runtime.vma_coordinator,
        runtime.news_coordinator,
        runtime.notices_coordinator,
    ):
        await source.async_refresh()
        assert not source.last_update_success
    assert feed.http.call_count == 0
    freezer.move_to(now + timedelta(hours=2))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert not any(key.startswith(prefix) for key in hass_storage)
    assert not feed.events


async def test_source_time_coalesces_unchanged_polls(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict, freezer
) -> None:
    """Save new content promptly, coalesce time-only changes and flush on unload."""
    feed = vma_feed
    key = f"{DOMAIN}.{feed.entry.entry_id}.vma_source_times"
    await feed.start(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    initial = hass_storage[key]
    start = datetime.fromisoformat(CAP_TIME)
    for minute in range(1, 11):
        now = start + timedelta(minutes=minute)
        freezer.move_to(now)
        await feed.poll(snapshot(cap_alert, timestamp=now.isoformat()))
        assert hass_storage[key] is initial
    await feed.poll(snapshot(timestamp=now.isoformat()))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    # The pending clock also needs flushing on a transition to a genuinely
    # empty feed, even if the latest source time did not advance again.
    assert list(hass_storage[key]["data"].values()) == [now.isoformat()]
    now += timedelta(minutes=1)
    freezer.move_to(now)
    await feed.poll(snapshot(timestamp=now.isoformat()))
    assert await feed.hass.config_entries.async_unload(feed.entry.entry_id)
    assert list(hass_storage[key]["data"].values()) == [now.isoformat()]


async def test_source_time_hourly_checkpoint(
    vma_feed: VmaFeed, freezer, hass_storage: dict
) -> None:
    """Regular polls cannot indefinitely postpone the next durable checkpoint."""
    hass = vma_feed.hass
    key = f"{DOMAIN}.clock.vma_source_times"
    history = RevisionHistory(hass, "clock", "production", "Stockholm")
    await history.async_load()
    start = datetime.fromisoformat(CAP_TIME)
    freezer.move_to(start)
    for minute in range(60):
        now = start + timedelta(minutes=minute)
        freezer.move_to(now)
        history.remember_time(now, content_changed=False)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert key not in hass_storage
    freezer.move_to(start + timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert list(hass_storage[key]["data"].values()) == [now.isoformat()]
    await history.async_close()


@pytest.mark.parametrize("bad_time", ["unreadable", "2099-12-01T10:05:00Z"])
async def test_unreadable_source_time_preserved(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict, bad_time: str
) -> None:
    """An unreadable checkpoint is untouched while reloads use in-memory times."""
    feed = vma_feed
    key = f"{DOMAIN}.{feed.entry.entry_id}.vma_source_times"
    scope = RevisionHistory(
        feed.hass, feed.entry.entry_id, "production", "Stockholm"
    )._scope
    original = {"version": 1, "data": {scope: bad_time}}
    hass_storage[key] = deepcopy(original)
    await feed.start(snapshot(cap_alert))
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(timestamp="2026-12-01T10:04:59Z"))
    await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    assert feed.entry.state is ConfigEntryState.SETUP_RETRY
    assert hass_storage[key] == original
    assert not feed.events


async def test_source_time_retries_silent_write_error(
    vma_feed: VmaFeed, cap_alert: dict, hass_storage: dict, monkeypatch
) -> None:
    """Recover a missing disk checkpoint when the next valid time is unchanged."""
    from homeassistant.helpers import storage
    from homeassistant.util.file import WriteError

    feed = vma_feed
    key = f"{DOMAIN}.{feed.entry.entry_id}.vma_source_times"
    original = storage._FileStoreIO.async_write
    failed = []

    async def once(io, mode, json_data):
        if io._key == key and not failed:
            failed.append(key)
            raise WriteError("simulated temporary failure")
        await original(io, mode, json_data)

    monkeypatch.setattr(storage._FileStoreIO, "async_write", once)
    await feed.start(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert failed == [key] and key not in hass_storage
    await feed.poll(snapshot(timestamp="2026-12-01T10:04:59Z"))
    _assert_invalid(feed)
    assert key not in hass_storage
    await feed.poll(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert not feed.events and feed.coordinator.last_update_success
    _assert_states(feed, "1", "on")
    saved = hass_storage[key]
    assert list(saved["data"].values()) == [
        datetime.fromisoformat(CAP_TIME).isoformat()
    ]
    await feed.poll(snapshot(cap_alert))
    async_fire_time_changed(feed.hass)
    await feed.hass.async_block_till_done()
    assert hass_storage[key] is saved


async def test_source_time_repeated_failures_are_bounded(
    vma_feed: VmaFeed, freezer, hass_storage: dict, monkeypatch, caplog
) -> None:
    """A persistent error should not cause a write or warning per response."""
    hass = vma_feed.hass
    start = datetime.fromisoformat(CAP_TIME)
    freezer.move_to(start)
    history = RevisionHistory(hass, "failures", "test", "Stockholm")
    await history.async_load()
    attempts = []
    original = history._time_store.async_save

    async def fail_twice(data):
        attempts.append(data)
        if len(attempts) <= 2:
            raise OSError("private filesystem failure")
        await original(data)

    monkeypatch.setattr(history._time_store, "async_save", fail_twice)
    for minute in range(8):
        now = start + timedelta(minutes=minute)
        freezer.move_to(now)
        history.remember_time(now, content_changed=True)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert len(attempts) == (1 if minute == 0 else 2 if minute < 7 else 3)
    saved = hass_storage[f"{DOMAIN}.failures.vma_source_times"]
    assert list(saved["data"].values()) == [now.isoformat()]
    assert caplog.text.count("Cannot save VMA source times") == 1
    assert "private filesystem failure" not in caplog.text
    await history.async_close()
    assert len(attempts) == 3


async def test_source_time_final_write_flushes_pending_clock(
    vma_feed: VmaFeed, hass_storage: dict, freezer
) -> None:
    """HA can shut down without explicitly unloading the integration."""
    hass = vma_feed.hass
    start = datetime.fromisoformat(CAP_TIME)
    freezer.move_to(start)
    key = f"{DOMAIN}.shutdown.vma_source_times"
    history = RevisionHistory(hass, "shutdown", "test", "Stockholm")
    await history.async_load()
    history.remember_time(start, content_changed=False)
    assert key not in hass_storage
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    saved = hass_storage[key]
    assert list(saved["data"].values()) == [start.isoformat()]
    await history.async_close()
    async_fire_time_changed(hass, start + timedelta(hours=2))
    await hass.async_block_till_done()
    assert hass_storage[key] is saved


@pytest.mark.parametrize("reload_entry", [False, True])
@pytest.mark.parametrize("start_field", ["effective", "onset"])
async def test_canceled_future_alert_stays_closed(
    vma_feed: VmaFeed, cap_alert: dict, freezer, reload_entry: bool, start_field: str
) -> None:
    """A later start cannot undo a cancellation after the default retention."""
    feed = vma_feed
    info = cap_alert["info"][0]
    info[start_field] = "2026-12-02T11:00:00Z"
    info["expires"] = "2026-12-03T11:00:00Z"
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    await feed.start(snapshot(cancel))
    _assert_states(feed, "0", "off")
    freezer.move_to("2026-12-01T10:06:00Z")
    await feed.poll(snapshot(cap_alert, timestamp="2026-12-01T10:06:00Z"))
    _assert_states(feed, "0", "off")
    if reload_entry:
        feed.http.clear_requests()
        feed.http.get(feed.url, json=snapshot(timestamp="2026-12-01T10:06:00Z"))
        assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        _assert_states(feed, "0", "off")
    for now in ("2026-12-02T10:05:00Z", "2026-12-02T11:00:00Z", "2026-12-02T11:01:00Z"):
        freezer.move_to(now)
        await feed.poll(snapshot(cap_alert, timestamp=now))
        assert not feed.events
        _assert_states(feed, "0", "off")
    freezer.move_to(info["expires"])
    await feed.poll(snapshot(timestamp=info["expires"]))
    assert not feed.coordinator._history.records
    assert not feed.events


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("scheduled", [False, True])
async def test_cancellation_survives_language_switch(
    vma_feed: VmaFeed, cap_alert: dict, freezer, split: bool, scheduled: bool
) -> None:
    """A later expiry in another language protects an already closed incident."""
    feed = vma_feed
    swedish = cap_alert["info"][0]
    if scheduled:
        swedish.update(onset="2026-12-01T10:30:00Z")
    english = {
        **swedish,
        "language": "en-US",
        "expires": "2026-12-03T12:00:00+01:00",
    }
    if split:
        messages = [{**cap_alert, "info": [english]}, cap_alert]
    else:
        messages = [{**cap_alert, "info": [swedish, english]}]
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    await feed.start(snapshot(cancel))
    freezer.move_to("2026-12-01T10:06:00Z")
    await feed.poll(snapshot(*messages, timestamp="2026-12-01T10:06:00Z"))
    _assert_states(feed, "0", "off")
    freezer.move_to("2026-12-01T10:07:00Z")
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(timestamp="2026-12-01T10:07:00Z"))
    feed.hass.config_entries.async_update_entry(
        feed.entry, options={**feed.entry.options, "language": "en-US"}
    )
    await feed.hass.async_block_till_done()
    assert feed.coordinator.options["language"] == "en-US"
    _assert_states(feed, "0", "off")
    for now in ("2026-12-02T11:01:00Z", "2026-12-03T10:59:59Z"):
        freezer.move_to(now)
        await feed.poll(snapshot(*messages, timestamp=now))
        assert not feed.events
        _assert_states(feed, "0", "off")
    freezer.move_to("2026-12-03T11:00:00Z")
    await feed.poll(snapshot(timestamp="2026-12-03T11:00:00Z"))
    assert not feed.coordinator._history.records
    assert not feed.events
