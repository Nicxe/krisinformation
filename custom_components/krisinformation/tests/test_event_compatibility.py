"""Public contracts used by existing automations and dashboards."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import PRODUCTION_BASE_URL
from custom_components.krisinformation.event_tracker import ContentEventTracker
from custom_components.krisinformation.models import NewsItem, NoticeItem


@pytest.mark.parametrize(
    ("source", "suffix", "model", "fixture", "specific_fields"),
    [
        (
            "news",
            "news",
            NewsItem,
            "news_response",
            "push_message published updated web_url language event sender_name is_test push",
        ),
        (
            "notices",
            "notice",
            NoticeItem,
            "notices_response",
            "notice_type mobile_body changed image_caption video_url video_caption "
            "youtube_id sort_order is_smhi_weather_warning layout",
        ),
    ],
)
async def test_content_event_contract(
    hass: HomeAssistant,
    request: pytest.FixtureRequest,
    source,
    suffix,
    model,
    fixture,
    specific_fields,
) -> None:
    """Older triggers use the singular notice event name and plural source."""
    item = model.from_api(request.getfixturevalue(fixture)[0])
    events: list[Event] = []
    names = [
        f"krisinformation_{verb}_{suffix}" for verb in ("new", "updated", "removed")
    ]
    for name in names:
        hass.bus.async_listen(name, events.append)

    tracker = ContentEventTracker(hass, "compatibility")
    await tracker.async_load()
    changed = replace(item, headline="Updated text")
    for snapshot in ((), (item,), (changed,), ()):
        await tracker.async_process(source, snapshot, scope="same")
        await hass.async_block_till_done()

    assert [event.event_type for event in events] == names
    for event in events:
        assert event.data["source"] == source
        assert event.data["identifier"] == item.identifier
    fields = "identifier content_id content_type headline preamble body_text image_url areas links"
    for event, expected in zip(events[:2], (item, changed), strict=True):
        payload = expected.as_dict()
        for key in (fields + " " + specific_fields).split():
            assert event.data[key] == payload[key]
        assert isinstance(event.data["headline"], str)
        assert isinstance(event.data["areas"], list)
        assert isinstance(event.data["links"], list)


async def test_alert_event_contract(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    single_alert_response: dict[str, Any],
) -> None:
    """Exercise all three public VMA event names via the actual HTTP consumer."""
    events: list[Event] = []
    names = [
        "krisinformation_new_alert",
        "krisinformation_updated_alert",
        "krisinformation_canceled_alert",
    ]
    for name in names:
        hass.bus.async_listen(name, events.append)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert not events

    original = single_alert_response["alerts"][0]
    previous = None
    for index, kind in enumerate(("Alert", "Update", "Cancel")):
        message = {
            **original,
            "identifier": f"cap-{index}",
            "msgType": kind,
            "sent": f"2024-01-15T1{index}:00:00+01:00",
            "references": previous,
        }
        aioclient_mock.clear_requests()
        aioclient_mock.get(
            PRODUCTION_BASE_URL, json={**single_alert_response, "alerts": [message]}
        )
        await mock_config_entry.runtime_data.vma_coordinator.async_refresh()
        await hass.async_block_till_done()
        assert [event.event_type for event in events] == names[: index + 1]
        data = events[-1].data
        for key in "identifier sender status msgType scope references note incidents sent".split():
            assert data[key] == message[key]
        info = data["info"]
        assert info["headline"] == original["info"][0]["headline"]
        assert info["language"] == "sv-SE"
        for key in ("parameters", "resource", "area"):
            assert isinstance(info[key], list)
        assert (
            set(
                "category event responseType urgency severity certainty effective onset expires "
                "description instruction contact senderName web".split()
            )
            <= info.keys()
        )
        previous = f"{message['sender']},{message['identifier']},{message['sent']}"
