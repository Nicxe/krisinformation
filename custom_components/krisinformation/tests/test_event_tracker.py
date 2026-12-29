"""Tests for persistent Krisinformation content lifecycle events."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    EVENT_NEW_NEWS,
    EVENT_NEW_NOTICE,
    EVENT_REMOVED_NEWS,
    EVENT_UPDATED_NEWS,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    TEST_BASE_URL,
)
from custom_components.krisinformation.event_tracker import ContentEventTracker
from custom_components.krisinformation.models import NewsItem, NoticeItem


async def test_news_events_are_suppressed_on_seed_and_persisted(
    hass: HomeAssistant,
    news_response: list[dict[str, Any]],
) -> None:
    """Test first-load suppression, lifecycle events, and restart persistence."""
    events: list[Event] = []
    for event_type in (EVENT_NEW_NEWS, EVENT_UPDATED_NEWS, EVENT_REMOVED_NEWS):
        hass.bus.async_listen(event_type, events.append)

    original = tuple(NewsItem.from_api(item) for item in news_response)
    tracker = ContentEventTracker(hass, "event_entry")
    await tracker.async_load()
    await tracker.async_process("news", original, scope="scope-a")
    await hass.async_block_till_done()
    assert events == []

    updated = replace(original[0], headline="Ändrad rubrik")
    added = replace(original[0], identifier="news-added")
    await tracker.async_process("news", (updated, added), scope="scope-a")
    await hass.async_block_till_done()

    assert {event.event_type for event in events} == {
        EVENT_NEW_NEWS,
        EVENT_UPDATED_NEWS,
        EVENT_REMOVED_NEWS,
    }
    assert (
        next(event for event in events if event.event_type == EVENT_NEW_NEWS).data[
            "identifier"
        ]
        == "news-added"
    )
    assert (
        next(event for event in events if event.event_type == EVENT_UPDATED_NEWS).data[
            "headline"
        ]
        == "Ändrad rubrik"
    )
    removed = next(
        event for event in events if event.event_type == EVENT_REMOVED_NEWS
    ).data
    assert removed["source"] == "news"
    assert removed["identifier"] == "news-newer"

    events.clear()
    restarted = ContentEventTracker(hass, "event_entry")
    await restarted.async_load()
    await restarted.async_process("news", (updated, added), scope="scope-a")
    await hass.async_block_till_done()
    assert events == []


async def test_filter_scope_change_reseeds_without_events(
    hass: HomeAssistant,
    news_response: list[dict[str, Any]],
) -> None:
    """Test geographic or language changes do not create misleading events."""
    events: list[Event] = []
    hass.bus.async_listen(EVENT_NEW_NEWS, events.append)
    items = tuple(NewsItem.from_api(item) for item in news_response)
    tracker = ContentEventTracker(hass, "scope_entry")
    await tracker.async_load()

    await tracker.async_process("news", items[:1], scope="scope-a")
    await tracker.async_process("news", items, scope="scope-b")
    await hass.async_block_till_done()

    assert events == []


async def test_notices_use_notice_event_types(
    hass: HomeAssistant,
    notices_response: list[dict[str, Any]],
) -> None:
    """Test notice lifecycle events remain distinct from news events."""
    events: list[Event] = []
    hass.bus.async_listen(EVENT_NEW_NOTICE, events.append)
    items = tuple(NoticeItem.from_api(item) for item in notices_response)
    tracker = ContentEventTracker(hass, "notice_entry")
    await tracker.async_load()

    await tracker.async_process("notices", items[:1], scope="scope")
    await tracker.async_process("notices", items, scope="scope")
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["source"] == "notices"
    assert events[0].data["identifier"] == "notice-newer"


@pytest.mark.parametrize(
    ("source", "suffix", "url"),
    [
        ("news", "news", KRISINFORMATION_NEWS_URL),
        ("notices", "notice", KRISINFORMATION_NOTICES_URL),
    ],
)
async def test_content_event_context_and_removal_reasons(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    source: str,
    suffix: str,
    url: str,
) -> None:
    """Keep live content distinct from test VMA and avoid guessing why items vanish."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        options={"api_environment": "test", "include_unlocated": False},
        version=5,
        minor_version=2,
    )
    aioclient_mock.get(TEST_BASE_URL, json=empty_response)
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    events: list[Event] = []
    for verb in ("new", "updated", "removed"):
        hass.bus.async_listen(f"krisinformation_{verb}_{suffix}", events.append)
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    item = news_response[0] if source == "news" else notices_response[1]
    changed = {**item, "Headline": "Revised headline"}
    filtered = {**changed, "Area": []}
    for snapshot in ([item], [changed], [filtered], [item], []):
        aioclient_mock.clear_requests()
        aioclient_mock.get(url, json=snapshot)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.last_update_success

    assert [event.data["reason"] for event in events] == [
        "new",
        "updated",
        "filtered_out",
        "new",
        "not_in_feed",
    ]
    for event in events:
        assert event.data["config_entry_id"] == entry.entry_id
        assert event.data["source"] == source
        assert event.data["environment"] == "production"
        assert event.data["incident_id"] is None
        assert event.data["identifier"] == events[0].data["identifier"]
        assert event.data["confirmed"] is (event.data["reason"] in ("new", "updated"))
    revisions = [event.data["revision"] for event in events]
    assert revisions[0] != revisions[1]
    assert revisions[1] == revisions[2]
    assert revisions[0] == revisions[3] == revisions[4]


