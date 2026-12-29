"""Content storage failures must stay independent of source availability."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation import event_tracker
from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)
from custom_components.krisinformation.helpers import news_unique_id, notices_unique_id


@pytest.fixture
def history_store(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace only the integration's content store."""
    store = MagicMock(spec=Store)
    store.async_load.return_value = None
    monkeypatch.setattr(event_tracker, "Store", lambda *args, **kwargs: store)
    return store


async def _setup_and_refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
) -> MockConfigEntry:
    """Seed both feeds silently and announce a new article exactly once."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        version=5,
        minor_version=2,
    )
    aioclient_mock.get(PRODUCTION_BASE_URL, json=empty_response)
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=news_response[:1])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=notices_response)
    events: list[Event] = []
    for source in ("news", "notice"):
        for verb in ("new", "updated", "removed"):
            hass.bus.async_listen(f"krisinformation_{verb}_{source}", events.append)

    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not events
    assert entry.runtime_data.event_tracker.storage_healthy is False
    assert entry.runtime_data.vma_coordinator.last_update_success
    aioclient_mock.clear_requests()
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=news_response)
    for _ in range(2):
        await entry.runtime_data.news_coordinator.async_refresh()
        await hass.async_block_till_done()
    assert [(event.event_type, event.data["identifier"]) for event in events] == [
        ("krisinformation_new_news", "news-newer")
    ]
    for unique_id in (
        news_unique_id(entry.entry_id),
        notices_unique_id(entry.entry_id),
    ):
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "2"
    return entry


@pytest.mark.parametrize(
    "unreadable",
    [
        HomeAssistantError("private-message"),
        OSError("private-message"),
        ["private-message"],
        {"news": {"scope": "private-message", "items": {"id": None}}},
        {"notices": {"scope": "private-message", "items": []}},
        {"unexpected": "private-message"},
    ],
)
async def test_unreadable_history_is_never_overwritten(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    history_store: MagicMock,
    caplog: pytest.LogCaptureFixture,
    unreadable: Any,
) -> None:
    """Preserve unreadable data while tracking changes in memory."""
    if isinstance(unreadable, Exception):
        history_store.async_load.side_effect = unreadable
    else:
        history_store.async_load.return_value = unreadable
    await _setup_and_refresh(
        hass, aioclient_mock, empty_response, news_response, notices_response
    )
    history_store.async_save.assert_not_awaited()
    assert "private-message" not in caplog.text
    assert caplog.text.count("Cannot read content history") == 1


@pytest.mark.parametrize("silent_failure", [False, True])
async def test_write_failures_recover_on_unchanged_refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    history_store: MagicMock,
    caplog: pytest.LogCaptureFixture,
    silent_failure: bool,
) -> None:
    """Retry even when Core only logged a write error and returned normally."""
    caplog.set_level(logging.INFO, logger=event_tracker.__name__)
    if not silent_failure:
        history_store.async_save.side_effect = OSError("private-message")
    entry = await _setup_and_refresh(
        hass, aioclient_mock, empty_response, news_response, notices_response
    )
    assert "private-message" not in caplog.text
    assert caplog.text.count("Cannot save content history") == 1
    assert entry.runtime_data.event_tracker.storage_healthy is False

    async def persist(snapshot):
        history_store.async_load.return_value = snapshot

    history_store.async_save.side_effect = persist
    history_store.async_save.reset_mock()
    for _ in range(2):
        await entry.runtime_data.news_coordinator.async_refresh()
        await hass.async_block_till_done()
    history_store.async_save.assert_awaited_once()
    assert entry.runtime_data.event_tracker.storage_healthy is True
    assert caplog.text.count("Content history storage recovered") == 1
    for source in ("news", "notices"):
        assert len(history_store.async_load.return_value[source]["items"]) == 2
