"""Verify the registered card command against real entries and mocked sources."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import Mock, call

import pytest
import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
    TEST_BASE_URL,
)

from .cap import CAP_TIME, snapshot

_COMMAND = "krisinformation/card_health"
_SUCCESS = datetime.fromisoformat(CAP_TIME).isoformat()


def _query(hass: HomeAssistant, entity_ids, denied: str | None = None) -> dict:
    """Run HA's registered schema and synchronous handler for this connection."""
    handler, schema = hass.data[websocket_api.DOMAIN][_COMMAND]
    msg = schema({"id": 1, "type": _COMMAND, "entity_ids": entity_ids})
    connection = Mock()
    check = connection.user.permissions.check_entity
    check.side_effect = lambda entity_id, policy: entity_id != denied
    handler(hass, connection, msg)
    assert check.call_args_list == [call(key, POLICY_READ) for key in entity_ids]
    connection.send_result.assert_called_once()
    message_id, result = connection.send_result.call_args.args
    assert message_id == 1
    return result


def _entity(hass: HomeAssistant, entry: MockConfigEntry, source: str) -> str:
    domain = "binary_sensor" if source == "vma_active" else "sensor"
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{DOMAIN}_{entry.entry_id}_{source}"
    )
    assert entity_id is not None
    return entity_id


async def test_last_success_survives_failure_without_refresh(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer
) -> None:
    """An unavailable source keeps its own last success, or null until one exists."""
    freezer.move_to(CAP_TIME)
    aioclient_mock.get(TEST_BASE_URL, json=snapshot())
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, status=503)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Private title",
        data={"name": "Private name", "municipality": "Stockholm"},
        options={
            "include_news": True,
            "include_notices": True,
            "api_environment": "test",
        },
        pref_disable_polling=True,
        version=5,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    count = _entity(hass, entry, "vma_count")
    active = _entity(hass, entry, "vma_active")
    news = _entity(hass, entry, "news")
    notices = _entity(hass, entry, "notices")

    freezer.tick(timedelta(seconds=60))
    aioclient_mock.clear_requests()
    aioclient_mock.get(TEST_BASE_URL, status=503)
    await entry.runtime_data.vma_coordinator.async_refresh()
    assert not entry.runtime_data.vma_coordinator.last_update_success
    aioclient_mock.clear_requests()
    vma = {"last_success_at": _SUCCESS, "environment": "test"}
    assert _query(hass, [count, news, notices]) == {
        count: vma,
        news: {"last_success_at": _SUCCESS, "environment": "production"},
        notices: {"last_success_at": None, "environment": "production"},
    }
    assert _query(hass, [count, active], denied=count) == {active: vma}
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0


async def test_only_enabled_entities_of_the_loaded_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Skip stale, foreign and disabled registrations, including after unload."""
    freezer.move_to(CAP_TIME)
    entry = mock_config_entry
    registry = er.async_get(hass)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    entry.add_to_hass(hass)
    disabled = registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{DOMAIN}_{entry.entry_id}_vma_active",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    count = _entity(hass, entry, "vma_count")
    stale = registry.async_get_or_create(
        "sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_news", config_entry=entry
    )
    foreign = registry.async_get_or_create(
        "sensor", "other", f"{DOMAIN}_{entry.entry_id}_vma_count", config_entry=entry
    )
    wrong_source = registry.async_get_or_create(
        "sensor", DOMAIN, f"{DOMAIN}_{entry.entry_id}_vma_active", config_entry=entry
    )
    assert _query(hass, [stale.entity_id, disabled.entity_id, count]) == {
        count: {"last_success_at": _SUCCESS, "environment": "production"}
    }
    assert (
        _query(hass, [foreign.entity_id, wrong_source.entity_id, "sensor.missing"])
        == {}
    )
    assert _query(hass, [count], denied=count) == {}
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _query(hass, [count]) == {}


@pytest.mark.parametrize(
    "entity_ids", [[], ["sensor.a"] * 4, "sensor.a", ["bad id"], [None]]
)
async def test_card_health_schema(hass: HomeAssistant, entity_ids) -> None:
    """Reject malformed or unbounded requests before reading the registry."""
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(vol.Invalid):
        _query(hass, entity_ids)