@pytest.mark.parametrize(
    ("source", "suffix", "model", "fixture"),
    [
        ("news", "news", NewsItem, "news_response"),
        ("notices", "notice", NoticeItem, "notices_response"),
    ],
)
async def test_history_upgrade_keeps_membership_without_mass_updates(
    hass: HomeAssistant, request: pytest.FixtureRequest, source, suffix, model, fixture
) -> None:
    """Different hash formats are incomparable, but IDs are still comparable."""
    original, new = (
        model.from_api(item) for item in request.getfixturevalue(fixture)[:2]
    )
    store = Store(hass, 1, f"{DOMAIN}.upgrade.content_events")
    old_items = {original.identifier: "a" * 64, "gone": "b" * 64}
    await store.async_save({source: {"scope": "same", "items": old_items}})
    events: list[Event] = []

    @callback
    def record(event: Event) -> None:
        # Observe dispatch order without racing two executor jobs.
        events.append(event)

    for verb in ("new", "updated", "removed"):
        hass.bus.async_listen(f"krisinformation_{verb}_{suffix}", record)

    for _ in range(2):
        tracker = ContentEventTracker(hass, "upgrade")
        await tracker.async_load()
        await tracker.async_process(source, (original, new), scope="same")
        await hass.async_block_till_done()
        assert tracker.storage_healthy
        assert [(e.data["reason"], e.data["identifier"]) for e in events] == [
            ("new", new.identifier),
            ("not_in_feed", "gone"),
        ]
        assert (await store.async_load())[source]["version"] == 2

    updated = replace(original, headline="Edited")
    await tracker.async_process(source, (updated, new), scope="same")
    await hass.async_block_till_done()
    assert [e.data["reason"] for e in events] == ["new", "not_in_feed", "updated"]


async def test_unknown_revision_scheme_is_preserved(
    hass: HomeAssistant, news_response: list[dict[str, Any]]
) -> None:
    """Do not overwrite a future version or synthesize an update."""
    store = Store(hass, 1, f"{DOMAIN}.future.content_events")
    payload = {"news": {"scope": "same", "items": {}, "version": 3}}
    await store.async_save(payload)
    tracker = ContentEventTracker(hass, "future")
    await tracker.async_load()
    events: list[Event] = []
    hass.bus.async_listen(EVENT_NEW_NEWS, events.append)
    await tracker.async_process(
        "news", (NewsItem.from_api(news_response[0]),), scope="same"
    )
    await hass.async_block_till_done()
    assert not tracker.storage_healthy
    assert await store.async_load() == payload
    assert not events
