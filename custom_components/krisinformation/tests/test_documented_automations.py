"""Run the README examples through HA's automation engine without delivering alerts."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import logging
from pathlib import Path
import re

import pytest
import yaml
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_mock_service
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    PRODUCTION_BASE_URL,
)

from .cap import VmaFeed, followup, snapshot

_ACTIVE = "binary_sensor.krisinformation_aktiva_vma_hela_sverige"
_DEMO = "krisinformation_demo_vma"


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep the automation integration's blueprints in a temporary directory."""
    return hass_tmp_config_dir


@pytest.fixture
def examples(mock_config_entry: MockConfigEntry) -> tuple[list[dict], dict]:
    """Read the actual YAML and apply the documented edits to a separate demo."""
    readme = (Path(__file__).parents[3] / "README.md").read_text(encoding="utf-8")
    snippets = re.findall(r"^```yaml\n(.*?)^```$", readme, re.MULTILINE | re.DOTALL)
    automations = [
        yaml.safe_load(
            block.replace("REPLACE_WITH_YOUR_ENTRY_ID", mock_config_entry.entry_id)
        )
        for block in snippets
        if block.startswith("alias:")
    ]
    assert len(automations) == 4
    assert all(item["mode"] == "queued" for item in automations)
    mobile = next(
        item for item in automations if item["alias"] == "Krisinformation new VMA"
    )
    demo = deepcopy(mobile)
    demo["alias"] = "Local demo"
    trigger = demo["triggers"][0]
    trigger["event_type"] = _DEMO
    del trigger["event_data"]
    demo["actions"][0]["action"] = "persistent_notification.create"
    (payload,) = (
        yaml.safe_load(block) for block in snippets if block.startswith("info:")
    )
    return [*automations, demo], payload


@pytest.fixture
async def notifications(
    hass: HomeAssistant, examples: tuple[list[dict], dict]
) -> tuple[list[ServiceCall], list[ServiceCall]]:
    """Keep both example service names so HA renders the unmodified action data."""
    local = async_mock_service(hass, "persistent_notification", "create")
    phone = async_mock_service(hass, "notify", "mobile_app_your_phone")
    assert await async_setup_component(hass, "automation", {"automation": examples[0]})
    await hass.async_block_till_done()
    states = hass.states.async_all("automation")
    assert len(states) == 5 and all(state.state == "on" for state in states)
    assert not local and not phone
    return local, phone


async def _replay_excluded(hass: HomeAssistant, event: Event) -> None:
    """Change one guard at a time, keeping the real message and identity intact."""
    for mismatch in (
        {"config_entry_id": "another_entry"},
        {"environment": "test"},
        {"source": "notices"},
        {"confirmed": False},
    ):
        hass.bus.async_fire(event.event_type, {**event.data, **mismatch})
    await hass.async_block_till_done()


async def test_documented_vma_delivery(
    vma_feed: VmaFeed, cap_alert: dict, notifications
) -> None:
    """Two simultaneous incidents get distinct notifications, updates reuse one."""
    local, phone = notifications
    feed = vma_feed
    await feed.start(snapshot())
    second = deepcopy(cap_alert)
    second.update(identifier="message-b", incidents="incident-b")
    second["info"][0].update(headline="Second warning", description="Second area")
    await feed.poll(snapshot(cap_alert, second))
    prefix = f"vma_{feed.entry.entry_id}_"
    first = cap_alert["info"][0]
    assert sorted((c.data["notification_id"], c.data["message"]) for c in local) == [
        (prefix + "incident-a", first["description"]),
        (prefix + "incident-b", "Second area"),
    ]
    assert sorted((c.data["title"], c.data["message"]) for c in phone) == [
        ("Second warning", "Second area"),
        ("VMA", first["description"]),
    ]
    await _replay_excluded(feed.hass, feed.events[0])
    assert len(local) == len(phone) == 2
    update = followup(cap_alert, "Update", "revised", "2026-12-01T10:02:00Z")
    update["info"][0]["description"] = "Revised instructions"
    await feed.poll(snapshot(second, update))
    assert len(local) == 3 and len(phone) == 2
    assert local[-1].data["notification_id"] == prefix + "incident-a"
    assert local[-1].data["message"] == "Revised instructions"
    await _replay_excluded(feed.hass, feed.events[-1])
    assert len(local) == 3 and len(phone) == 2


