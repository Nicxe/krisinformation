"""Verify that sensors and automations agree on the active SR incidents."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import DOMAIN

from .cap import CAP_EVENTS, VmaFeed, followup, snapshot

NEW, UPDATED, CANCELED = CAP_EVENTS


def _assert_active(feed: VmaFeed, *messages: dict) -> None:
    """Compare both public state values and the messages behind both lists."""
    assert feed.coordinator.last_update_success
    registry = er.async_get(feed.hass)
    expected = sorted(message["identifier"] for message in messages)
    for domain, suffix, value in (
        ("sensor", "count", str(len(expected))),
        ("binary_sensor", "active", "on" if expected else "off"),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = feed.hass.states.get(entity_id)
        assert state is not None and state.state == value
        assert sorted(a["identifier"] for a in state.attributes["alerts"]) == expected


def _events(feed: VmaFeed) -> list[tuple[str, str]]:
    return [(e.event_type, e.data["identifier"]) for e in feed.events]


@pytest.mark.parametrize(
    "fixture", ["mock_config_entry", "mock_config_entry_include_updates"]
)
async def test_two_incident_lifecycles(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    request: pytest.FixtureRequest,
    fixture: str,
    cap_alert: dict,
) -> None:
    """Both saved option values must produce counts 0, 1, 1, 2, 2, 1, 0."""
    feed = VmaFeed(hass, aioclient_mock, request.getfixturevalue(fixture))
    a = cap_alert
    b = {**a, "identifier": "message-b1", "incidents": "incident-b"}
    ua = followup(a, "Update", "message-a2", "2026-12-01T10:01:00Z")
    ub = followup(b, "Update", "message-b2", "2026-12-01T10:02:00Z")
    ca = followup(ua, "Cancel", "message-a3", "2026-12-01T10:03:00Z")
    cb = followup(ub, "Cancel", "message-b3", "2026-12-01T10:04:00Z")

    await feed.start(snapshot())
    _assert_active(feed)
    for records, active, event_type, message in (
        ((a,), (a,), NEW, a),
        ((ua, a), (ua,), UPDATED, ua),
        ((b, a, ua), (ua, b), NEW, b),
        ((ub, ua, b), (ua, ub), UPDATED, ub),
        ((ca, ua, ub), (ub,), CANCELED, ca),
        ((cb, ub, ca), (), CANCELED, cb),
    ):
        await feed.poll(snapshot(*records))
        _assert_active(feed, *active)
        assert _events(feed) == [(event_type, message["identifier"])]
        feed.events.clear()

    await feed.poll(snapshot(ca, cb))
    await feed.poll(snapshot())
    _assert_active(feed)
    assert not feed.events


async def test_update_only_at_start_and_during_poll(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """The referenced original does not have to be in the first available feed."""
    update = followup(cap_alert, "Update", "message-a2", "2026-12-01T10:02:00Z")
    await vma_feed.start(snapshot(update))
    _assert_active(vma_feed, update)
    b = {**cap_alert, "identifier": "message-b1", "incidents": "incident-b"}
    other_update = followup(b, "Update", "message-b2", "2026-12-01T10:03:00Z")
    await vma_feed.poll(snapshot(update, other_update))
    _assert_active(vma_feed, update, other_update)
    assert [event.data["identifier"] for event in vma_feed.events] == ["message-b2"]


async def test_duplicate_reordered_revisions_do_not_replay(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """A later revision wins even when it sorts before the previous message ID."""
    first = followup(cap_alert, "Update", "rev-z", "2026-12-01T10:01:00Z")
    last = followup(first, "Update", "rev-a", "2026-12-01T10:02:00Z")
    await vma_feed.start(snapshot(cap_alert))
    for records in (
        (last, first, last, cap_alert),
        (cap_alert, last, first, first),
        (first, cap_alert, last),
    ):
        await vma_feed.poll(snapshot(*records))
        _assert_active(vma_feed, last)
    assert _events(vma_feed) == [(UPDATED, "rev-a")]


async def test_shared_message_can_be_canceled_for_one_incident(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """The same CAP identifier can supply the current text for two incidents."""
    shared = {**cap_alert, "incidents": "incident-a incident-b"}
    await vma_feed.start(snapshot(shared))
    _assert_active(vma_feed, shared, shared)
    cancel = followup(shared, "Cancel", "cancel-a", "2026-12-01T10:01:00Z")
    cancel["incidents"] = "incident-a"
    await vma_feed.poll(snapshot(cancel, shared))
    _assert_active(vma_feed, shared)
    assert _events(vma_feed) == [(CANCELED, "cancel-a")]
    assert vma_feed.events[0].data["incident_id"] == "incident-a"

    # B can keep the shared original in the feed after SR drops A's Cancel.
    for records in ((shared,), (shared, cancel)):
        await vma_feed.poll(snapshot(*records))
        _assert_active(vma_feed, shared)
        (remaining,) = vma_feed.coordinator.data["alerts"]
        assert remaining["incident_id"] == "incident-b"
        assert _events(vma_feed) == [(CANCELED, "cancel-a")]


@pytest.mark.parametrize("reload_entry", [False, True])
async def test_cancellation_survives_empty_feed_and_replay(
    vma_feed: VmaFeed, cap_alert: dict, reload_entry: bool
) -> None:
    """Keep the cancellation even if neither message remains in the next poll."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    await feed.start(snapshot(cap_alert))
    await feed.poll(snapshot(cancel))
    _assert_active(feed)
    await feed.poll(snapshot())
    _assert_active(feed)
    assert _events(feed) == [(CANCELED, "closed")]
    feed.events.clear()

    if reload_entry:
        previous = feed.coordinator
        feed.http.clear_requests()
        feed.http.get(feed.url, json=snapshot(cap_alert))
        assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        assert feed.coordinator is not previous
        assert feed.http.call_count == 1
    else:
        await feed.poll(snapshot(cap_alert))
    _assert_active(feed)
    await feed.poll(snapshot(cancel))
    _assert_active(feed)
    assert not feed.events

    later = followup(cancel, "Update", "reopened", "2026-12-01T10:03:00Z")
    later["info"] = cap_alert["info"]
    await feed.poll(snapshot(later, cancel, cap_alert))
    _assert_active(feed, later)
    assert _events(feed) == [(UPDATED, "reopened")]


