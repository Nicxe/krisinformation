"""Protect name-only production automations from SR test traffic."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    PRODUCTION_BASE_URL,
    TEST_BASE_URL,
)

from .cap import CAP_EVENTS, VmaFeed, followup, snapshot

TEST_EVENTS = (
    "krisinformation_test_new_alert",
    "krisinformation_test_updated_alert",
    "krisinformation_test_canceled_alert",
)


@pytest.fixture
def feed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry_include_updates: MockConfigEntry,
    environment: str,
) -> VmaFeed:
    """Observe both event namespaces, including optional message history."""
    template = mock_config_entry_include_updates
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(template.data),
        options={**template.options, "api_environment": environment},
        version=template.version,
    )
    result = VmaFeed(hass, aioclient_mock, entry)
    result.listen(*TEST_EVENTS)
    return result


def _assert_exposure(
    feed: VmaFeed, environment: str, *messages: dict, history: tuple = ()
) -> None:
    """Even an empty list must tell a test dashboard which source it represents."""
    registry = er.async_get(feed.hass)
    for domain, suffix, expected in (
        ("sensor", "count", str(len(messages))),
        ("binary_sensor", "active", "on" if messages else "off"),
    ):
        unique_id = f"{DOMAIN}_{feed.entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = feed.hass.states.get(entity_id)
        assert state is not None and state.state == expected
        assert state.attributes["environment"] == environment
        for key, records in (("alerts", messages), ("messages", history)):
            assert sorted(m["identifier"] for m in state.attributes[key]) == sorted(
                m["identifier"] for m in records
            )


@pytest.mark.parametrize(
    "environment,status,expected_events",
    (
        ("production", "Actual", CAP_EVENTS),
        ("test", "Actual", TEST_EVENTS),
        ("test", "Exercise", TEST_EVENTS),
    ),
)
async def test_public_alerts_use_only_their_environment(
    feed: VmaFeed,
    cap_alert: dict,
    environment: str,
    status: str,
    expected_events: tuple[str, ...],
) -> None:
    """A test endpoint can return Actual, including on an explicit all-clear."""
    alert = {**cap_alert, "status": status}
    update = followup(alert, "Update", "revised", "2026-12-01T10:01:00Z")
    cancel = followup(update, "Cancel", "closed", "2026-12-01T10:02:00Z")
    await feed.start(snapshot())
    _assert_exposure(feed, environment)

    await feed.poll(snapshot(alert))
    _assert_exposure(feed, environment, alert)
    await feed.poll(snapshot(update))
    _assert_exposure(feed, environment, update, history=(update,))
    await feed.poll(snapshot(cancel))
    _assert_exposure(feed, environment, history=(cancel,))

    assert tuple(event.event_type for event in feed.events) == expected_events
    for event in feed.events:
        assert event.data["status"] == status
        if environment == "test":
            assert event.data["environment"] == "test"


@pytest.mark.parametrize("environment", ["production", "test"])
async def test_excluded_messages_cannot_override_public_incidents(
    feed: VmaFeed, cap_alert: dict, environment: str
) -> None:
    """Hidden alerts, updates and cancellations cannot surface in either list."""
    hidden = [
        {"status": "System"},
        {"status": "Test"},
        {"status": "Draft"},
        {"scope": "Restricted"},
        {"scope": "Private"},
    ]
    if environment == "production":
        hidden.append({"status": "Exercise"})
    else:
        hidden.append({"status": "Exercise", "scope": "Private"})
    await feed.start(snapshot())
    blocked = [
        {**cap_alert, **fields, "identifier": f"hidden-{i}", "incidents": f"other-{i}"}
        for i, fields in enumerate(hidden)
    ]
    await feed.poll(snapshot(*blocked))
    _assert_exposure(feed, environment)
    assert not feed.events

    await feed.poll(snapshot(cap_alert))
    for kind in ("Update", "Cancel"):
        revisions = [
            {
                **followup(cap_alert, kind, f"{kind}-{i}", "2026-12-01T10:01:00Z"),
                **fields,
            }
            for i, fields in enumerate(hidden)
        ]
        await feed.poll(snapshot(cap_alert, *revisions))
        _assert_exposure(feed, environment, cap_alert)
    events = TEST_EVENTS if environment == "test" else CAP_EVENTS
    assert [event.event_type for event in feed.events] == [events[0]]


async def test_unknown_severity_remains_visible_with_severe_minimum(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry_severity_severe: MockConfigEntry,
    cap_alert: dict,
) -> None:
    """Unknown severity cannot safely be classified below the threshold."""
    feed = VmaFeed(hass, aioclient_mock, mock_config_entry_severity_severe)
    await feed.start(snapshot())
    cap_alert["info"][0]["severity"] = "Unknown"
    await feed.poll(snapshot(cap_alert))
    _assert_exposure(feed, "production", cap_alert)
    assert [e.event_type for e in feed.events] == [CAP_EVENTS[0]]
    assert feed.events[0].data["info"]["severity"] == "Unknown"


async def test_options_switch_resets_event_baseline(
    vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Switch both ways with the same incident ID and no replay across sources."""
    feed = vma_feed
    feed.listen(*TEST_EVENTS)
    await feed.start(snapshot(cap_alert))
    _assert_exposure(feed, "production", cap_alert)
    options = feed.hass.config_entries.options
    for environment, url, events, timestamp in (
        ("test", TEST_BASE_URL, TEST_EVENTS, "2026-12-01T10:03:00Z"),
        ("production", PRODUCTION_BASE_URL, CAP_EVENTS, "2026-12-01T10:04:00Z"),
    ):
        baseline = {**cap_alert, "identifier": environment, "incidents": environment}
        feed.http.clear_requests()
        feed.http.get(url, json=snapshot(baseline, timestamp=timestamp))
        form = await options.async_init(feed.entry.entry_id)
        result = await options.async_configure(
            form["flow_id"], {"api_environment": environment}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await feed.hass.async_block_till_done()
        assert feed.http.call_count == 1
        if environment == "production":
            # Returning to the original source resets the event baseline,
            # but its 10:05 time still rules out the older 10:04 response.
            assert feed.entry.state is ConfigEntryState.SETUP_RETRY
            assert not feed.events
            feed.http.clear_requests()
            feed.http.get(url, json=snapshot(baseline))
            assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
            await feed.hass.async_block_till_done()
            assert feed.http.call_count == 1
        _assert_exposure(feed, environment, baseline)
        assert not feed.events
        feed.url = url
        await feed.poll(snapshot(baseline, cap_alert))
        _assert_exposure(feed, environment, baseline, cap_alert)
        assert [event.event_type for event in feed.events] == [events[0]]
        feed.events.clear()