async def test_new_warning_after_lag_triggers_both_automations(
    vma_feed: VmaFeed, cap_alert: dict, freezer, examples
) -> None:
    """An unavailable gap would silently break a direct off-to-on trigger."""
    feed = vma_feed
    await feed.start(snapshot())
    hass = feed.hass
    active = next(
        row.entity_id
        for row in er.async_entries_for_config_entry(
            er.async_get(hass), feed.entry.entry_id
        )
        if row.domain == "binary_sensor"
    )
    phone = async_mock_service(hass, "notify", "mobile_app_your_phone")
    state = async_mock_service(hass, "notify", "local_state_test")
    mobile = next(
        item for item in examples[0] if item["alias"] == "Krisinformation new VMA"
    )
    direct = {
        "alias": "Direct activation",
        "triggers": [
            {"trigger": "state", "entity_id": active, "from": "off", "to": "on"}
        ],
        "actions": [
            {"action": "notify.local_state_test", "data": {"message": "active"}}
        ],
    }
    assert await async_setup_component(
        hass, "automation", {"automation": [mobile, direct]}
    )
    await hass.async_block_till_done()
    for minute in (6, 7):
        freezer.move_to(f"2026-12-01T10:0{minute}:00Z")
        await feed.poll(snapshot(timestamp="2026-12-01T10:04:54Z"))
        assert hass.states.get(active).state == "off" and not phone and not state
    freezer.move_to("2026-12-01T10:08:00Z")
    current = snapshot(cap_alert, timestamp="2026-12-01T10:08:00Z")
    await feed.poll(current)
    await feed.poll(current)
    assert hass.states.get(active).state == "on"
    assert len(phone) == len(state) == 1
    assert [event.data["reason"] for event in feed.events] == ["new"]


async def test_documented_automations_ignore_sr_test_feed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    cap_alert: dict,
    notifications,
) -> None:
    """Even Actual on the SR test endpoint must not reach the live actions."""
    local, phone = notifications
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=mock_config_entry.entry_id,
        data=dict(mock_config_entry.data),
        options={**mock_config_entry.options, "api_environment": "test"},
        version=5,
        minor_version=2,
    )
    feed = VmaFeed(hass, aioclient_mock, entry)
    feed.listen("krisinformation_test_new_alert", "krisinformation_test_updated_alert")
    await feed.start(snapshot())
    await feed.poll(snapshot(cap_alert))
    update = followup(cap_alert, "Update", "revised", "2026-12-01T10:02:00Z")
    await feed.poll(snapshot(update))
    assert [event.event_type for event in feed.events] == [
        "krisinformation_test_new_alert",
        "krisinformation_test_updated_alert",
    ]
    assert not local and not phone


async def test_documented_news_delivery(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict],
    empty_response: dict,
    notifications,
) -> None:
    """Only real new articles for the selected installation reach the phone."""
    local, phone = notifications
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "include_news": True}
    )
    aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    events = []
    hass.bus.async_listen("krisinformation_new_news", events.append)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    article, exercise = news_response
    article["Preamble"] = None
    exercise["IsTest"] = True
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[exercise, article])
    await entry.runtime_data.news_coordinator.async_refresh()
    await hass.async_block_till_done()
    (event,) = events
    (call,) = phone
    assert call.data["title"] == article["Headline"]
    assert call.data["message"] == article["PushMessage"]
    assert call.data["data"]["url"] == "https://www.krisinformation.se/"
    await _replay_excluded(hass, event)
    assert len(phone) == 1 and not local


