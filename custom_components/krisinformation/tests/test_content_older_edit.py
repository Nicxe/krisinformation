"""Verify older editorial revisions against the sensor, bus and persisted history."""

from __future__ import annotations

import pytest
from homeassistant.core import CoreState, Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import snapshot

_CURRENT = "2026-12-01T10:00:00Z"
_OLDER = "2026-12-01T10:59:00+01:00"
_LATER = "2026-12-01T10:01:00Z"


@pytest.fixture
async def feed(
    request: pytest.FixtureRequest,
    source: str,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    news_response: list[dict],
    notices_response: list[dict],
):
    """Track a real HA entity with one provider request per successful or failed poll."""
    news = source == "news"
    url = KRISINFORMATION_NEWS_URL if news else KRISINFORMATION_NOTICES_URL
    key = "Identifier" if news else "Id"
    changed = "Updated" if news else "ChangedDate"
    row = {
        **(news_response if news else notices_response)[0],
        "Area": [{"Type": "County", "Description": "Stockholms län"}],
        key: "a",
        changed: _CURRENT,
        "Headline": "Current",
    }
    older = {**row, changed: _OLDER, "Headline": "Earlier"}
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            f"include_{source}": True,
            **getattr(request, "param", {}),
        },
    )
    events: list[Event] = []
    suffix = "news" if news else "notice"
    for action in ("new", "updated", "removed"):
        hass.bus.async_listen(f"{DOMAIN}_{action}_{suffix}", events.append)

    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    aioclient_mock.get(url, json=[row])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not events
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    history = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.content_events")
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_{source}"
    )
    assert entity_id and hass.states.is_state(entity_id, "1")
    initial = (await history.async_load())[source]["items"]["a"]

    async def poll(*items: dict, status: int = 200):
        aioclient_mock.clear_requests()
        aioclient_mock.get(url, json=list(items), status=status)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 1
        state = hass.states.get(entity_id)
        saved = (await history.async_load())[source]["items"]
        if status != 200:
            assert state.state == "unavailable"
            return {}, saved
        assert coordinator.last_update_success
        shown = {
            item["identifier"]: item["headline"] for item in state.attributes["items"]
        }
        assert state.state == str(len(shown))
        return shown, saved

    return row, older, poll, events, initial


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_older_edit_requires_confirmation(feed) -> None:
    """No pings on alternating snapshots, one update for a repeated correction."""
    current, older, poll, events, initial = feed
    for item in (older, current, older, current, older):
        assert await poll(item) == ({"a": "Current"}, {"a": initial})
        assert not events
    assert await poll(status=500) == ({}, {"a": initial})
    assert not events
    for item in (current, older):
        assert await poll(item) == ({"a": "Current"}, {"a": initial})
        assert not events
    for _ in range(2):
        shown, saved = await poll(older)
        assert shown == {"a": "Earlier"}
        (event,) = events
        assert event.data["reason"] == "updated"
        assert event.data["headline"] == "Earlier"
        assert saved == {"a": event.data["revision"]}
        assert saved["a"] != initial


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_older_edit_does_not_defer_another_id(feed, source: str) -> None:
    """Other items from the same response continue their normal lifecycle."""
    current, older, poll, events, initial = feed
    key, changed = (
        ("Identifier", "Updated") if source == "news" else ("Id", "ChangedDate")
    )
    other = {**current, key: "b", "ContentId": 404, "Headline": "Other"}
    await poll(current, other)
    revised = {**other, changed: _LATER, "Headline": "Revised"}
    shown, saved = await poll(older, revised)
    assert shown == {"a": "Current", "b": "Revised"}
    assert [(e.data["identifier"], e.data["reason"]) for e in events] == [
        ("b", "new"),
        ("b", "updated"),
    ]
    assert saved == {"a": initial, "b": events[-1].data["revision"]}


