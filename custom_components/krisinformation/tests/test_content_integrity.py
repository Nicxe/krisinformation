"""Verify the sensor, automation and saved history see the same content."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    EVENT_NEW_NEWS,
    EVENT_NEW_NOTICE,
    EVENT_REMOVED_NEWS,
    EVENT_REMOVED_NOTICE,
    EVENT_UPDATED_NEWS,
    EVENT_UPDATED_NOTICE,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    NEWS_UPDATE_INTERVAL_SECONDS,
    NOTICES_UPDATE_INTERVAL_SECONDS,
    PRODUCTION_BASE_URL,
)
from custom_components.krisinformation.helpers import news_unique_id, notices_unique_id

_NEWS_EVENTS = (EVENT_NEW_NEWS, EVENT_UPDATED_NEWS, EVENT_REMOVED_NEWS)
_NOTICE_EVENTS = (EVENT_NEW_NOTICE, EVENT_UPDATED_NOTICE, EVENT_REMOVED_NOTICE)


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep the automation integration's blueprints in the test directory."""
    return hass_tmp_config_dir


@pytest.fixture
def content_events(hass: HomeAssistant) -> list[Event]:
    """Observe the entire lifecycle, including any unexpected removals."""
    events: list[Event] = []
    for event_type in (*_NEWS_EVENTS, *_NOTICE_EVENTS):
        hass.bus.async_listen(event_type, events.append)
    return events


@pytest.fixture
def poll(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict,
    freezer,
):
    """Set up one entry, then advance its scheduled polls with new responses."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        options={"include_news": True, "include_notices": True},
        version=5,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    history = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.content_events")
    interval = max(NEWS_UPDATE_INTERVAL_SECONDS, NOTICES_UPDATE_INTERVAL_SECONDS)

    async def fetch(source: str, items: list[dict]) -> tuple[State, dict]:
        news = source == "news"
        aioclient_mock.clear_requests()
        aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
        aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=items if news else [])
        aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[] if news else items)
        if entry.state is ConfigEntryState.NOT_LOADED:
            assert await hass.config_entries.async_setup(entry.entry_id)
        else:
            freezer.tick(timedelta(seconds=interval + 1))
            async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        endpoint = KRISINFORMATION_NEWS_URL if news else KRISINFORMATION_NOTICES_URL
        requests = [
            url
            for _, url, _, _ in aioclient_mock.mock_calls
            if str(url.with_query(None)) == endpoint
        ]
        assert requests, "expected a fresh response for the sensor under test"
        if news:
            assert all(url.query["includeTest"] == "false" for url in requests)
        unique_id = news_unique_id if news else notices_unique_id
        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, unique_id(entry.entry_id)
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        saved = await history.async_load()
        assert saved is not None
        return state, saved[source]["items"]

    return fetch


async def test_unrequested_test_news_never_reach_automations(
    hass: HomeAssistant,
    poll,
    content_events: list[Event],
    news_response: list[dict],
) -> None:
    """A provider ignoring includeTest=false must not notify or seed test IDs."""
    calls = async_mock_service(hass, "test", "notify")
    automation = {
        "alias": "Record content notifications locally",
        "mode": "queued",
        "triggers": [{"trigger": "event", "event_type": list(_NEWS_EVENTS)}],
        "actions": [
            {
                "action": "test.notify",
                "data": {"identifier": "{{ trigger.event.data.identifier }}"},
            }
        ],
    }
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()

    original, added = news_response
    exercise = {**added, "IsTest": True, "Push": True}
    state, baseline = await poll("news", [exercise, original])
    assert state.state == "1"
    assert state.attributes["latest"]["identifier"] == original["Identifier"]
    assert set(baseline) == {original["Identifier"]}

    changed_test = {**exercise, "Headline": "Revised exercise"}
    another_test = {**exercise, "Identifier": "exercise-2", "ContentId": 202}
    state, saved = await poll("news", [original, changed_test, another_test])
    assert state.state == "1"
    assert saved == baseline
    assert not calls and not content_events

    # Once published for real, this ID is new, even if it appeared in an exercise.
    revised = {**original, "Headline": "Revised article"}
    for items in ([another_test, revised, added], [added, revised]):
        state, saved = await poll("news", items)
        assert state.state == "2"
        assert all(not item["is_test"] for item in state.attributes["items"])
        assert set(saved) == {"news-older", "news-newer"}
        assert sorted((e.event_type, e.data["identifier"]) for e in content_events) == [
            (EVENT_NEW_NEWS, "news-newer"),
            (EVENT_UPDATED_NEWS, "news-older"),
        ]
        assert sorted(call.data["identifier"] for call in calls) == [
            "news-newer",
            "news-older",
        ]


@pytest.mark.parametrize(
    ("source", "timestamp", "updated"),
    [
        ("news", "Updated", EVENT_UPDATED_NEWS),
        ("notices", "ChangedDate", EVENT_UPDATED_NOTICE),
    ],
)
async def test_duplicate_revisions_and_conflicting_latest_recovery(
    poll,
    content_events: list[Event],
    news_response: list[dict],
    notices_response: list[dict],
    source: str,
    timestamp: str,
    updated: str,
) -> None:
    """Only unambiguous snapshots can replace an existing comparison baseline."""
    original, other = news_response if source == "news" else notices_response
    latest = {**original, timestamp: "2026-08-22T13:00:00Z", "Headline": "Latest"}
    for pair in ([latest, original], [original, latest]):
        state, baseline = await poll(source, [other, *pair])
        assert state.state == "2"
        assert len(state.attributes["items"]) == len(baseline) == 2
        assert state.attributes["latest"]["headline"] == "Latest"
        assert not content_events

    revised = {**latest, timestamp: "2026-08-23T13:00:00Z", "Headline": "Revised"}
    conflict = {**revised, "Headline": "Conflicting revision"}
    # An incomplete snapshot would otherwise also remove the unrelated second ID.
    for pair in ([revised, conflict], [conflict, revised]):
        state, saved = await poll(source, [original, *pair])
        assert state.state == "unavailable"
        assert saved == baseline
        assert not content_events

    for pair in ([latest, revised], [revised, latest]):
        state, saved = await poll(source, [other, *pair])
        assert state.state == "2"
        assert state.attributes["latest"]["headline"] == "Revised"
        assert saved.keys() == baseline.keys()
        assert [
            (event.event_type, event.data["headline"]) for event in content_events
        ] == [(updated, "Revised")]