async def test_documented_state_transition(hass: HomeAssistant, notifications) -> None:
    """Both ends of a direct on-to-off transition must belong to production."""
    local, phone = notifications
    for before, after in (
        ("test", "test"),
        ("production", "test"),
        ("test", "production"),
        (None, "production"),
    ):
        hass.states.async_set(_ACTIVE, "on", {"environment": before} if before else {})
        hass.states.async_set(_ACTIVE, "off", {"environment": after})
        await hass.async_block_till_done()
        assert not local and not phone
    for state in ("on", "unavailable", "off"):
        hass.states.async_set(_ACTIVE, state, {"environment": "production"})
        await hass.async_block_till_done()
    assert not local and not phone
    for state in ("on", "off"):
        hass.states.async_set(_ACTIVE, state, {"environment": "production"})
        await hass.async_block_till_done()
    (call,) = local
    assert call.data["title"] == "Krisinformation" and call.data["message"]
    assert not phone


async def test_documented_demo_is_local(
    hass: HomeAssistant, examples, notifications
) -> None:
    """A demo event cannot activate the production mobile or VMA triggers."""
    local, phone = notifications
    payload = examples[1]
    hass.bus.async_fire(_DEMO, payload)
    await hass.async_block_till_done()
    (call,) = local
    assert call.data["title"] == payload["info"]["headline"]
    assert call.data["message"] == payload["info"]["description"]
    assert not phone


@pytest.mark.parametrize("source", ["news", "vma"])
@pytest.mark.parametrize(
    "size,blocked",
    [(1, True), (10, True), (12, True), (50, True), (51, True), (12, False)],
)
async def test_mobile_notification_queue(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    examples,
    news_response: list[dict],
    cap_alert: dict,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    size: int,
    blocked: bool,
) -> None:
    """Hold the first local service call until HA has handled the whole burst."""
    news = source == "news"
    event_type = "krisinformation_new_news" if news else "krisinformation_new_alert"
    (automation,) = [
        a for a in examples[0] if a["triggers"][0].get("event_type") == event_type
    ]
    calls = async_mock_service(hass, "notify", "mobile_app_your_phone")
    events = []
    started = asyncio.Event()
    release = asyncio.Event()

    registry = type(hass.services)
    original = registry.async_call

    async def delay_return(self, domain, service, *args, **kwargs):
        result = await original(self, domain, service, *args, **kwargs)
        if self is hass.services and (domain, service) == (
            "notify",
            "mobile_app_your_phone",
        ):
            started.set()
            if blocked:
                await release.wait()
        return result

    @callback
    def observe(event: Event) -> None:
        events.append(event)

    def rejected() -> int:
        return sum(
            "Maximum number of runs exceeded" in record.getMessage()
            and record.levelno == logging.WARNING
            for record in caplog.records
        )

    monkeypatch.setattr(registry, "async_call", delay_return)
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()
    (state,) = hass.states.async_all("automation")
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "include_news": news}
    )
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    if news:
        aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    hass.bus.async_listen(event_type, observe)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not calls and not events
    labels = [f"item-{n:02}" for n in range(size)]
    aioclient_mock.clear_requests()
    if news:
        rows = [
            {**news_response[0], "Identifier": label, "Headline": label}
            for label in labels
        ]
        aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=rows)
        coordinator = entry.runtime_data.news_coordinator
    else:
        messages = [
            {
                **cap_alert,
                "incidents": label,
                "identifier": label,
                "info": [{**cap_alert["info"][0], "headline": label}],
            }
            for label in labels
        ]
        aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(*messages))
        coordinator = entry.runtime_data.vma_coordinator
    caplog.clear()
    try:
        async with asyncio.timeout(5):
            await coordinator.async_refresh()
            await started.wait()
            if blocked:
                while (
                    hass.states.get(state.entity_id).attributes["current"] + rejected()
                    < size
                ):
                    await asyncio.sleep(0)
                assert hass.states.get(state.entity_id).attributes["current"] == min(
                    size, 50
                )
                assert [call.data["title"] for call in calls] == labels[:1]
    finally:
        release.set()
        await hass.async_block_till_done()
    assert [event.data["identifier"] for event in events] == labels
    assert hass.states.get(state.entity_id).attributes["current"] == 0
    assert [call.data["title"] for call in calls] == labels[:50]
    assert rejected() == max(0, size - 50)
    assert automation["max"] == 50 and automation["max_exceeded"] == "warning"
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 2
    assert len(events) == size and len(calls) == min(size, 50)
    assert rejected() == max(0, size - 50)
