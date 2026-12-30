"""SR feed scenarios based on https://vmaapi.sr.se/swagger/v3.0/swagger.json."""

from __future__ import annotations

import pytest

from .cap import CAP_EVENTS, VmaFeed, followup, snapshot


async def test_realistic_lifecycle_and_nullable_cancel(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """An explicit cancellation can legitimately lack all language blocks."""
    update = followup(cap_alert, "Update", "message-a2", "2026-12-01T10:02:00Z")
    cancel = followup(update, "Cancel", "message-a3", "2026-12-01T10:03:00Z")
    await vma_feed.start(snapshot())
    for message in (cap_alert, update, cancel):
        await vma_feed.poll(snapshot(message))
        assert vma_feed.coordinator.last_update_success
    assert [event.event_type for event in vma_feed.events] == list(CAP_EVENTS)
    assert (
        vma_feed.events[1].data["references"]
        == "radio.example,message-a1,2026-12-01T11:00:00+01:00"
    )
    assert vma_feed.events[2].data["identifier"] == "message-a3"


async def test_simultaneous_incidents_with_late_translation(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Repeated source times, extra fields and added languages are possible."""
    other = {**cap_alert, "incidents": "incident-b", "identifier": "message-b1"}
    await vma_feed.start(snapshot(cap_alert))
    translated = snapshot(other, cap_alert)
    translated["alerts"][1]["info"].append(
        {**cap_alert["info"][0], "language": "en-US", "description": "Example text."}
    )
    translated["extension"] = True
    await vma_feed.poll(translated)
    assert vma_feed.coordinator.last_update_success
    alerts = vma_feed.coordinator.data["alerts"]
    assert {a["identifier"] for a in alerts} == {"message-a1", "message-b1"}
    assert all(a["info"]["language"] == "sv-SE" for a in alerts)
    assert all(a["info"]["category"] == ["Safety", "Fire"] for a in alerts)
    assert [
        e.data["identifier"] for e in vma_feed.events if e.event_type == CAP_EVENTS[0]
    ] == ["message-b1"]


@pytest.mark.parametrize(
    "kind,status",
    [
        ("Alert", "Exercise"),
        ("Alert", "Test"),
        ("Alert", "Draft"),
        ("Alert", "System"),
        ("Ack", "Actual"),
        ("Error", "Actual"),
    ],
)
async def test_control_records_do_not_raise_public_alert_events(
    vma_feed: VmaFeed, cap_alert: dict, kind: str, status: str
) -> None:
    """Reserve public announcement triggers for actual notices."""
    await vma_feed.start(snapshot())
    await vma_feed.poll(snapshot({**cap_alert, "msgType": kind, "status": status}))
    assert vma_feed.events == []


@pytest.mark.parametrize("status", [429, 503])
async def test_temporary_http_failure_keeps_baseline(
    vma_feed: VmaFeed, cap_alert: dict, status: int
) -> None:
    """A failed request has no removal semantics."""
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(status=status, headers={"Retry-After": "120"})
    assert not vma_feed.coordinator.last_update_success
    assert not vma_feed.events


@pytest.mark.parametrize("reverse", [True, False])
async def test_language_variants_of_one_revision(
    vma_feed: VmaFeed, cap_alert: dict, reverse: bool
) -> None:
    """Split translations should supply the preferred language in either order."""
    await vma_feed.start(snapshot())
    english = {
        **cap_alert,
        "info": [
            {**cap_alert["info"][0], "language": "en-US", "description": "Example."}
        ],
    }
    rows = [cap_alert, english]
    if reverse:
        rows.reverse()
    await vma_feed.poll(snapshot(*rows))
    (current,) = vma_feed.coordinator.data["alerts"]
    assert current["info"]["language"] == "sv-SE"
    assert len(vma_feed.events) == 1
