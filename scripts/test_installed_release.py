"""Exercise an extracted release in an isolated configuration directory."""

import json
import os
from pathlib import Path
import sys

import pytest
from homeassistant import bootstrap
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, flush_store
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

DOMAIN = "krisinformation"
PHASE = os.environ.get("RELEASE_TEST_PHASE")
ROOT = Path.cwd()
CUSTOM_ID = "sensor.local_warnings"
pytestmark = pytest.mark.skipif(not PHASE, reason="Use test_installed_release.sh")


@pytest.fixture
def hass_config_dir() -> str:
    """Keep the installed component, registry files and www under the same root."""
    return str(ROOT)


@pytest.fixture
def hass_storage() -> None:
    """Override the plugin's in-memory storage so a new process can restore it."""


def _identities(hass: HomeAssistant, entry_id: str) -> dict:
    entities = er.async_get(hass)
    return {
        row.unique_id: (row.id, row.entity_id, row.device_id, row.name)
        for row in er.async_entries_for_config_entry(entities, entry_id)
    }


@pytest.mark.parametrize("load_registries", [False])
async def test_installed_release(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    enable_custom_integrations: None,
) -> None:
    """Boot with real HA stores instead of the plugin's non-persistent registries."""
    assert await bootstrap.async_load_base_functionality(hass)
    aioclient_mock.get(
        "https://vmaapi.sr.se/api/v3/alerts",
        json={"timestamp": "2026-12-01T10:05:00Z", "alerts": []},
    )
    aioclient_mock.get(
        "https://api.krisinformation.se/v3/news",
        json=[{"identifier": "release-test", "headline": "Fictional drill"}],
    )
    aioclient_mock.get("https://api.krisinformation.se/v3/notices", json=[])
    events = []
    for reason in ("new", "updated", "removed"):
        hass.bus.async_listen(f"{DOMAIN}_{reason}_news", events.append)

    dashboard = LovelaceStorage(hass, None)
    resources = ResourceStorageCollection(hass, dashboard)
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_STORAGE,
        dashboards={},
        resources=resources,
        yaml_dashboards={},
    )
    saved_card = {
        "type": "custom:krisinformation-alert-card",
        "entity": CUSTOM_ID,
        "show_areas": False,
        "max_items": 2,
        "tap_action": {"action": "more-info"},
    }
    config = {"views": [{"title": "Mina larm", "cards": [saved_card]}]}
    if PHASE in ("upgrade", "rollback"):
        assert await dashboard.async_load(False) == config
        await resources.async_get_info()
        (old_module,) = resources.async_items()
        assert "?v=2.6.0-" in old_module["url"]
        old_id = old_module["id"]

    manager = hass.config_entries
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    if PHASE in ("clean", "previous"):
        assert not manager.async_entries(DOMAIN)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Mitt område",
            data={"name": "Krisinformation", "municipality": "Hela Sverige"},
            options={"include_news": True, "include_notices": True, "max_items": 3},
            version=5,
            minor_version=2 if PHASE == "clean" else 1,
        )
        await manager.async_add(entry)
    else:
        (entry,) = manager.async_entries(DOMAIN)
        assert (entry.version, entry.minor_version) == (5, 1)
        saved = _identities(hass, entry.entry_id)
        assert len(saved) == 4
        assert await manager.async_setup(entry.entry_id)

    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    installed = ROOT / "custom_components" / DOMAIN / "__init__.py"
    assert Path(sys.modules[f"custom_components.{DOMAIN}"].__file__) == installed
    assert entry.title == "Mitt område" and entry.options["max_items"] == 3
    expected_minor = 2 if PHASE in ("clean", "upgrade") else 1
    assert (entry.version, entry.minor_version) == (5, expected_minor)
    assert aioclient_mock.call_count == 3

    if PHASE == "previous":
        uid = f"{DOMAIN}_{entry.entry_id}_vma_count"
        original_id = entities.async_get_entity_id("sensor", DOMAIN, uid)
        renamed = entities.async_update_entity(
            original_id, new_entity_id=CUSTOM_ID, name="Mina varningar"
        )
        devices.async_update_device(renamed.device_id, name_by_user="Min radio")
        await dashboard.async_save(config)
        await hass.async_block_till_done()
    if PHASE in ("clean", "previous"):
        saved = _identities(hass, entry.entry_id)
    assert _identities(hass, entry.entry_id) == saved
    assert await manager.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _identities(hass, entry.entry_id) == saved
    assert len(saved) == 4
    assert aioclient_mock.call_count == 6
    assert not events, "Unchanged news must not replay during migration or reload"
    for suffix, value in (
        ("vma_count", "0"),
        ("vma_active", "off"),
        ("news", "1"),
        ("notices", "0"),
    ):
        _, entity_id, device_id, name = saved[f"{DOMAIN}_{entry.entry_id}_{suffix}"]
        assert hass.states.is_state(entity_id, value)
        if PHASE != "clean" and suffix == "vma_count":
            assert (entity_id, name) == (CUSTOM_ID, "Mina varningar")
            assert devices.async_get(device_id).name_by_user == "Min radio"
    (module,) = resources.async_items()
    manifest = installed.with_name("manifest.json")
    version = json.loads(await hass.async_add_executor_job(manifest.read_bytes))[
        "version"
    ]
    assert module["type"] == "module"
    assert module["url"].startswith(
        f"/local/krisinformation-alert-card.js?v={version}-"
    )
    if PHASE in ("upgrade", "rollback"):
        assert module["id"] == old_id
        assert await LovelaceStorage(hass, None).async_load(False) == config
    await flush_store(resources.store)
    assert await manager.async_unload(entry.entry_id)
