"""Exercise an extracted release in an isolated configuration directory."""

from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import pytest
from homeassistant import bootstrap
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    flush_store,
)
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

DOMAIN = "krisinformation"
PHASE = os.environ.get("RELEASE_TEST_PHASE")
ROOT = Path.cwd()
BASELINE = ROOT / "baseline.json"
PREVIOUS_RELEASE = PHASE in ("previous", "rollback")
VMA_URLS = {
    "production": "https://vmaapi.sr.se/api/v3/alerts",
    "test": "https://vmaapi.sr.se/testapi/v3/alerts",
}
NEWS = "https://api.krisinformation.se/v3/news"
NOTICES = "https://api.krisinformation.se/v3/notices"
CUSTOM_IDS = {"production": "sensor.local_warnings", "test": "sensor.exercise_warnings"}
TITLES = {"production": "Mitt område", "test": "Övning"}
DATA = {"name": "Krisinformation", "municipality": "Hela Sverige"}
pytestmark = pytest.mark.skipif(not PHASE, reason="Use test_installed_release.sh")


@pytest.fixture
def hass_config_dir() -> str:
    """Keep the installed component, registry files and www under the same root."""
    return str(ROOT)


@pytest.fixture
def hass_storage() -> None:
    """Override the plugin's in-memory storage so a new process can restore it."""


def _options(environment: str) -> dict:
    return {
        "api_environment": environment,
        "include_news": True,
        "include_notices": True,
        "max_items": 3 if environment == "production" else 4,
        "news_days": 5,
    }


def _identities(hass: HomeAssistant, entries: list[ConfigEntry]) -> dict:
    """Track every entity and its device across processes, including custom names."""
    entities = er.async_get(hass)
    return {
        entry.entry_id: {
            row.unique_id: [row.id, row.entity_id, row.device_id, row.name]
            for row in er.async_entries_for_config_entry(entities, entry.entry_id)
        }
        for entry in entries
    }


async def _history(hass: HomeAssistant, entry: ConfigEntry, *, legacy: bool) -> dict:
    history = await Store(
        hass, 1, f"{DOMAIN}.{entry.entry_id}.content_events"
    ).async_load()
    assert history and set(history) == {"news", "notices"}
    for source, identifier in (("news", "release-test"), ("notices", "release-notice")):
        snapshot = history[source]
        assert snapshot.get("version") == (None if legacy else 2)
        assert snapshot["scope"]
        assert set(snapshot["items"]) == {identifier}
        assert len(snapshot["items"][identifier]) == 64
    return history


def _check_reminder(hass: HomeAssistant, entry: ConfigEntry, *, migrated: bool) -> None:
    reminder = ir.async_get(hass).async_get_issue(
        DOMAIN, f"test_event_migration_{entry.entry_id}"
    )
    if migrated and entry.options["api_environment"] == "test":
        assert reminder and reminder.config_entry_id == entry.entry_id
        assert reminder.is_persistent and not reminder.translation_placeholders
    else:
        assert reminder is None


