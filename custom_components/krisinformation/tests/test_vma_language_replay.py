"""A temporary display-language gap is not a gap in the delivered revision."""

from __future__ import annotations

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.krisinformation.const import DOMAIN

from .cap import VmaFeed, followup, snapshot

_START = "2026-12-01T10:20:00Z"


@pytest.fixture
def feed(vma_feed: VmaFeed) -> VmaFeed:
    vma_feed.listen(
        "krisinformation_missing_alert",
        "krisinformation_expired_alert",
        "krisinformation_translated_alert",
    )
    return vma_feed


def _variants(alert: dict, field: str = "effective") -> tuple[dict, dict]:
    swedish = alert["info"][0]
    english = {**swedish, "language": "en-US", "description": "Example."}
    boundary = _START if field == "effective" else "2026-12-01T10:05:30Z"
    return (
        {**alert, "info": [english]},
        {**alert, "info": [english, {**swedish, field: boundary}]},
    )


def _assert_display(feed: VmaFeed, language: str | None) -> None:
    assert feed.coordinator.last_update_success
    registry = er.async_get(feed.hass)
    for domain, suffix, expected in (
        ("sensor", "count", "1" if language else "0"),
        ("binary_sensor", "active", "on" if language else "off"),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = feed.hass.states.get(entity_id)
        assert state is not None and state.state == expected
        displayed = [item["info"]["language"] for item in state.attributes["alerts"]]
        assert displayed == ([language] if language else [])


@pytest.mark.parametrize("field", ["effective", "expires"])
async def test_translation_replay(
    feed: VmaFeed, cap_alert: dict, freezer, field: str
) -> None:
    """Keep the original delivery despite alternating visibility in both sensors."""
    english, both = _variants(cap_alert, field)
    await feed.start(snapshot())
    for minute, message in enumerate((english, both, english, both, english), start=5):
        now = f"2026-12-01T10:{minute:02d}:00Z"
        freezer.move_to(now)
        await feed.poll(snapshot(message, timestamp=now))
        _assert_display(feed, "en-US" if message is english else None)
    assert [event.data["reason"] for event in feed.events] == ["new"]
    assert feed.events[0].data["info"]["language"] == "en-US"

    # Swedish becomes eligible at its start or after a corrected end time.
    freezer.move_to(_START)
    eligible = {**cap_alert, "info": [*english["info"], *cap_alert["info"]]}
    if field == "effective":
        eligible = both
    for message in (eligible, english, eligible):
        await feed.poll(snapshot(message, timestamp=_START))
        _assert_display(feed, "en-US" if message is english else "sv-SE")
    initial, translation = feed.events
    assert translation.data["reason"] == "translated"
    assert translation.data["confirmed"] is True
    assert translation.data["info"]["language"] == "sv-SE"
    assert translation.data["revision"] != initial.data["revision"]


async def test_hidden_language_then_genuine_gap(feed: VmaFeed, cap_alert: dict) -> None:
    """Only real absence may rearm delivery of the original English alert."""
    english, both = _variants(cap_alert)
    await feed.start(snapshot())
    await feed.poll(snapshot(english))
    await feed.poll(snapshot(both))
    _assert_display(feed, None)
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await feed.poll(snapshot())
    await feed.poll(snapshot())
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["new", "missing", "new"]
    assert feed.events[1].data["confirmed"] is False


@pytest.mark.parametrize("kind", ["Update", "Cancel"])
async def test_hidden_language_then_replacement(
    feed: VmaFeed, cap_alert: dict, kind: str
) -> None:
    """A hidden predecessor must not silence an actual replacement or cancellation."""
    english, both = _variants(cap_alert)
    await feed.start(snapshot(english))
    await feed.poll(snapshot(both))
    _assert_display(feed, None)
    replacement = followup(english, kind, "next", "2026-12-01T10:04:00Z")
    await feed.poll(snapshot(replacement))
    await feed.poll(snapshot(replacement, english))
    _assert_display(feed, "en-US" if kind == "Update" else None)
    (event,) = feed.events
    assert event.data["reason"] == ("updated" if kind == "Update" else "canceled")
    assert event.data["identifier"] == "next"
    assert event.data["confirmed"] is True


async def test_language_reload_keeps_a_silent_baseline(
    feed: VmaFeed, cap_alert: dict
) -> None:
    """An existing fallback is silent on reload and still tracked below the filter."""
    english, both = _variants(cap_alert)
    await feed.start(snapshot(english))
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(english))
    assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    await feed.hass.async_block_till_done()
    await feed.poll(snapshot(both))
    _assert_display(feed, None)
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert not feed.events

    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(both))
    feed.hass.config_entries.async_update_entry(
        feed.entry,
        options={**feed.entry.options, "language": "en-US", "severity_min": "Extreme"},
    )
    await feed.hass.async_block_till_done()
    assert feed.coordinator.options["language"] == "en-US"
    _assert_display(feed, None)
    assert not feed.events
    update = followup(english, "Update", "next", "2026-12-01T10:04:00Z")
    await feed.poll(snapshot(update))
    _assert_display(feed, None)
    assert [event.data["reason"] for event in feed.events] == ["updated"]


@pytest.mark.parametrize("scope", ["Private", "Restricted"])
async def test_nonpublic_fallback_cannot_mask_a_gap(
    feed: VmaFeed, cap_alert: dict, scope: str
) -> None:
    """A public alert cannot remain present through a private copy."""
    english, both = _variants(cap_alert)
    await feed.start(snapshot(english))
    await feed.poll(snapshot(both))
    await feed.poll(snapshot({**both, "scope": scope}))
    _assert_display(feed, None)
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["missing", "new"]


async def test_fallback_continues_after_translation(
    feed: VmaFeed, cap_alert: dict, freezer
) -> None:
    """Time zone formatting does not split a continuously present fallback."""
    english, both = _variants(cap_alert, "expires")
    await feed.start(snapshot())
    await feed.poll(snapshot(english))
    await feed.poll(snapshot(both))
    _assert_display(feed, "sv-SE")
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    await feed.poll(snapshot({**both, "sent": "2026-12-01T10:00:00Z"}, timestamp=now))
    _assert_display(feed, None)
    await feed.poll(snapshot(english, timestamp=now))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["new", "translated"]