@pytest.mark.parametrize(
    ("source", "change"),
    [
        ("news", "absent"),
        ("notices", "absent"),
        ("news", "area"),
        ("notices", "area"),
        ("news", "exercise"),
    ],
)
async def test_older_edit_never_preserves_lost_membership(feed, change: str) -> None:
    """A missing or filtered item leaves immediately and can genuinely return."""
    _, older, poll, events, initial = feed
    assert await poll(older) == ({"a": "Current"}, {"a": initial})
    rows = []
    if change == "area":
        distant = {"Type": "County", "Description": "Västra Götalands län"}
        rows = [{**older, "Area": [distant]}]
    elif change == "exercise":
        rows = [{**older, "IsTest": True}]
    assert await poll(*rows) == ({}, {})
    (removed,) = events
    reason = "not_in_feed" if change == "absent" else "filtered_out"
    assert removed.data["reason"] == reason
    assert removed.data["revision"] == initial
    shown, saved = await poll(older)
    assert shown == {"a": "Earlier"}
    assert [e.data["reason"] for e in events] == [reason, "new"]
    assert saved == {"a": events[-1].data["revision"]}


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_older_edit_survives_reload_with_the_same_filters(
    feed, source, hass, aioclient_mock, mock_config_entry
) -> None:
    """Changing the display limit keeps the comparison outside the visible slice."""
    current, older, _, events, _ = feed
    url = KRISINFORMATION_NEWS_URL if source == "news" else KRISINFORMATION_NOTICES_URL
    key, changed = (
        ("Identifier", "Updated") if source == "news" else ("Id", "ChangedDate")
    )
    latest = {
        **current,
        key: "b",
        "ContentId": 404,
        "Headline": "Other",
        changed: _LATER,
    }
    entry = mock_config_entry
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    aioclient_mock.get(url, json=[latest, older])
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "max_items": 1}
    )
    await hass.async_block_till_done()
    assert [(e.data["identifier"], e.data["reason"]) for e in events] == [("b", "new")]
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    assert [row.identifier for row in coordinator.data] == ["b"]
    aioclient_mock.clear_requests()
    aioclient_mock.get(url, json=[latest, {**older, changed: "2026-12-01T09:59:30Z"}])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert [row.identifier for row in coordinator.data] == ["b"]
    assert [(e.data["identifier"], e.data["reason"]) for e in events] == [
        ("b", "new"),
        ("a", "updated"),
    ]


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("phase", [CoreState.starting, CoreState.stopping])
async def test_abandoned_poll_cannot_confirm_older_edit(
    feed, phase: CoreState, hass: HomeAssistant
) -> None:
    """A poll skipped at shutdown or replaced before startup is not evidence."""
    _, older, poll, events, initial = feed
    hass.set_state(phase)
    try:
        assert await poll(older) == ({"a": "Current"}, {"a": initial})
    finally:
        hass.set_state(CoreState.running)
    assert await poll(older) == ({"a": "Current"}, {"a": initial})
    assert not events
    shown, _ = await poll(older)
    assert shown == {"a": "Earlier"}
    assert [event.data["reason"] for event in events] == ["updated"]


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("feed", [{"max_items": 1}], indirect=True)
@pytest.mark.parametrize(
    "metadata", ["2026-12-01T09:55:00Z", "2026-12-01T09:55:00", None]
)
async def test_same_revision_keeps_comparable_time_and_display_rank(
    feed, source, metadata, mock_config_entry
) -> None:
    """An earlier or missing date cannot promote a different item or stale edit."""
    current, older, poll, events, initial = feed
    news = source == "news"
    changed = "Updated" if news else "ChangedDate"
    other = {
        **current,
        ("Identifier" if news else "Id"): "b",
        "ContentId": 405,
        "Headline": "Other",
        changed: "2026-12-01T09:58:00Z",
    }
    refresh = {**current, changed: metadata, "ImageLink": "https://example.org/new.jpg"}
    shown, saved = await poll(refresh, other)
    assert shown == {"a": "Current"}
    assert saved["a"] == initial
    coordinator = getattr(mock_config_entry.runtime_data, f"{source}_coordinator")
    assert coordinator.data[0].image_url == refresh["ImageLink"]
    assert await poll(older, other) == (shown, saved)
    assert await poll(current, other) == (shown, saved)
    assert [(e.data["reason"], e.data["identifier"]) for e in events] == [("new", "b")]


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize(
    ("field", "value"), [("Type", "county"), ("Description", "STOCKHOLMS LÄN")]
)
async def test_case_only_area_change_does_not_bypass_confirmation(
    feed, field: str, value: str
) -> None:
    """Filter-equivalent areas still require confirmation of an earlier text."""
    _, older, poll, events, initial = feed
    area = {**older["Area"][0], field: value}
    candidate = {**older, "Area": [area]}
    assert await poll(candidate) == ({"a": "Current"}, {"a": initial})
    assert not events
    shown, _ = await poll(candidate)
    assert shown == {"a": "Earlier"}
    assert [event.data["reason"] for event in events] == ["updated"]


@pytest.mark.parametrize("source", ["notices"])
@pytest.mark.parametrize(
    "feed", [{"include_smhi_weather_warnings": False}], indirect=True
)
async def test_smhi_filter_still_applies_to_earlier_edits(feed) -> None:
    """A newly identified weather warning leaves the filtered feed immediately."""
    _, older, poll, events, _ = feed
    warning = {**older, "Layout": {"Icon": "warning_SMHI_class_2"}}
    assert await poll(warning) == ({}, {})
    shown, _ = await poll(older)
    assert shown == {"a": "Earlier"}
    assert [event.data["reason"] for event in events] == ["filtered_out", "new"]
