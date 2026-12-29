"""Issue lifecycle for installations which used the old event names."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    PRODUCTION_BASE_URL,
    TEST_BASE_URL,
)
from .cap import snapshot


@pytest.mark.parametrize(
    ("environment", "minor", "needs_action"),
    [("test", 1, True), ("test", 2, False), ("production", 1, False)],
)
async def test_issue_only_for_existing_test_feed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    environment: str,
    minor: int,
    needs_action: bool,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        minor_version=minor,
        title="Example",
        data={"name": "Example", "municipality": "Stockholm"},
        options={
            "api_environment": environment,
            "include_news": False,
            "include_notices": False,
        },
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(TEST_BASE_URL, json=snapshot())
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = ir.async_get(hass)
    key = f"test_event_migration_{entry.entry_id}"
    issue = registry.async_get_issue(DOMAIN, key)
    assert (issue is not None) == needs_action
    assert entry.minor_version == 2
    if needs_action:
        assert issue.config_entry_id == entry.entry_id
        assert issue.translation_key == "test_event_migration"
        assert issue.translation_placeholders is None
        assert "Example" not in repr(issue.to_json())
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get_issue(DOMAIN, key) is not None
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "api_environment": "production"}
        )
        await hass.async_block_till_done()
        assert registry.async_get_issue(DOMAIN, key) is None


async def test_old_repair_does_not_export_the_entry_title(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Core includes persistent issues for the entire domain in its diagnostics."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        minor_version=2,
        title="Private location",
        data={"municipality": "Stockholm"},
        options={
            "api_environment": "test",
            "include_news": False,
            "include_notices": False,
        },
    )
    entry.add_to_hass(hass)
    key = f"test_event_migration_{entry.entry_id}"
    registry = ir.async_get(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        key,
        config_entry_id=entry.entry_id,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="test_event_migration",
        translation_placeholders={"entry": entry.title},
    )
    before = registry.async_get_issue(DOMAIN, key)
    assert "Private location" in repr(before.to_json())
    aioclient_mock.get(TEST_BASE_URL, json=snapshot())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    after = registry.async_get_issue(DOMAIN, key)
    assert after.config_entry_id == before.config_entry_id
    assert after.created == before.created
    assert after.translation_placeholders is None
    assert "Private location" not in repr(after.to_json())


def _legacy_test_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        minor_version=1,
        title="Private location",
        data={"municipality": "Stockholm"},
        options={
            "api_environment": "test",
            "include_news": False,
            "include_notices": False,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_core_without_entry_link(hass, aioclient_mock, monkeypatch):
    """The pre-2026.11 signature has no config_entry_id and needs manual cleanup."""
    original = ir.async_create_issue

    def legacy(
        hass, domain, issue_id, *, is_fixable, is_persistent, severity, translation_key
    ):
        original(
            hass,
            domain,
            issue_id,
            is_fixable=is_fixable,
            is_persistent=is_persistent,
            severity=severity,
            translation_key=translation_key,
        )

    monkeypatch.setattr(ir, "async_create_issue", legacy)
    aioclient_mock.get(TEST_BASE_URL, json=snapshot())
    registry = ir.async_get(hass)
    entries = []
    keys = []
    for _ in range(2):
        entry = _legacy_test_entry(hass)
        entries.append(entry)
        key = f"test_event_migration_{entry.entry_id}"
        keys.append(key)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.minor_version == 2
        issue = registry.async_get_issue(DOMAIN, key)
        assert issue.config_entry_id is None
        assert issue.translation_placeholders is None
        assert "Private location" not in repr(issue.to_json())
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert registry.async_get_issue(DOMAIN, key).created == issue.created
    await hass.config_entries.async_remove(entries[0].entry_id)
    assert registry.async_get_issue(DOMAIN, keys[0]) is None
    assert registry.async_get_issue(DOMAIN, keys[1]) is not None


async def test_reminder_failure_retries_without_disabling_sensors(
    hass, aioclient_mock, monkeypatch, caplog
):
    """An internal error is never retried as if the keyword were unsupported."""
    calls = []

    def failed(*args, config_entry_id=None, **kwargs):
        calls.append(config_entry_id)
        raise TypeError("private content")

    aioclient_mock.get(TEST_BASE_URL, json=snapshot())
    entry = _legacy_test_entry(hass)
    with monkeypatch.context() as patch:
        patch.setattr(ir, "async_create_issue", failed)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert entry.runtime_data.vma_coordinator.last_update_success
        assert calls == [entry.entry_id]
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert calls == [entry.entry_id, entry.entry_id]
        assert "private content" not in caplog.text
        assert caplog.text.count("Cannot create test event reminder") == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.minor_version == 2
    key = f"test_event_migration_{entry.entry_id}"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, key).config_entry_id
        == entry.entry_id
    )


async def test_reminder_cleanup_cannot_block_production(
    hass, aioclient_mock, monkeypatch, caplog
):
    """The issue registry must not prevent startup or spam logs on retries."""

    remove = ir.async_delete_issue

    def unavailable(hass, domain, issue_id, **kwargs):
        if domain != DOMAIN:
            return remove(hass, domain, issue_id, **kwargs)
        raise RuntimeError("private content")

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        minor_version=1,
        data={"municipality": "Stockholm"},
        options={
            "api_environment": "production",
            "include_news": False,
            "include_notices": False,
        },
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    with monkeypatch.context() as patch:
        patch.setattr(ir, "async_delete_issue", unavailable)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.runtime_data.vma_coordinator.last_update_success
        assert caplog.text.count("Cannot remove test event reminder") == 1
        assert "private content" not in caplog.text
