"""Verify that event consumers can read the corresponding VMA states."""

from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_mock_service

from custom_components.krisinformation.const import DOMAIN

from .cap import CAP_EVENTS, VmaFeed, followup, snapshot


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep actual Store files and automation blueprints in a disposable directory."""
    return hass_tmp_config_dir


@pytest.fixture
def hass_storage() -> None:
    """Disable the default in-memory storage mock for this module."""


@pytest.mark.parametrize("other_active", [False, True])
async def test_states_are_current_when_vma_events_fire(
    vma_feed: VmaFeed, cap_alert: dict, other_active: bool
) -> None:
    """An event-only automation and one with state conditions must agree."""
    feed = vma_feed
    hass = feed.hass
    other = {**cap_alert, "identifier": "message-b", "incidents": "incident-b"}
    baseline = [other] if other_active else []
    await feed.start(snapshot(*baseline))
    registry = er.async_get(hass)
    prefix = f"{DOMAIN}_{feed.entry.entry_id}_vma_"
    count = registry.async_get_entity_id("sensor", DOMAIN, prefix + "count")
    active = registry.async_get_entity_id("binary_sensor", DOMAIN, prefix + "active")
    assert count and active
    expected = [
        (CAP_EVENTS[0], "2" if other_active else "1", "on"),
        (CAP_EVENTS[2], "1" if other_active else "0", "on" if other_active else "off"),
    ]
    observed = []

    @callback
    def observe(event: Event) -> None:
        # Capture both states synchronously, even if the Store never yields.
        observed.append(
            (
                event.event_type,
                hass.states.get(count).state,
                hass.states.get(active).state,
            )
        )

    by_event = async_mock_service(hass, "test", "event_only")
    by_condition = async_mock_service(hass, "test", "guarded")
    automations = []
    for event_type, total, state in expected:
        hass.bus.async_listen(event_type, observe)
        conditions = [
            {"condition": "state", "entity_id": count, "state": total},
            {"condition": "state", "entity_id": active, "state": state},
        ]
        for service in ("event_only", "guarded"):
            automations.append(
                {
                    "alias": f"{event_type} {service}",
                    "mode": "queued",
                    "triggers": [{"trigger": "event", "event_type": event_type}],
                    "conditions": conditions if service == "guarded" else [],
                    "actions": [
                        {
                            "action": f"test.{service}",
                            "data": {"event": "{{ trigger.event.event_type }}"},
                        }
                    ],
                }
            )
    assert await async_setup_component(hass, "automation", {"automation": automations})
    await hass.async_block_till_done()

    await feed.poll(snapshot(cap_alert, *baseline))
    cancel = followup(cap_alert, "Cancel", "closed", "2026-12-01T10:03:00Z")
    await feed.poll(snapshot(cancel, *baseline))
    # A listener refresh with no new result must never resend the batch.
    feed.coordinator.async_update_listeners()
    await hass.async_block_till_done()

    revision_file = Path(
        hass.config.path(".storage", feed.coordinator._history.store.key)
    )
    assert await hass.async_add_executor_job(revision_file.is_file)
    assert observed == expected
    for calls in (by_event, by_condition):
        assert [call.data["event"] for call in calls] == [CAP_EVENTS[0], CAP_EVENTS[2]]


@pytest.mark.parametrize("disable_count", [False, True])
async def test_events_do_not_require_enabled_entities(
    vma_feed: VmaFeed, cap_alert: dict, disable_count: bool
) -> None:
    """Deliver once on manual refresh without keeping a polling listener alive."""
    feed = vma_feed
    await feed.start(snapshot())
    hass = feed.hass
    registry = er.async_get(hass)
    rows = er.async_entries_for_config_entry(registry, feed.entry.entry_id)
    assert len(rows) == 2
    assert await hass.config_entries.async_unload(feed.entry.entry_id)
    for row in rows:
        if disable_count or row.domain == "binary_sensor":
            registry.async_update_entity(
                row.entity_id, disabled_by=er.RegistryEntryDisabler.USER
            )
    assert await hass.config_entries.async_setup(feed.entry.entry_id)
    await hass.async_block_till_done()
    await feed.poll(snapshot(cap_alert))
    assert len(feed.coordinator._listeners) == int(not disable_count)
    for row in rows:
        state = hass.states.get(row.entity_id)
        if disable_count or row.domain == "binary_sensor":
            # Older Core can retain a restored placeholder while disabled.
            assert state is None or (
                state.state == "unavailable" and state.attributes.get("restored")
            )
        else:
            assert state is not None and state.state == "1"
    await feed.poll(status=503)
    feed.coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert [event.data["reason"] for event in feed.events] == ["new"]
