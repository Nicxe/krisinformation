"""Verify source diagnostics without exporting content or churning entity data."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging

import pytest
from aiohttp import ClientConnectionError
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
    TEST_BASE_URL,
)
from custom_components.krisinformation.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .cap import CAP_TIME, snapshot

_START = datetime.fromisoformat(CAP_TIME)
_URL = {
    "vma": PRODUCTION_BASE_URL,
    "news": KRISINFORMATION_NEWS_URL,
    "notices": KRISINFORMATION_NOTICES_URL,
}
_ALLOWED = {
    "enabled",
    "last_success",
    "count",
    "environment",
    "update_interval",
    "last_attempt_at",
    "last_success_at",
    "last_failure_at",
    "error",
    "retry_at",
    "rate_limited",
    "api_version",
    "latest_api_version",
    "api_warning",
}


async def _start(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Private title",
        data={"name": "Private name", "municipality": "Stockholm"},
        options={"include_news": True, "include_notices": True, **options},
        pref_disable_polling=True,
        version=5,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _entity_snapshots(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    snapshots = {}
    for domain, suffix in (
        ("sensor", "vma_count"),
        ("binary_sensor", "vma_active"),
        ("sensor", "news"),
        ("sensor", "notices"),
    ):
        unique_id = f"{DOMAIN}_{entry.entry_id}_{suffix}"
        entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        snapshots[entity_id] = (state.state, dict(state.attributes), state.last_updated)
    return snapshots


@pytest.mark.parametrize("warning", ["Warning", "X-API-Warning"])
async def test_health_is_separate_from_entity_content(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cap_alert: dict,
    news_response: list[dict],
    notices_response: list[dict],
    freezer,
    warning: str,
) -> None:
    """Only bounded metadata enters a report, even when the response has links."""
    cap_alert["info"][0]["contact"] = "Private contact"
    aioclient_mock.get(
        TEST_BASE_URL,
        json=snapshot(cap_alert),
        headers={
            "X-API-Version": "3.0.1",
            "X-API-Latest-Version": "3.1.0",
            warning: "Private upstream text https://example.org/details",
        },
    )
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[news_response[1]])
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=[notices_response[0]])
    entry = await _start(hass, api_environment="test")
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert set(report) == {"sources", "storage_healthy"}
    assert report["storage_healthy"] is True
    assert set(report["sources"]) == set(_URL)
    for source, interval in (("vma", 60), ("news", 600), ("notices", 300)):
        health = report["sources"][source]
        assert set(health) == _ALLOWED
        assert health["enabled"] is True and health["last_success"] is True
        assert health["count"] == 1
        assert health["environment"] == ("test" if source == "vma" else "production")
        assert health["update_interval"] == interval
        assert datetime.fromisoformat(health["last_attempt_at"]) == _START
        assert datetime.fromisoformat(health["last_success_at"]) == _START
        assert health["last_failure_at"] is None
        assert health["error"] is None and health["retry_at"] is None
        assert health["rate_limited"] is False
    vma = report["sources"]["vma"]
    assert vma["api_version"] == "3.0.1"
    assert vma["latest_api_version"] == "3.1.0"
    assert vma["api_warning"] is True
    text = json.dumps(report, ensure_ascii=False)
    for private in (
        "Private",
        "Stockholm",
        "https://",
        entry.entry_id,
        "incident-a",
        cap_alert["info"][0]["description"],
        news_response[1]["Identifier"],
        notices_response[0]["Headline"],
    ):
        assert private not in text

    before = _entity_snapshots(hass, entry)
    later = _START + timedelta(minutes=10)
    freezer.move_to(later)
    for source in _URL:
        await getattr(entry.runtime_data, f"{source}_coordinator").async_refresh()
    await hass.async_block_till_done()
    report = await async_get_config_entry_diagnostics(hass, entry)
    for health in report["sources"].values():
        assert datetime.fromisoformat(health["last_success_at"]) == later
    assert _entity_snapshots(hass, entry) == before


async def test_disabled_sources_and_invalid_version_headers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Disabled sources have no activity, and arbitrary header text is discarded."""
    aioclient_mock.get(
        PRODUCTION_BASE_URL,
        json=snapshot(),
        headers={
            "X-API-Version": "Private metadata",
            "X-API-Latest-Version": "9" * 1000,
        },
    )
    entry = await _start(hass, include_news=False, include_notices=False)
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert aioclient_mock.call_count == 1
    vma = report["sources"]["vma"]
    assert vma["count"] == 0
    assert vma["api_version"] is None and vma["latest_api_version"] is None
    assert vma["api_warning"] is False
    for source in ("news", "notices"):
        health = report["sources"][source]
        assert health["enabled"] is False
        for field in (
            "count",
            "last_success",
            "last_attempt_at",
            "last_success_at",
            "last_failure_at",
            "retry_at",
            "error",
        ):
            assert health[field] is None


