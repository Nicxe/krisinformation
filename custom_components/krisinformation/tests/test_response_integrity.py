"""Verify that only complete HTTP snapshots can change live entities and events."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
import json
from unittest.mock import patch

import pytest
from aiohttp import ClientSession
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import snapshot

_LIMIT = 4 * 1024 * 1024
_URL = {
    "vma": PRODUCTION_BASE_URL,
    "news": KRISINFORMATION_NEWS_URL,
    "notices": KRISINFORMATION_NOTICES_URL,
}


def _assert_states(
    hass: HomeAssistant, entry: MockConfigEntry, source: str, expected: str
) -> None:
    """Unrelated sources must remain available, including both VMA entities."""
    for domain, suffix, feed in (
        ("sensor", "vma_count", "vma"),
        ("binary_sensor", "vma_active", "vma"),
        ("sensor", "news", "news"),
        ("sensor", "notices", "notices"),
    ):
        entity_id = er.async_get(hass).async_get_entity_id(
            domain, DOMAIN, f"{DOMAIN}_{entry.entry_id}_{suffix}"
        )
        assert entity_id is not None
        state = expected if feed == source else "1"
        if domain == "binary_sensor":
            state = {"1": "on", "0": "off"}.get(state, state)
        assert hass.states.is_state(entity_id, state)


@pytest.mark.parametrize(
    ("source", "end_event"),
    [
        ("vma", "krisinformation_missing_alert"),
        ("news", "krisinformation_removed_news"),
        ("notices", "krisinformation_removed_notice"),
    ],
)
@pytest.mark.parametrize(
    ("status", "headers", "oversize"),
    [
        (204, {}, False),
        (206, {}, False),
        (304, {}, False),
        (302, {"Location": "https://redirect.invalid/feed"}, False),
        pytest.param(200, {"Content-Range": "bytes 0-1/500"}, False, id="partial"),
        pytest.param(200, {}, True, id="over-limit"),
    ],
)
async def test_incomplete_response_preserves_active_snapshot(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
    news_response: list[dict],
    notices_response: list[dict],
    freezer,
    source: str,
    end_event: str,
    status: int,
    headers: dict[str, str],
    oversize: bool,
) -> None:
    """Reject even parseable failures, then recover without losing or replaying items."""
    active = {
        "vma": snapshot(cap_alert),
        "news": [news_response[1]],
        "notices": [notices_response[0]],
    }
    for feed, url in _URL.items():
        aioclient_mock.get(url, json=active[feed])
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"municipality": "Hela Sverige"},
        options={"include_news": True, "include_notices": True},
        pref_disable_polling=True,
        version=5,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    events: list[Event] = []
    for suffix in (
        "new_alert",
        "updated_alert",
        "canceled_alert",
        "missing_alert",
        "expired_alert",
        "translated_alert",
        "new_news",
        "updated_news",
        "removed_news",
        "new_notice",
        "updated_notice",
        "removed_notice",
    ):
        hass.bus.async_listen(f"{DOMAIN}_{suffix}", events.append)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _assert_states(hass, entry, source, "1")
    assert not events
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    previous = deepcopy(coordinator.data)
    success = coordinator.health.last_success_at
    assert success is not None

    # UTF-8 data and legal JSON whitespace distinguish bytes from characters.
    # No Content-Length header is supplied, so the stream itself must be bounded.
    complete = json.dumps(active[source], ensure_ascii=False).encode()
    empty = snapshot() if source == "vma" else []
    body = complete.ljust(_LIMIT + 1) if oversize else json.dumps(empty).encode()
    freezer.tick(timedelta(seconds=1))
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        _URL[source],
        status=status,
        headers={"Content-Type": "application/json", **headers},
        content=body,
    )
    # HA's HTTP mock records the URL but omits allow_redirects from mock_calls.
    with patch.object(
        ClientSession, "get", autospec=True, side_effect=ClientSession.get
    ) as get:
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert not coordinator.last_update_success
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.data == previous
    assert coordinator.health.error == ("http" if status != 200 else "invalid_response")
    assert coordinator.health.last_success_at == success
    assert not events
    _assert_states(hass, entry, source, "unavailable")
    assert get.call_args.kwargs.get("allow_redirects") is False

    # Exactly 4 MiB remains valid. An unchanged recovery cannot replay an alert.
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        _URL[source],
        headers={"Content-Type": "application/json"},
        content=complete.ljust(_LIMIT) if oversize else complete,
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert coordinator.last_update_success
    assert coordinator.health.error is None
    assert coordinator.health.last_success_at > success
    assert not events
    _assert_states(hass, entry, source, "1")

    # Only a later, complete empty snapshot can remove the original item.
    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], json=empty)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    _assert_states(hass, entry, source, "0")
    assert [event.event_type for event in events] == [end_event]
