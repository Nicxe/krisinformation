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
        assert issue.translation_placeholders == {"entry": "Example"}
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get_issue(DOMAIN, key) is not None
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "api_environment": "production"}
        )
        await hass.async_block_till_done()
        assert registry.async_get_issue(DOMAIN, key) is None