async def test_active_update_cannot_regress_to_an_older_revision(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """A newer feed timestamp alone cannot make a superseded message current."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    update = followup(cap_alert, "Update", "current", "2026-12-01T10:01:00Z")
    other = {**cap_alert, "identifier": "message-b1", "incidents": "incident-b"}
    await feed.start(snapshot(cap_alert, timestamp="2026-12-01T10:02:00Z"))
    await feed.poll(snapshot(update, timestamp="2026-12-01T10:03:00Z"))
    _assert_active(feed, update)
    assert _events(feed) == [(UPDATED, "current")]
    feed.events.clear()

    await feed.poll(snapshot(other, cap_alert))
    assert not feed.coordinator.last_update_success
    assert isinstance(feed.coordinator.last_exception, UpdateFailed)
    registry = er.async_get(feed.hass)
    rows = er.async_entries_for_config_entry(registry, feed.entry.entry_id)
    assert len(rows) == 2
    assert all(feed.hass.states.is_state(row.entity_id, "unavailable") for row in rows)
    assert not feed.events

    # The rejected poll must neither consume B nor advance the source timestamp.
    await feed.poll(snapshot(update, other, timestamp="2026-12-01T10:04:00Z"))
    _assert_active(feed, update, other)
    assert _events(feed) == [(NEW, "message-b1")]


async def test_missing_incident_can_return_without_a_new_revision(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """A gap in coverage is not an explicit cancellation or supersession."""
    vma_feed.listen("krisinformation_missing_alert")
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot())
    _assert_active(vma_feed)
    await vma_feed.poll(snapshot(cap_alert))
    _assert_active(vma_feed, cap_alert)
    assert _events(vma_feed) == [
        ("krisinformation_missing_alert", cap_alert["identifier"]),
        (NEW, cap_alert["identifier"]),
    ]


@pytest.mark.parametrize("kind", ["Ack", "Error"])
async def test_control_message_neither_counts_nor_supersedes(
    vma_feed: VmaFeed, cap_alert: dict, kind: str
) -> None:
    """Control messages can accompany a public VMA or appear on their own."""
    control = followup(cap_alert, kind, "control", "2026-12-01T10:02:00Z")
    control["info"] = None
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(cap_alert, control))
    _assert_active(vma_feed, cap_alert)
    await vma_feed.poll(snapshot(control))
    _assert_active(vma_feed)
    assert not vma_feed.events


@pytest.mark.parametrize("expired", [False, True], ids=["absent", "expired"])
async def test_unconfirmed_end_does_not_send_cancel(
    vma_feed: VmaFeed, cap_alert: dict, freezer, expired: bool
) -> None:
    """Only an explicit CAP cancellation can trigger an all-clear automation."""
    await vma_feed.start(snapshot(cap_alert))
    _assert_active(vma_feed, cap_alert)
    if expired:
        expiry = cap_alert["info"][0]["expires"]
        freezer.move_to(expiry)
        await vma_feed.poll(snapshot(cap_alert, timestamp=expiry))
    else:
        await vma_feed.poll(snapshot())
    _assert_active(vma_feed)
    assert CANCELED not in [event.event_type for event in vma_feed.events]


async def test_future_update_waits_until_effective(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """A scheduled update must not hide a currently valid warning."""
    effective = "2026-12-01T10:10:00Z"
    update = followup(cap_alert, "Update", "later", "2026-12-01T10:04:00Z")
    update["info"][0]["effective"] = effective
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(update, cap_alert))
    _assert_active(vma_feed, cap_alert)
    assert not vma_feed.events
    freezer.move_to(effective)
    await vma_feed.poll(snapshot(cap_alert, update, timestamp=effective))
    _assert_active(vma_feed, update)
    assert _events(vma_feed) == [(UPDATED, "later")]


@pytest.mark.parametrize("start_field", ["effective", "onset"])
async def test_cancellation_precedes_start_of_shared_alert(
    vma_feed: VmaFeed, cap_alert: dict, freezer, start_field: str
) -> None:
    """Cancel only A before a shared warning takes effect beyond the first day."""
    feed = vma_feed
    start = "2026-12-02T12:00:00Z"
    expiry = "2026-12-03T12:00:00Z"
    shared = {**cap_alert, "incidents": "incident-a incident-b"}
    shared["info"][0].update({start_field: start, "expires": expiry})
    closed = followup(shared, "Cancel", "closed-a", "2026-12-01T10:01:00Z")
    closed["incidents"] = "incident-a"
    private = followup(cap_alert, "Update", "private", "2026-12-01T10:00:30Z")
    private["scope"] = "Private"
    private["info"][0]["expires"] = "2026-12-04T12:00:00Z"

    await feed.start(snapshot())
    await feed.poll(snapshot(closed, shared, private))
    _assert_active(feed)
    assert _events(feed) == [(CANCELED, "closed-a")]
    feed.events.clear()

    freezer.move_to(start)
    await feed.poll(snapshot(shared, timestamp=start))
    _assert_active(feed, shared)
    assert _events(feed) == [(NEW, shared["identifier"])]
    assert feed.events[0].data["incident_id"] == "incident-b"
    (active,) = feed.coordinator.data["alerts"]
    assert active["incident_id"] == "incident-b"

    # The private revision must not extend A's cancellation beyond public expiry.
    freezer.move_to(expiry)
    await feed.poll(snapshot(timestamp=expiry))
    _assert_active(feed)
    assert "incident-a" not in feed.coordinator._history.records


@pytest.mark.parametrize(
    ("effective", "onset", "expected"),
    [
        (None, "2026-12-01T11:10:00+01:00", "2026-12-01T10:10:00Z"),
        ("2026-12-01T10:10:00Z", "2026-12-01T10:20:00Z", "2026-12-01T10:10:00Z"),
        ("2026-12-01T10:20:00Z", "2026-12-01T10:10:00Z", "2026-12-01T10:20:00Z"),
    ],
)
async def test_onset_only_controls_start_when_effective_is_absent(
    vma_feed: VmaFeed,
    cap_alert: dict,
    freezer,
    effective: str | None,
    onset: str,
    expected: str,
) -> None:
    """Keep the original start precedence for legitimate scheduled revisions."""
    feed = vma_feed
    cap_alert["info"][0].update(effective=effective, onset=onset)
    await feed.start(snapshot())
    before = datetime.fromisoformat(expected) - timedelta(seconds=1)
    freezer.move_to(before)
    await feed.poll(snapshot(cap_alert, timestamp=before.isoformat()))
    _assert_active(feed)
    assert not feed.events and not feed.coordinator._history.records
    freezer.move_to(expected)
    await feed.poll(snapshot(cap_alert, timestamp=expected))
    _assert_active(feed, cap_alert)
    assert _events(feed) == [(NEW, cap_alert["identifier"])]


async def test_newer_update_can_start_after_cancellation(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """A later public revision can reopen the incident exactly when effective."""
    feed = vma_feed
    closed = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    update = followup(closed, "Update", "reopened", "2026-12-01T10:02:00Z")
    effective = "2026-12-01T10:30:00Z"
    update["info"] = [{**cap_alert["info"][0], "effective": effective}]
    await feed.start(snapshot(closed, update))
    _assert_active(feed)
    before = "2026-12-01T10:29:59Z"
    freezer.move_to(before)
    await feed.poll(snapshot(update, timestamp=before))
    _assert_active(feed)
    assert not feed.events

    freezer.move_to(effective)
    for messages in ((update,), (closed, update)):
        await feed.poll(snapshot(*messages, timestamp=effective))
        _assert_active(feed, update)
        assert _events(feed) == [(UPDATED, "reopened")]


async def test_same_second_reference_chain_and_cancel(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Use references for equal sent times even when lexical order disagrees."""
    sent = "2026-12-01T10:01:00Z"
    first = followup(cap_alert, "Update", "z-first", sent)
    last = followup(first, "Update", "a-last", sent)
    cancel = followup(last, "Cancel", "closed", sent)
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(first, last))
    _assert_active(vma_feed, last)
    await vma_feed.poll(snapshot(last, first))
    _assert_active(vma_feed, last)
    await vma_feed.poll(snapshot(cancel, first, last))
    _assert_active(vma_feed)
    assert _events(vma_feed) == [(UPDATED, "a-last"), (CANCELED, "closed")]


