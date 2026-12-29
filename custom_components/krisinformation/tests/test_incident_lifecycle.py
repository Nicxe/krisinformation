"""Verify that sensors and automations agree on the active SR incidents."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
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
    assert not vma_feed.events
