"""Verify upgrades through Home Assistant's config entry and registry APIs."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
    TEST_BASE_URL,
)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
async def test_upgrade_preserves_settings_and_entity_contracts(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    version: int,
) -> None:
    """Load each saved schema, including the v3 split between data and options."""
    location = {"name": "Beredskap", "municipality": "Göteborg"}
    data = dict(location)
    options: dict[str, Any] = {}
    if version >= 2:
        options.update(
            language="en-US", severity_min="Severe", include_update_cancel=True
        )
    if version == 3:
        data.update(api_environment="test", language="sv-SE")
    if version >= 4:
        options.update(
            api_environment="test",
            include_news=True,
            include_notices=True,
            max_items=3,
            include_national=False,
        )
    if version == 5:
        options["include_smhi_weather_warnings"] = False

    entry = MockConfigEntry(
        domain=DOMAIN, title="Mitt område", data=data, options=options, version=version
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(
        TEST_BASE_URL if version >= 3 else PRODUCTION_BASE_URL, json=empty_response
    )
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 5
    assert entry.title == "Mitt område"
    assert entry.data == location
    assert entry.options["api_environment"] == (
        "test" if version >= 3 else "production"
    )
    assert entry.options["language"] == ("en-US" if version >= 2 else "sv-SE")
    assert entry.options["severity_min"] == ("Severe" if version >= 2 else "Minor")
    assert entry.options["include_update_cancel"] is (version >= 2)
    assert entry.options["include_smhi_weather_warnings"] is (version < 5)
    assert entry.options["max_items"] == (3 if version >= 4 else 10)
    assert entry.options["include_national"] is (version < 4)

    registry = er.async_get(hass)
    for domain, suffix, source, expected in (
        ("sensor", "vma_count", "vma", "0"),
        ("binary_sensor", "vma_active", "vma", "off"),
        ("sensor", "news", "content", "0"),
        ("sensor", "notices", "content", "0"),
    ):
        unique_id = f"krisinformation_{entry.entry_id}_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        entity = registry.async_get(entity_id)
        assert entity is not None and entity.config_entry_id == entry.entry_id
        assert entity.device_id is not None
        device = dr.async_get(hass).async_get(entity.device_id)
        assert device is not None
        assert (DOMAIN, f"{entry.entry_id}_{source}") in device.identifiers
        state = hass.states.get(entity_id)
        assert state is not None and state.state == expected


async def test_two_entries_keep_custom_registry_ids_and_names_after_reload(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
) -> None:
    """Migrate two entries for the same municipality without merging user settings."""
    aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[])
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    original_devices = {}
    original_entities = {}
    for key in ("home", "work"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={"name": "Krisinformation", "municipality": "Göteborg"},
            entry_id=key,
            version=3,
        )
        entry.add_to_hass(hass)
        device = devices.async_get_or_create(
            config_entry_id=key, identifiers={(DOMAIN, f"goteborg_{key}")}
        )
        devices.async_update_device(device.id, name_by_user=f"Radio {key}")
        original_devices[key] = device.id
        for domain, legacy, suffix in (
            ("sensor", "sensor", "count"),
            ("binary_sensor", "active", "active"),
        ):
            entity = entities.async_get_or_create(
                domain,
                DOMAIN,
                f"krisinformation_{legacy}_goteborg_{key}",
                config_entry=entry,
                device_id=device.id,
                suggested_object_id=f"goteborg_{key}",
            )
            updated = entities.async_update_entity(
                entity.entity_id,
                new_entity_id=f"{domain}.custom_{key}",
                name=f"VMA {key} {suffix}",
            )
            original_entities[key, suffix] = updated

        assert await hass.config_entries.async_setup(key)
        await hass.async_block_till_done()

    assert await hass.config_entries.async_reload("home")
    await hass.async_block_till_done()

    for key, device_id in original_devices.items():
        device = devices.async_get(device_id)
        assert device is not None
        assert device.name_by_user == f"Radio {key}"
        assert device.identifiers == {(DOMAIN, f"{key}_vma")}
    for (key, suffix), original in original_entities.items():
        entity = entities.async_get(original.entity_id)
        assert entity is not None
        assert entity.id == original.id
        assert entity.name == original.name
        assert entity.config_entry_id == key
        assert entity.device_id == original_devices[key]
        assert entity.unique_id == f"krisinformation_{key}_vma_{suffix}"
        state = hass.states.get(original.entity_id)
        assert state is not None
        assert state.state == ("off" if suffix == "active" else "0")
