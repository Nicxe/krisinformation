"""Verify optional card startup against Home Assistant resource collections."""

from __future__ import annotations

import asyncio
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace.const import (
    LOVELACE_DATA,
    MODE_STORAGE,
    MODE_YAML,
)
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.components.lovelace.resources import (
    ResourceStorageCollection,
    ResourceYAMLCollection,
)
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, flush_store
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation import frontend
from custom_components.krisinformation.card_files import PreparedCard
from custom_components.krisinformation.const import (
    CARD_CANONICAL_BASE_URL,
    CARD_FILENAME,
    CARD_LEGACY_BASE_URL,
    DOMAIN,
    FRONTEND_DATA_KEY,
    PRODUCTION_BASE_URL,
)

from .cap import snapshot


def _storage(hass: HomeAssistant) -> ResourceStorageCollection:
    dashboard = AsyncMock(spec=LovelaceStorage)
    dashboard.async_load.return_value = {}
    resources = ResourceStorageCollection(hass, dashboard)
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_STORAGE,
        dashboards={},
        resources=resources,
        yaml_dashboards={},
    )
    return resources


def _done(hass: HomeAssistant) -> bool:
    return hass.data.get(FRONTEND_DATA_KEY, {}).get("setup_done") is True


@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError])
async def test_card_file_error_does_not_block_vma(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    cap_alert: dict,
    monkeypatch: pytest.MonkeyPatch,
    error: type[OSError],
) -> None:
    """Keep both VMA entities live even if the bundle cannot be prepared."""
    resources = _storage(hass)
    calls = []

    def fail(target: Path) -> PreparedCard:
        calls.append((target, get_ident()))
        raise error("Card unavailable")

    monkeypatch.setattr(frontend, "prepare_card", fail)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    entry = mock_config_entry
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert calls
    for target, thread in calls:
        assert target == Path(hass.config.path("www")) / CARD_FILENAME
        assert thread != get_ident()
    assert not _done(hass)
    assert not resources.async_items()
    registry = er.async_get(hass)
    for domain, suffix, expected in (
        ("sensor", "count", "1"),
        ("binary_sensor", "active", "on"),
    ):
        unique_id = f"{DOMAIN}_{entry.entry_id}_vma_{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        assert hass.states.is_state(entity_id, expected)


@pytest.mark.parametrize("created_www", [False, True])
async def test_concurrent_startup_registers_one_served_module(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    created_www: bool,
) -> None:
    """Register the bundled path for a first boot where /local is not mounted."""
    source = tmp_path / CARD_FILENAME
    resources = _storage(hass)
    register = AsyncMock()
    monkeypatch.setattr(
        hass, "http", SimpleNamespace(async_register_static_paths=register)
    )
    threads = []

    def prepare(target: Path) -> PreparedCard:
        threads.append(get_ident())
        return PreparedCard(source=source, cache_key="current", created_www=created_www)

    monkeypatch.setattr(frontend, "prepare_card", prepare)
    await asyncio.gather(
        frontend.async_setup_frontend(hass), frontend.async_setup_frontend(hass)
    )
    await hass.async_block_till_done()

    assert len(threads) == 1 and threads[0] != get_ident()
    assert _done(hass)
    (resource,) = resources.async_items()
    assert resource["type"] == "module"
    if created_www:
        register.assert_awaited_once_with(
            [StaticPathConfig(CARD_CANONICAL_BASE_URL, str(source), False)]
        )
        assert resource["url"] == f"{CARD_CANONICAL_BASE_URL}?v=current"
    else:
        register.assert_not_awaited()
        assert resource["url"] == f"{CARD_LEGACY_BASE_URL}?v=current"
    await flush_store(resources.store)


async def test_late_lovelace_setup_retries_without_duplicate_resources(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Wait for Lovelace, even if a frontend event arrives at the same time."""
    card = PreparedCard(tmp_path / CARD_FILENAME, "stable", False)
    monkeypatch.setattr(frontend, "prepare_card", lambda target: card)
    await frontend.async_setup_frontend(hass)
    assert not _done(hass)

    resources = _storage(hass)
    for component in ("lovelace", "frontend"):
        hass.bus.async_fire(EVENT_COMPONENT_LOADED, {"component": component})
    await hass.async_block_till_done()
    assert _done(hass)
    (resource,) = resources.async_items()
    assert resource["url"] == f"{CARD_LEGACY_BASE_URL}?v=stable"
    await flush_store(resources.store)


async def test_first_boot_waits_for_http_before_publishing_resource(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep the original first-boot decision while waiting for a static route."""
    resources = _storage(hass)
    card = PreparedCard(tmp_path / CARD_FILENAME, "stable", True)
    monkeypatch.setattr(frontend, "prepare_card", lambda target: card)
    monkeypatch.setattr(hass, "http", None)
    await frontend.async_setup_frontend(hass)
    assert not _done(hass)
    assert not resources.async_items()

    register = AsyncMock()
    monkeypatch.setattr(
        hass, "http", SimpleNamespace(async_register_static_paths=register)
    )
    hass.bus.async_fire(EVENT_COMPONENT_LOADED, {"component": "http"})
    await hass.async_block_till_done()
    assert _done(hass)
    register.assert_awaited_once_with(
        [StaticPathConfig(CARD_CANONICAL_BASE_URL, str(card.source), False)]
    )
    (resource,) = resources.async_items()
    assert resource["url"] == f"{CARD_CANONICAL_BASE_URL}?v=stable"
    await flush_store(resources.store)


async def test_yaml_resources_are_left_to_the_user(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Never rewrite YAML-managed card versions or unrelated resources."""
    card = PreparedCard(tmp_path / CARD_FILENAME, "current", False)
    monkeypatch.setattr(frontend, "prepare_card", lambda target: card)
    original = [
        {"type": "module", "url": f"{CARD_LEGACY_BASE_URL}?v=user"},
        {"type": "module", "url": "/local/user.js"},
    ]
    resources = ResourceYAMLCollection([dict(item) for item in original])
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_YAML, dashboards={}, resources=resources, yaml_dashboards={}
    )
    await frontend.async_setup_frontend(hass)
    await hass.async_block_till_done()
    assert resources.async_items() == original


async def test_resource_update_can_recover_after_failure(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed update must not mark the resource as synchronized or create another."""
    card = PreparedCard(tmp_path / CARD_FILENAME, "current", False)
    monkeypatch.setattr(frontend, "prepare_card", lambda target: card)
    resources = _storage(hass)
    original = await resources.async_create_item(
        {"res_type": "module", "url": f"{CARD_LEGACY_BASE_URL}?v=old"}
    )
    with patch.object(
        resources, "async_update_item", side_effect=PermissionError
    ) as update:
        await frontend.async_setup_frontend(hass)
        update.assert_awaited_once()
    assert not _done(hass)
    assert resources.async_items() == [original]

    await frontend.async_setup_frontend(hass)
    assert _done(hass)
    (resource,) = resources.async_items()
    assert resource["id"] == original["id"]
    assert resource["url"] == f"{CARD_LEGACY_BASE_URL}?v=current"
    await flush_store(resources.store)