def _check_entry(hass: HomeAssistant, entry: ConfigEntry, saved: dict) -> None:
    environment = entry.options["api_environment"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.title == TITLES[environment]
    assert entry.data == DATA and entry.options == _options(environment)
    assert (entry.version, entry.minor_version) == (5, 1 if PREVIOUS_RELEASE else 2)
    _check_reminder(hass, entry, migrated=PHASE in ("upgrade", "restart"))
    assert len(saved) == 4
    for suffix, value in (
        ("vma_count", "0"),
        ("vma_active", "off"),
        ("news", "1"),
        ("notices", "1"),
    ):
        _, entity_id, device_id, name = saved[f"{DOMAIN}_{entry.entry_id}_{suffix}"]
        assert hass.states.is_state(entity_id, value)
        if PHASE != "clean" and suffix == "vma_count":
            assert (entity_id, name) == (
                CUSTOM_IDS[environment],
                f"Mina varningar {entry.title}",
            )
            assert (
                dr.async_get(hass).async_get(device_id).name_by_user
                == f"Min radio {entry.title}"
            )


async def _check_recovered_boundary(hass: HomeAssistant) -> None:
    """Verify a recovered revision on disk across two independent HA processes."""
    from custom_components.krisinformation.revision_history import RevisionHistory

    history = RevisionHistory(hass, "recovery", "test", "Sverige")
    await history.async_load()
    sent = datetime.fromisoformat("2026-12-01T10:04:00Z").timestamp()
    canceled = {
        "kind": "Cancel",
        "id": "closed",
        "replaced": ["original"],
        "sent": sent,
        "until": sent + 86400,
        "expires": None,
    }
    pending = {
        **canceled,
        "kind": "Alert",
        "id": "future",
        "replaced": [],
        "expires": sent + 2 * 86400,
        "until": sent + 2 * 86400,
    }
    key = f"other {sent}"
    if PHASE == "upgrade":
        assert not history.records and not history.deferred
        history.deferred[key] = pending
        history.records["incident"] = canceled
        with patch.object(history.store, "async_save", return_value=None):
            await history.async_save()
        assert not history.revision_storage_healthy
        await history.async_save()
        assert history.revision_storage_healthy
        await history.async_close()
    else:
        assert history.records == {"incident": canceled}
        assert history.deferred == {key: pending}
        await history.async_remove()


@pytest.mark.parametrize("load_registries", [False])
async def test_installed_release(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    enable_custom_integrations: None,
    freezer,
) -> None:
    """Boot with real HA stores instead of the plugin's non-persistent registries."""
    freezer.move_to("2026-12-01T10:05:00Z")
    # The fixture marks its empty entry manager as initialized. Start with a
    # fresh manager like Core, so repairs wait for linked entries to load.
    hass.config_entries = ConfigEntries(hass, {})
    assert await bootstrap.async_load_base_functionality(hass)
    if PHASE in ("upgrade", "restart"):
        await _check_recovered_boundary(hass)
    production_time = {
        "upgrade": "2026-12-01T10:05:02Z",
        "restart": "2026-12-01T10:05:01Z",
    }.get(PHASE, "2026-12-01T10:05:00Z")

    async def production_feed(method, url, data):
        return AiohttpClientMockResponse(
            method, url, json={"timestamp": production_time, "alerts": []}
        )

    aioclient_mock.get(VMA_URLS["production"], side_effect=production_feed)
    aioclient_mock.get(
        VMA_URLS["test"], json={"timestamp": "2026-12-01T10:05:00Z", "alerts": []}
    )
    aioclient_mock.get(
        NEWS, json=[{"identifier": "release-test", "headline": "Fictional drill"}]
    )
    aioclient_mock.get(NOTICES, json=[{"Id": "release-notice", "Headline": "Fixture"}])
    events = []
    for reason in ("new", "updated", "removed"):
        for source in ("news", "notice"):
            hass.bus.async_listen(f"{DOMAIN}_{reason}_{source}", events.append)
    for reason in ("new", "updated", "canceled", "missing", "expired", "translated"):
        for prefix in ("", "test_"):
            hass.bus.async_listen(f"{DOMAIN}_{prefix}{reason}_alert", events.append)

    dashboard = LovelaceStorage(hass, None)
    resources = ResourceStorageCollection(hass, dashboard)
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_STORAGE,
        dashboards={},
        resources=resources,
        yaml_dashboards={},
    )
    cards = [
        {
            "type": "custom:krisinformation-alert-card",
            "entity": entity_id,
            "show_areas": False,
            "max_items": 2,
            "tap_action": {"action": "more-info"},
        }
        for entity_id in CUSTOM_IDS.values()
    ]
    config = {"views": [{"title": "Mina larm", "cards": cards}]}
    installed = ROOT / "custom_components" / DOMAIN / "__init__.py"
    manifest = installed.with_name("manifest.json")
    version = json.loads(await hass.async_add_executor_job(manifest.read_bytes))[
        "version"
    ]
    manager = hass.config_entries
    restored = PHASE in ("upgrade", "restart", "rollback")
    previous_history = {}
    if restored:
        baseline = json.loads(await hass.async_add_executor_job(BASELINE.read_bytes))
        saved = baseline["identities"]
        assert await dashboard.async_load(False) == config
        await resources.async_get_info()
        (old_module,) = resources.async_items()
        old_version = version if PHASE == "restart" else "2.6.0"
        assert f"?v={old_version}-" in old_module["url"]
        assert old_module["id"] == baseline["module_id"]
        entries = manager.async_entries(DOMAIN)
        assert _identities(hass, entries) == saved
        restarted = PHASE == "restart"
        for entry in entries:
            assert (entry.version, entry.minor_version) == (5, 2 if restarted else 1)
            _check_reminder(hass, entry, migrated=restarted)
            previous_history[entry.entry_id] = await _history(
                hass, entry, legacy=not restarted
            )
        for entry in entries:
            if entry.state is ConfigEntryState.NOT_LOADED:
                assert await manager.async_setup(entry.entry_id)
    else:
        assert not manager.async_entries(DOMAIN)
        for environment, title in TITLES.items():
            entry = MockConfigEntry(
                domain=DOMAIN,
                title=title,
                data=DATA.copy(),
                options=_options(environment),
                version=5,
                minor_version=2 if PHASE == "clean" else 1,
            )
            await manager.async_add(entry)
        entries = manager.async_entries(DOMAIN)
    await hass.async_block_till_done()
    assert Path(sys.modules[f"custom_components.{DOMAIN}"].__file__) == installed
    assert len(entries) == 2
    assert {entry.options["api_environment"] for entry in entries} == TITLES.keys()

    if PHASE == "previous":
        entities = er.async_get(hass)
        for entry in entries:
            uid = f"{DOMAIN}_{entry.entry_id}_vma_count"
            original_id = entities.async_get_entity_id("sensor", DOMAIN, uid)
            renamed = entities.async_update_entity(
                original_id,
                new_entity_id=CUSTOM_IDS[entry.options["api_environment"]],
                name=f"Mina varningar {entry.title}",
            )
            dr.async_get(hass).async_update_device(
                renamed.device_id, name_by_user=f"Min radio {entry.title}"
            )
        await dashboard.async_save(config)
        await hass.async_block_till_done()
    if not restored:
        saved = _identities(hass, entries)

    if PHASE == "restart":
        # Both times are slightly ahead of HA. The stored SR time must still
        # reject a first empty response one second older after a real restart.
        entry = next(e for e in entries if e.options["api_environment"] == "production")
        coordinator = entry.runtime_data.vma_coordinator
        assert not coordinator.last_update_success
        assert coordinator.health.error == "older_snapshot"
        for suffix in ("vma_count", "vma_active"):
            entity_id = saved[entry.entry_id][f"{DOMAIN}_{entry.entry_id}_{suffix}"][1]
            assert hass.states.is_state(entity_id, "unavailable")
        assert hass.states.is_state(CUSTOM_IDS["test"], "0")
        assert not events

        # Let both SR coordinators poll again before reloading either entry.
        production_time = "2026-12-01T10:06:00Z"
        freezer.tick(timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.last_update_success and coordinator.health.error is None

    for cycle in (1, 2):
        if cycle == 2:
            for entry in entries:
                assert await manager.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        assert _identities(hass, entries) == saved
        assert Counter(
            str(call[1].with_query(None)) for call in aioclient_mock.mock_calls
        ) == {
            **{url: cycle + (PHASE == "restart") for url in VMA_URLS.values()},
            NEWS: 2 * cycle,
            NOTICES: 2 * cycle,
        }
        assert not events, (
            "Unchanged content must not replay during migration, restart or reload"
        )
        for entry in entries:
            _check_entry(hass, entry, saved[entry.entry_id])
            history = await _history(hass, entry, legacy=PREVIOUS_RELEASE)
            if entry.entry_id in previous_history:
                before = previous_history[entry.entry_id]
                for source in history:
                    assert history[source]["scope"] == before[source]["scope"]
                if PHASE != "upgrade" or cycle == 2:
                    assert history == before
            previous_history[entry.entry_id] = history
        (module,) = resources.async_items()
        assert module["type"] == "module"
        assert module["url"].startswith(
            f"/local/krisinformation-alert-card.js?v={version}-"
        )
        if restored:
            assert module["id"] == baseline["module_id"]
            assert await LovelaceStorage(hass, None).async_load(False) == config

    if PHASE == "previous":
        baseline = {"identities": saved, "module_id": module["id"]}
        await hass.async_add_executor_job(BASELINE.write_text, json.dumps(baseline))
    await flush_store(resources.store)
    for entry in entries:
        assert await manager.async_unload(entry.entry_id)
