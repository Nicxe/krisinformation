"""Verify user edits against real config entries with independent HTTP mocks."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.const import (
    DOMAIN,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)

from .cap import snapshot

_URLS = {PRODUCTION_BASE_URL, KRISINFORMATION_NEWS_URL, KRISINFORMATION_NOTICES_URL}


def _mock_sources(http: AiohttpClientMocker, *, down: bool = False) -> None:
    http.clear_requests()
    for url in _URLS:
        if down:
            http.get(url, status=500)
        else:
            http.get(url, json=snapshot() if url == PRODUCTION_BASE_URL else [])


def _assert_one_refresh(http: AiohttpClientMocker) -> None:
    assert http.call_count == len(_URLS)
    assert {str(url.with_query(None)) for _, url, _, _ in http.mock_calls} == _URLS


def _entity_ids(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    records = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    ids = {record.unique_id: record.entity_id for record in records}
    for suffix in ("vma_count", "vma_active", "news", "notices"):
        state = hass.states.get(ids[f"{DOMAIN}_{entry.entry_id}_{suffix}"])
        assert state is not None
        assert state.state == ("off" if suffix == "vma_active" else "0")
    return ids


async def _start(
    hass: HomeAssistant,
    http: AiohttpClientMocker,
    template: MockConfigEntry,
    *,
    title: str | None = None,
    down: bool = False,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title or template.title,
        data=dict(template.data),
        options={**template.options, "include_news": True, "include_notices": True},
        version=template.version,
        # Isolate requests caused by the flows or an obsolete setup retry.
        pref_disable_polling=True,
    )
    entry.add_to_hass(hass)
    _mock_sources(http, down=down)
    loaded = await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert loaded == (not down)
    expected = ConfigEntryState.SETUP_RETRY if down else ConfigEntryState.LOADED
    assert entry.state is expected
    _assert_one_refresh(http)
    _mock_sources(http)
    return entry


async def _edit(
    hass: HomeAssistant, entry: MockConfigEntry, flow: str, changes: dict | None
) -> None:
    """Submit changes or cancel an open HA form."""
    if flow == "options":
        manager = hass.config_entries.options
        form = await manager.async_init(entry.entry_id)
    else:
        manager = hass.config_entries.flow
        form = await entry.start_reconfigure_flow(hass)
    assert form["type"] == FlowResultType.FORM
    if changes is None:
        manager.async_abort(form["flow_id"])
    else:
        result = await manager.async_configure(form["flow_id"], changes)
        if flow == "reconfigure":
            assert result["type"] == FlowResultType.ABORT
        else:
            assert result["type"] in (FlowResultType.CREATE_ENTRY, FlowResultType.ABORT)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    "flow,title,changes,expected_title",
    [
        ("options", None, {"language": "en-US"}, "Krisinformation (Stockholm)"),
        ("reconfigure", None, {"name": "Beredskap"}, "Beredskap (Stockholm)"),
        (
            "reconfigure",
            None,
            {"municipality": "Göteborg"},
            "Krisinformation (Göteborg)",
        ),
        (
            "reconfigure",
            "Hemma",
            {"name": "Beredskap", "municipality": "Göteborg", "language": "en-US"},
            "Hemma",
        ),
    ],
)
async def test_changes_reload_once_and_keep_registry_ids(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    flow: str,
    title: str | None,
    changes: dict,
    expected_title: str,
) -> None:
    """Refresh all sources once and update only automatically generated titles."""
    entry = await _start(hass, aioclient_mock, mock_config_entry, title=title)
    original_ids = _entity_ids(hass, entry)
    await _edit(hass, entry, flow, changes)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.title == expected_title
    assert _entity_ids(hass, entry) == original_ids
    _assert_one_refresh(aioclient_mock)
    for _, url, _, _ in aioclient_mock.mock_calls:
        if str(url.with_query(None)) == PRODUCTION_BASE_URL:
            expected = "1480" if "municipality" in changes else "0180"
            assert url.query["geocode"] == expected
        else:
            assert url.query["language"] == ("en" if "language" in changes else "sv")


@pytest.mark.parametrize("flow", ["options", "reconfigure"])
@pytest.mark.parametrize("changes", [None, {}], ids=["cancel", "unchanged"])
@pytest.mark.parametrize("down", [False, True], ids=["loaded", "retry"])
async def test_cancel_or_unchanged_does_not_reload(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    flow: str,
    changes: dict | None,
    down: bool,
) -> None:
    """Closing or resubmitting a form cannot force an early retry."""
    entry = await _start(hass, aioclient_mock, mock_config_entry, down=down)
    before = (entry.title, entry.data, entry.options, entry.state)
    await _edit(hass, entry, flow, changes)
    assert aioclient_mock.call_count == 0
    assert (entry.title, entry.data, entry.options, entry.state) == before
    if down:
        # A no-op must leave the existing scheduled retry in place.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        _assert_one_refresh(aioclient_mock)


@pytest.mark.parametrize("flow", ["options", "reconfigure"])
async def test_edit_while_waiting_for_setup_resumes_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    flow: str,
) -> None:
    """Editing a failed entry applies the new settings before the next retry."""
    entry = await _start(hass, aioclient_mock, mock_config_entry, down=True)
    await _edit(hass, entry, flow, {"language": "en-US"})
    assert entry.state is ConfigEntryState.LOADED
    assert entry.options["language"] == "en-US"
    ids = _entity_ids(hass, entry)
    _assert_one_refresh(aioclient_mock)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    _assert_one_refresh(aioclient_mock)
    assert _entity_ids(hass, entry) == ids


@pytest.mark.parametrize("source", ["vma", "news", "notices"])
async def test_edit_during_first_refresh_never_forwards_obsolete_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    source: str,
) -> None:
    """No entry or false clear state should be published before a fresh retry."""
    from pytest_homeassistant.test_util.aiohttp import AiohttpClientMockResponse

    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "include_news": True, "include_notices": True}
    )
    selected = {
        "vma": PRODUCTION_BASE_URL,
        "news": KRISINFORMATION_NEWS_URL,
        "notices": KRISINFORMATION_NOTICES_URL,
    }[source]

    async def edited(method, url, data):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "severity_min": "Severe"}
        )
        return AiohttpClientMockResponse(
            method, url, json=snapshot() if source == "vma" else []
        )

    for url in _URLS:
        if url == selected:
            aioclient_mock.get(url, side_effect=edited)
        else:
            aioclient_mock.get(
                url, json=snapshot() if url == PRODUCTION_BASE_URL else []
            )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    _mock_sources(aioclient_mock)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=15))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.vma_coordinator.options["severity_min"] == "Severe"
    _assert_one_refresh(aioclient_mock)
    _entity_ids(hass, entry)
