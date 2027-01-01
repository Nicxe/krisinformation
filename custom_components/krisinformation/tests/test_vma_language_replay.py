"""A temporary display-language gap is not a gap in the delivered revision."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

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
    await _assert_translation_once(feed, cap_alert, freezer, field)


async def _assert_translation_once(
    feed: VmaFeed, cap_alert: dict, freezer, field: str
) -> None:
    """Swedish becomes eligible at its start or after a corrected end time."""
    english, both = _variants(cap_alert, field)
    freezer.move_to(_START)
    eligible = {**cap_alert, "info": [*english["info"], *cap_alert["info"]]}
    if field == "effective":
        eligible = both
    for message in (eligible, english, eligible):
        await feed.poll(snapshot(message, timestamp=_START))
        _assert_display(feed, "en-US" if message is english else "sv-SE")
    initial, translation = feed.events
    assert initial.data["reason"] == "new"
    assert initial.data["info"]["language"] == "en-US"
    assert translation.data["reason"] == "translated"
    assert translation.data["confirmed"] is True
    assert translation.data["info"]["language"] == "sv-SE"
    assert translation.data["revision"] != initial.data["revision"]


async def _restart(feed: VmaFeed, response: dict, cold: bool) -> None:
    """Keep the mock Store but discard in-memory revision history on cold starts."""
    hass = feed.hass
    entry_id = feed.entry.entry_id
    feed.http.clear_requests()
    feed.http.get(feed.url, json=response)
    if cold:
        assert await hass.config_entries.async_unload(entry_id)
        await hass.async_block_till_done()
        hass.data.pop(f"{DOMAIN}_vma_history")
        assert await hass.config_entries.async_setup(entry_id)
    else:
        assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    assert feed.http.call_count == 1


@pytest.mark.parametrize("cold", [False, True], ids=["reload", "cold"])
@pytest.mark.parametrize("field", ["effective", "expires"])
@pytest.mark.parametrize("hidden_at", ["before_reload", "first_poll", "after_reload"])
async def test_delivered_fallback_survives_reload(
    feed: VmaFeed,
    cap_alert: dict,
    freezer,
    hass_storage: dict,
    cold: bool,
    field: str,
    hidden_at: str,
) -> None:
    """A continuous English revision can be hidden on either side of a reload."""
    english, both = _variants(cap_alert, field)
    await feed.start(snapshot())
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    if hidden_at == "before_reload":
        await feed.poll(snapshot(both, timestamp=now))
        _assert_display(feed, None)
    assert feed.coordinator._history.store.key in hass_storage
    first = english if hidden_at == "after_reload" else both
    await _restart(feed, snapshot(first, timestamp=now), cold)
    _assert_display(feed, "en-US" if first is english else None)
    for message in (both, english, both, english):
        await feed.poll(snapshot(message, timestamp=now))
        _assert_display(feed, "en-US" if message is english else None)
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await _assert_translation_once(feed, cap_alert, freezer, field)


@pytest.mark.parametrize("cold", [False, True], ids=["reload", "cold"])
@pytest.mark.parametrize("field", ["effective", "expires"])
@pytest.mark.parametrize("prior", ["never_selected", "genuine_gap"])
async def test_hidden_baseline_cannot_suppress_first_delivery(
    feed: VmaFeed,
    cap_alert: dict,
    freezer,
    hass_storage: dict,
    cold: bool,
    field: str,
    prior: str,
) -> None:
    """A retained revision alone is not evidence of continuous delivery."""
    english, both = _variants(cap_alert, field)
    await feed.start(snapshot())
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    expected = []
    if prior == "genuine_gap":
        await feed.poll(snapshot(english, timestamp=now))
        await feed.poll(snapshot(both, timestamp=now))
        await feed.poll(snapshot(timestamp=now))
        expected = ["new", "missing"]
    else:
        await feed.poll(snapshot(both, timestamp=now))
    _assert_display(feed, None)
    assert feed.coordinator._history.store.key in hass_storage
    await _restart(feed, snapshot(both, timestamp=now), cold)
    _assert_display(feed, None)
    assert [e.data["reason"] for e in feed.events] == expected
    await feed.poll(snapshot(english, timestamp=now))
    _assert_display(feed, "en-US")
    assert [e.data["reason"] for e in feed.events] == [*expected, "new"]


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


@pytest.mark.parametrize("cold", [False, True])
async def test_seen_translation_stays_silent_after_reload(
    feed: VmaFeed, cap_alert: dict, freezer, hass_storage: dict, cold: bool
) -> None:
    english, both = _variants(cap_alert, "expires")
    await feed.start(snapshot())
    await feed.poll(snapshot(english))
    await feed.poll(snapshot(both))
    _assert_display(feed, "sv-SE")
    now = "2026-12-01T10:06:00Z"
    freezer.move_to(now)
    await _restart(feed, snapshot(both, timestamp=now), cold)
    _assert_display(feed, None)
    await feed.poll(snapshot(english, timestamp=now))
    _assert_display(feed, "en-US")
    corrected = {**cap_alert, "info": [*english["info"], *cap_alert["info"]]}
    await feed.poll(snapshot(corrected, timestamp=now))
    _assert_display(feed, "sv-SE")
    assert [event.data["reason"] for event in feed.events] == ["new", "translated"]
    stored = str(hass_storage[feed.coordinator._history.store.key])
    assert "Example." not in stored and "en-US" not in stored and "sv-SE" not in stored


@pytest.mark.parametrize(
    "change", ["legacy", "bad_marker", "other_language", "later_sent"]
)
async def test_only_exact_fallback_continues(
    feed: VmaFeed, cap_alert: dict, hass_storage: dict, change: str
) -> None:
    """Unrelated checkpoints cannot suppress a first valid English alert."""
    english, both = _variants(cap_alert)
    await feed.start(snapshot(english))
    history = feed.coordinator._history
    if change in {"legacy", "bad_marker"}:
        groups = hass_storage[history.store.key]["data"]
        row = groups[history._scope]["incident-a"]
        if change == "legacy":
            row.pop("fallback")
            row.pop("preferred_seen")
        else:
            row["fallback"] = []
    elif change == "other_language":
        french = {**english["info"][0], "language": "fr-FR"}
        both = {**both, "info": [french, both["info"][1]]}
    else:
        both["sent"] = english["sent"] = "2026-12-01T10:04:00Z"
    await _restart(feed, snapshot(both), True)
    _assert_display(feed, None)
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["new"]


async def test_fallback_survives_write_failure_in_same_process(
    feed: VmaFeed, cap_alert: dict
) -> None:
    english, both = _variants(cap_alert)
    await feed.start(snapshot())
    key = feed.coordinator._history.store.key
    original = Store.async_save

    async def write(store, data):
        if store.key == key:
            raise OSError
        await original(store, data)

    with patch.object(Store, "async_save", write):
        await feed.poll(snapshot(english))
        assert not feed.coordinator._history.revision_storage_healthy
        await _restart(feed, snapshot(both), False)
        _assert_display(feed, None)
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["new"]


@pytest.mark.parametrize("preferred", ["sv-SE", "en-US"])
@pytest.mark.parametrize("cold", [False, True])
@pytest.mark.parametrize("overlap", [False, True])
async def test_selected_language_survives_fallback_gap(
    feed: VmaFeed, cap_alert: dict, preferred: str, cold: bool, overlap: bool
) -> None:
    """The selected language need not share every response with its fallback."""
    english, _ = _variants(cap_alert)
    selected, fallback = (
        (cap_alert, english) if preferred == "sv-SE" else (english, cap_alert)
    )
    both = {**cap_alert, "info": [*fallback["info"], *selected["info"]]}
    await feed.start(snapshot())
    if preferred == "en-US":
        feed.http.clear_requests()
        feed.http.get(feed.url, json=snapshot())
        feed.hass.config_entries.async_update_entry(
            feed.entry, options={**feed.entry.options, "language": preferred}
        )
        await feed.hass.async_block_till_done()
    for message in (fallback, both, selected):
        await feed.poll(snapshot(message))
    if overlap:
        await feed.poll(snapshot(both))
    _assert_display(feed, preferred)
    assert [event.data["reason"] for event in feed.events] == ["new", "translated"]
    await _restart(feed, snapshot(fallback), cold)
    await feed.poll(snapshot(both))
    _assert_display(feed, preferred)
    assert [event.data["reason"] for event in feed.events] == ["new", "translated"]

    # A true gap releases the delivery marker for the next incident period.
    await feed.poll(snapshot())
    await feed.poll(snapshot(fallback))
    await feed.poll(snapshot(both))
    assert [event.data["reason"] for event in feed.events[2:]] == [
        "missing",
        "new",
        "translated",
    ]


async def test_first_translation_after_language_change(
    feed: VmaFeed, cap_alert: dict
) -> None:
    """The saved selection for Swedish must not suppress a new English translation."""
    english, _ = _variants(cap_alert)
    await feed.start(snapshot(cap_alert))
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(cap_alert))
    feed.hass.config_entries.async_update_entry(
        feed.entry, options={**feed.entry.options, "language": "en-US"}
    )
    await feed.hass.async_block_till_done()
    await feed.poll(snapshot(english))
    _assert_display(feed, "en-US")
    assert [event.data["reason"] for event in feed.events] == ["translated"]


@pytest.mark.parametrize("first, added", [("en-US", "fi-FI"), ("fi-FI", "en-US")])
@pytest.mark.parametrize("restart", [False, True])
async def test_continuous_fallback_survives_another_translation(
    feed: VmaFeed, cap_alert: dict, first: str, added: str, restart: bool
) -> None:
    """An extra translation must not displace a still valid selected fallback."""
    original = {**cap_alert["info"][0], "language": first}
    extra = {**original, "language": added}
    pending = {**cap_alert["info"][0], "effective": _START}
    await feed.start(snapshot())
    await feed.poll(snapshot({**cap_alert, "info": [original]}))
    current = {**original, "description": "Revised wording."}
    expanded = snapshot({**cap_alert, "info": [extra, current]})
    if restart:
        await _restart(feed, expanded, True)
    else:
        await feed.poll(expanded)
    _assert_display(feed, first)
    info = feed.coordinator.data["alerts"][0]["info"]
    assert info["description"] == "Revised wording."
    await feed.poll(snapshot({**cap_alert, "info": [pending, current]}))
    _assert_display(feed, None)
    await feed.poll(snapshot({**cap_alert, "info": [current]}))
    _assert_display(feed, first)
    assert [event.data["reason"] for event in feed.events] == ["new"]
    await feed.poll(snapshot({**cap_alert, "info": [extra]}))
    _assert_display(feed, added)
    await feed.poll(snapshot(cap_alert))
    _assert_display(feed, "sv-SE")
    assert [event.data["reason"] for event in feed.events] == ["new", "translated"]