@pytest.mark.parametrize("source", ["vma", "news", "notices"])
@pytest.mark.parametrize("status,error", [(429, "rate_limited"), (503, "unavailable")])
async def test_pause_then_recovery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer,
    source: str,
    status: int,
    error: str,
) -> None:
    """Keep the previous successful count and separate failure and recovery times."""
    freezer.move_to(_START)
    for key, url in _URL.items():
        aioclient_mock.get(url, json=snapshot() if key == "vma" else [])
    entry = await _start(hass)
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    failed = _START + timedelta(minutes=1)
    retry = failed + timedelta(seconds=1800)
    freezer.move_to(failed)
    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], status=status, headers={"Retry-After": "1800"})
    await coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass, entry)
    health = report["sources"][source]
    assert health["last_success"] is False and health["count"] == 0
    assert health["error"] == error
    assert health["rate_limited"] is (status == 429)
    assert datetime.fromisoformat(health["last_attempt_at"]) == failed
    assert datetime.fromisoformat(health["last_failure_at"]) == failed
    assert datetime.fromisoformat(health["last_success_at"]) == _START
    assert datetime.fromisoformat(health["retry_at"]) == retry
    for other in _URL.keys() - {source}:
        assert report["sources"][other]["last_success"] is True
        assert report["sources"][other]["retry_at"] is None

    aioclient_mock.clear_requests()
    aioclient_mock.get(_URL[source], json=snapshot() if source == "vma" else [])
    freezer.move_to(retry - timedelta(seconds=1))
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 0
    guarded = await async_get_config_entry_diagnostics(hass, entry)
    assert guarded["sources"][source] == health

    freezer.move_to(retry)
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1
    report = await async_get_config_entry_diagnostics(hass, entry)
    recovered = report["sources"][source]
    assert recovered["last_success"] is True
    assert recovered["error"] is None and recovered["retry_at"] is None
    assert recovered["rate_limited"] is False
    assert datetime.fromisoformat(recovered["last_success_at"]) == retry
    assert datetime.fromisoformat(recovered["last_failure_at"]) == failed


async def test_stale_vma_is_distinct_from_unknown_content_count(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, cap_alert: dict
) -> None:
    """A rejected older empty response cannot erase the last known active count."""
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot(cap_alert))
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, status=500)
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json={"private": "bad response"})
    entry = await _start(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PRODUCTION_BASE_URL, json=snapshot(timestamp="2026-12-01T10:04:59Z")
    )
    await entry.runtime_data.vma_coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass, entry)
    vma = report["sources"]["vma"]
    assert vma["last_success"] is False and vma["count"] == 1
    assert vma["error"] == "older_snapshot"
    assert vma["retry_at"] is None
    for source, error in (("news", "http"), ("notices", "invalid_response")):
        health = report["sources"][source]
        assert health["count"] is None and health["last_success"] is False
        assert health["last_success_at"] is None
        assert health["error"] == error


async def test_failure_logs_are_safe_and_follow_availability(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The first failure and first recovery are logged once by Core."""
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    entry = await _start(hass, include_news=False, include_notices=False)
    coordinator = entry.runtime_data.vma_coordinator
    caplog.set_level(logging.DEBUG, logger="custom_components.krisinformation")
    caplog.clear()
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PRODUCTION_BASE_URL,
        exc=ClientConnectionError("private-error https://example.org/private-query"),
    )
    for _ in range(2):
        await coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["sources"]["vma"]["error"] == "network"
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRODUCTION_BASE_URL, json=snapshot())
    for _ in range(2):
        await coordinator.async_refresh()
    assert "private-error" not in caplog.text
    assert "private-query" not in caplog.text
    assert sum("Error fetching" in r.message for r in caplog.records) == 1
    assert sum("data recovered" in r.message for r in caplog.records) == 1