async def test_expired_update_does_not_restore_superseded_alert(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Do not fall back to a superseded revision with a later expiry."""
    update = followup(cap_alert, "Update", "shorter", "2026-12-01T10:01:00Z")
    update["info"][0]["expires"] = "2026-12-01T10:04:00Z"
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(update, cap_alert))
    _assert_active(vma_feed)
    await vma_feed.poll(snapshot(cap_alert))
    _assert_active(vma_feed)
    assert not vma_feed.events


async def test_longer_translation_only_extends_revision_history(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """Keep A's longer public expiry private without prolonging its Swedish alert."""
    feed = vma_feed
    feed.listen(
        "krisinformation_expired_alert",
        "krisinformation_missing_alert",
        "krisinformation_translated_alert",
    )
    swedish = cap_alert["info"][0]
    english = {
        **swedish,
        "language": "en-US",
        "description": "Unselected language text",
        "expires": "2026-12-04T10:00:00Z",
    }
    bilingual = {**cap_alert, "info": [english, swedish]}
    private = followup(bilingual, "Update", "private", "2026-12-01T10:03:00Z")
    private["scope"] = "Private"
    for block in private["info"]:
        block.update(description="Private text", expires="2026-12-05T10:00:00Z")
    other = {
        **deepcopy(cap_alert),
        "identifier": "message-b",
        "incidents": "incident-b",
    }
    other["info"][0]["expires"] = "2026-12-02T12:00:00Z"
    await feed.start(snapshot(other))
    history = feed.coordinator._history
    original_b = deepcopy(history.records["incident-b"])

    await feed.poll(snapshot(other, private, bilingual))
    _assert_active(feed, bilingual, other)
    assert _events(feed) == [(NEW, cap_alert["identifier"])]
    until = datetime.fromisoformat(english["expires"]).timestamp()
    assert history.records["incident-a"]["until"] == until
    assert history.records["incident-b"] == original_b

    # Neither the alternate texts nor internal retention metadata belong to HA.
    expected = {
        **cap_alert,
        "incident_id": "incident-a",
        "environment": "production",
        "info": {
            **swedish,
            "effective": None,
            "onset": None,
            "headline": None,
            "contact": None,
            "resource": [],
        },
    }
    registry = er.async_get(feed.hass)
    for row in er.async_entries_for_config_entry(registry, feed.entry.entry_id):
        state = feed.hass.states.get(row.entity_id)
        assert state is not None
        alerts = {item["incident_id"]: item for item in state.attributes["alerts"]}
        assert alerts["incident-a"] == expected
        assert "Private text" not in str(state.attributes)
        assert english["description"] not in str(state.attributes)

    freezer.move_to(swedish["expires"])
    await feed.poll(snapshot(bilingual, other, timestamp=swedish["expires"]))
    _assert_active(feed, other)
    assert history.records["incident-a"]["until"] == until
    assert history.records["incident-b"] == original_b
    assert _events(feed) == [
        (NEW, cap_alert["identifier"]),
        ("krisinformation_expired_alert", cap_alert["identifier"]),
    ]
    for event in feed.events:
        context = {"config_entry_id", "source", "revision", "reason", "confirmed"}
        assert {k: v for k, v in event.data.items() if k not in context} == expected
        assert "Private text" not in str(event.data)
        assert english["description"] not in str(event.data)
    assert feed.events[-1].data["confirmed"] is False


async def test_history_is_scoped_pruned_and_has_no_message_text(
    vma_feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """A fresh coordinator reads only the current entry, area and environment."""
    from custom_components.krisinformation.revision_history import RevisionHistory

    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:01:00Z")
    await feed.poll(snapshot(cancel))
    src = feed.coordinator
    entry_id = feed.entry.entry_id
    area = src.config["municipality"]
    for entry, env, location, known in (
        (entry_id, src.environment, area, True),
        (entry_id, "test", area, False),
        (entry_id, src.environment, "Hela Sverige", False),
        ("another", src.environment, area, False),
    ):
        history = RevisionHistory(feed.hass, entry, env, location)
        await history.async_load()
        assert bool(history.records) is known
    saved = await src._history.store.async_load()
    assert area not in str(saved)
    assert cap_alert["info"][0]["description"] not in str(saved)
    freezer.move_to("2026-12-03T11:00:00Z")
    await feed.poll(snapshot(timestamp="2026-12-03T11:00:00Z"))
    assert not await src._history.store.async_load()


async def test_rejected_snapshot_cannot_extend_cancellation_history(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Learning A's expiry is atomic with validating the active revision of B."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    b = {**deepcopy(cap_alert), "identifier": "message-b1", "incidents": "incident-b"}
    current_b = followup(b, "Update", "message-b2", "2026-12-01T10:02:00Z")
    cap_alert["info"][0]["expires"] = "2026-12-04T11:00:00Z"
    cancel_a = followup(cap_alert, "Cancel", "closed-a", "2026-12-01T10:03:00Z")
    await feed.start(snapshot(cancel_a, current_b))
    _assert_active(feed, current_b)
    history = feed.coordinator._history
    previous = deepcopy(history.records)
    stored = deepcopy(await history.store.async_load())

    # A is processed first. A shallow copy must not leak its later deadline
    # into the accepted history when the subsequent B revision is rejected.
    await feed.poll(snapshot(cap_alert, b))
    assert not feed.coordinator.last_update_success
    assert isinstance(feed.coordinator.last_exception, UpdateFailed)
    assert history.records == previous
    assert await history.store.async_load() == stored
    assert not feed.events

    await feed.poll(snapshot(current_b))
    _assert_active(feed, current_b)
    assert await history.store.async_load() == stored
    await feed.poll(snapshot(cap_alert, current_b))
    _assert_active(feed, current_b)
    assert history.records["incident-a"]["until"] > previous["incident-a"]["until"]
    assert history.records["incident-b"] == previous["incident-b"]
    assert await history.store.async_load() != stored
    assert not feed.events


@pytest.mark.parametrize("reverse", [False, True])
async def test_late_revisions_keep_longest_expiry_then_prune(
    vma_feed: VmaFeed, cap_alert: dict, freezer, reverse: bool
) -> None:
    """Neither feed order nor the newest superseded message determines expiry."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    cap_alert["info"][0]["expires"] = "2026-12-02T13:00:00Z"
    longest = followup(cap_alert, "Update", "longest", "2026-12-01T10:01:00Z")
    longest["info"][0]["expires"] = "2026-12-04T12:00:00+01:00"
    latest = followup(longest, "Update", "shorter", "2026-12-01T10:02:00Z")
    latest["info"][0]["expires"] = "2026-12-03T10:00:00Z"
    cancel = followup(latest, "Cancel", "closed", "2026-12-01T10:03:00Z")
    await feed.start(snapshot(cancel))
    history = feed.coordinator._history
    older = [cap_alert, longest, latest]
    if reverse:
        older.reverse()
    await feed.poll(snapshot(*older))
    _assert_active(feed)
    # Seeing the shorter revision on its own must not shorten protection.
    await feed.poll(snapshot(latest))
    _assert_active(feed)

    before = "2026-12-04T10:59:59Z"
    freezer.move_to(before)
    await feed.poll(snapshot(longest, timestamp=before))
    _assert_active(feed)
    assert history.records["incident-a"]["id"] == "closed"
    assert await history.store.async_load()
    assert not feed.events

    # Repeated observations must not start a sliding 24-hour window.
    expiry = "2026-12-04T11:00:00Z"
    freezer.move_to(expiry)
    await feed.poll(snapshot(timestamp=expiry))
    _assert_active(feed)
    assert not history.records
    assert not await history.store.async_load()
    assert not feed.events
