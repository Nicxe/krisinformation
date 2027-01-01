"""Verify event identity, confirmation and language changes through HA's bus."""

from __future__ import annotations

import pytest
from homeassistant.core import Event, HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import CAP_EVENTS, VmaFeed, followup, snapshot


def _event_name(environment: str, reason: str) -> str:
    prefix = "krisinformation_test" if environment == "test" else "krisinformation"
    return f"{prefix}_{reason}_alert"


@pytest.fixture(params=["production", "test"])
def feed(
    request: pytest.FixtureRequest,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> VmaFeed:
    """Observe all names in both environments to catch accidental replays."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_config_entry.data),
        options={**mock_config_entry.options, "api_environment": request.param},
        version=mock_config_entry.version,
    )
    result = VmaFeed(hass, aioclient_mock, entry)
    for environment in ("production", "test"):
        for reason in (
            "new",
            "updated",
            "canceled",
            "missing",
            "expired",
            "translated",
        ):
            name = _event_name(environment, reason)
            if name not in CAP_EVENTS:
                result.listen(name)
    return result


def _assert_context(feed: VmaFeed, event: Event, reason: str) -> None:
    environment = feed.entry.options["api_environment"]
    assert event.event_type == _event_name(environment, reason)
    data = event.data
    assert data["config_entry_id"] == feed.entry.entry_id
    assert data["source"] == "vma"
    assert data["environment"] == environment
    assert data["incident_id"] == "incident-a"
    assert data["reason"] == reason
    assert isinstance(data["revision"], str) and data["revision"].strip()


async def test_confirmed_revisions(feed: VmaFeed, cap_alert: dict) -> None:
    """An explicit cancellation remains distinguishable from a missing alert."""
    update = followup(cap_alert, "Update", "message-a2", "2026-12-01T10:01:00Z")
    cancel = followup(update, "Cancel", "message-a3", "2026-12-01T10:02:00Z")
    await feed.start(snapshot())
    for message in (cap_alert, update, cancel):
        await feed.poll(snapshot(message))
        await feed.poll(snapshot(message))
    await feed.poll(snapshot())

    for event, reason in zip(feed.events, ("new", "updated", "canceled"), strict=True):
        _assert_context(feed, event, reason)
        assert event.data["confirmed"] is True
    assert len({event.data["revision"] for event in feed.events}) == 3


@pytest.mark.parametrize(
    "reason,retained",
    [("missing", False), ("expired", True), ("expired", False)],
)
async def test_unconfirmed_end_only_once(
    feed: VmaFeed, cap_alert: dict, freezer, reason: str, retained: bool
) -> None:
    """A missing or expired record never notifies listeners of an all-clear."""
    await feed.start(snapshot(cap_alert))
    result = snapshot()
    if reason == "expired":
        expiry = cap_alert["info"][0]["expires"]
        freezer.move_to(expiry)
        result = (
            snapshot(cap_alert, timestamp=expiry)
            if retained
            else snapshot(timestamp=expiry)
        )
    await feed.poll(result)
    await feed.poll(result)
    assert feed.coordinator.last_update_success
    (event,) = feed.events
    _assert_context(feed, event, reason)
    assert event.data["confirmed"] is False


async def test_late_requested_language_is_a_distinct_revision(
    feed: VmaFeed, cap_alert: dict
) -> None:
    """Notify a translation once without replaying the initial announcement."""
    english = {**cap_alert["info"][0], "language": "en-US", "description": "Example."}
    original = {**cap_alert, "info": [english]}
    translated = {**cap_alert, "info": [english, cap_alert["info"][0]]}
    await feed.start(snapshot())
    await feed.poll(snapshot(original))
    await feed.poll(snapshot(translated))
    await feed.poll(snapshot(translated))

    await feed.poll(snapshot(original))
    await feed.poll(snapshot(translated))
    initial, translation = feed.events
    _assert_context(feed, initial, "new")
    _assert_context(feed, translation, "translated")
    assert initial.data["info"]["language"] == "en-US"
    assert translation.data["info"]["language"] == "sv-SE"
    assert translation.data["identifier"] == initial.data["identifier"]
    assert translation.data["revision"] != initial.data["revision"]


async def test_shared_national_events_identify_only_the_originating_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
    notices_response: list[dict],
    mock_config_entry: MockConfigEntry,
) -> None:
    """Two subscribers to the same national items can filter events by entry ID."""
    events: list[Event] = []
    for event_type in ("krisinformation_new_alert", "krisinformation_new_notice"):
        hass.bus.async_listen(event_type, events.append)
    entries = []
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])
    for location in ("Stockholm", "Göteborg"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=f"Private title {location}",
            data={"name": f"Private name {location}", "municipality": location},
            options={**mock_config_entry.options, "include_notices": True},
            version=mock_config_entry.version,
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entries.append(entry)
    assert not events

    cap_alert["info"][0]["area"] = [{"areaDesc": "Sverige", "geocode": []}]
    notice = {
        **notices_response[0],
        "Area": [{"Type": "Country", "Description": "Sverige"}],
    }
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[notice])
    for entry in entries:
        await entry.runtime_data.vma_coordinator.async_refresh()
        await entry.runtime_data.notices_coordinator.async_refresh()
        await hass.async_block_till_done()

    assert len(events) == 4
    assert {
        (e.data["config_entry_id"], e.data["source"], e.data["identifier"])
        for e in events
    } == {
        (entry.entry_id, source, identifier)
        for entry in entries
        for source, identifier in (
            ("vma", cap_alert["identifier"]),
            ("notices", notice["Id"]),
        )
    }
    for event in events:
        for entry in entries:
            assert entry.title not in repr(event.data)
            assert entry.data["name"] not in repr(event.data)
