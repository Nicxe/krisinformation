"""Recheck a small, isolated SR time regression without accepting stale data."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.krisinformation.const import DOMAIN
from custom_components.krisinformation.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .cap import CAP_TIME, VmaFeed, followup, snapshot

START = datetime.fromisoformat(CAP_TIME)
BEHIND = (START - timedelta(seconds=3)).isoformat()
NEXT = (START + timedelta(minutes=1)).isoformat()


@pytest.fixture(autouse=True)
def fast_recheck():
    """Keep the async handoff but avoid a real delay for every mocked poll."""
    with patch("custom_components.krisinformation._VMA_RECHECK_DELAY", 0):
        yield


def _states(feed: VmaFeed) -> dict[str, str]:
    entries = er.async_entries_for_config_entry(
        er.async_get(feed.hass), feed.entry.entry_id
    )
    return {row.domain: feed.hass.states.get(row.entity_id).state for row in entries}


async def _poll_pair(feed, stale, confirmation, status=200, *, retry_after="600"):
    source = feed.coordinator
    accepted_at = source.health.last_success_at
    before = _states(feed)
    feed.http.clear_requests()

    async def respond(method, url, data):
        if feed.http.call_count == 1:
            return AiohttpClientMockResponse(method, url, json=stale)
        assert _states(feed) == before
        assert source.health.last_success_at == accepted_at
        assert source._history.source_time == START
        assert not feed.events
        if isinstance(confirmation, Exception):
            raise confirmation
        return AiohttpClientMockResponse(
            method,
            url,
            json=confirmation,
            status=status,
            headers={"Retry-After": retry_after},
        )

    feed.http.get(feed.url, side_effect=respond)
    await source.async_refresh()
    await feed.hass.async_block_till_done()
    assert feed.http.call_count == 2
    first, second = feed.http.mock_calls
    assert first[1] == second[1]
    assert "Cache-Control" not in first[3]
    assert second[3]["Cache-Control"] == "no-cache"
    report = await async_get_config_entry_diagnostics(feed.hass, feed.entry)
    return report["sources"]["vma"]


@pytest.mark.parametrize("environment", ["production", "test"])
@pytest.mark.parametrize("active", [True, False])
async def test_confirmed_recheck_preserves_availability(
    hass, aioclient_mock, mock_config_entry, cap_alert, freezer, environment, active
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_config_entry.data),
        options={**mock_config_entry.options, "api_environment": environment},
        version=5,
        minor_version=2,
    )
    feed = VmaFeed(hass, aioclient_mock, entry)
    kinds = ("new", "updated", "canceled", "missing", "expired", "translated")
    feed.listen(
        "krisinformation_missing_alert",
        "krisinformation_expired_alert",
        "krisinformation_translated_alert",
        *(f"krisinformation_test_{kind}_alert" for kind in kinds),
    )
    records = [cap_alert] if active else []
    await feed.start(snapshot(*records))
    before = _states(feed)
    freezer.move_to(NEXT)
    health = await _poll_pair(
        feed, snapshot(*records, timestamp=BEHIND), snapshot(*records)
    )
    assert health["last_success"] and health["error"] is None
    assert datetime.fromisoformat(health["last_success_at"]) == datetime.fromisoformat(
        NEXT
    )
    assert health["older_snapshots"]["rechecks"] == 1
    assert health["older_snapshots"]["confirmed"] == 1
    assert health["older_snapshots"]["total"] == 1
    assert health["older_snapshots"]["consecutive"] == 0
    assert _states(feed) == before
    assert not feed.events
    # The next minute cannot issue another extra request, even after success.
    freezer.tick(timedelta(minutes=1))
    await feed.poll(snapshot(*records, timestamp=BEHIND))
    assert not feed.coordinator.last_update_success
    assert not feed.events


@pytest.mark.parametrize(
    "status,error",
    [
        (200, "older_snapshot"),
        (200, "invalid_response"),
        (200, "timeout"),
        (429, "rate_limited"),
        (503, "unavailable"),
        (500, "http"),
    ],
)
async def test_unconfirmed_recheck_cannot_clear_or_replay(
    vma_feed, cap_alert, freezer, status, error
):
    feed = vma_feed
    feed.listen("krisinformation_missing_alert")
    await feed.start(snapshot(cap_alert))
    freezer.move_to(NEXT)
    confirmation = {
        "invalid_response": {"timestamp": NEXT, "alerts": None},
        "timeout": TimeoutError(),
    }.get(error, snapshot(timestamp=BEHIND))
    health = await _poll_pair(
        feed, snapshot(cap_alert, timestamp=BEHIND), confirmation, status
    )
    assert health["last_success"] is False and health["error"] == error
    assert health["count"] == 1
    assert datetime.fromisoformat(health["last_success_at"]) == START
    assert health["older_snapshots"]["confirmed"] == 0
    assert health["older_snapshots"]["total"] == (2 if error == "older_snapshot" else 1)
    assert feed.coordinator._history.source_time == START
    assert set(_states(feed).values()) == {"unavailable"}
    assert not feed.events
    if status in (429, 503):
        feed.http.clear_requests()
        await feed.coordinator.async_refresh()
        assert feed.http.call_count == 0
        freezer.tick(timedelta(seconds=600))
    await feed.poll(snapshot(cap_alert, timestamp=NEXT))
    assert _states(feed) == {"sensor": "1", "binary_sensor": "on"}
    assert not feed.events


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    "header,wait,local_delay",
    [("Fri, 31 Dec 9999 23:59:59 -0100", 120, 120), ("172800", 172800, 86400)],
)
async def test_confirmation_retry_after_holds_until_deadline(
    vma_feed, cap_alert, freezer, status, header, wait, local_delay
):
    """Local wakeups cannot shorten the confirmation's actual request pause."""
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    cap_alert["info"][0]["expires"] = "2026-12-04T10:00:00Z"
    await feed.start(snapshot(cap_alert))
    freezer.move_to(NEXT)
    health = await _poll_pair(
        feed, snapshot(cap_alert, timestamp=BEHIND), None, status, retry_after=header
    )
    source = feed.coordinator
    deadline = datetime.fromisoformat(NEXT) + timedelta(seconds=wait)
    assert health["error"] == ("rate_limited" if status == 429 else "unavailable")
    assert health["older_snapshots"]["rechecks"] == 1
    assert health["older_snapshots"]["confirmed"] == 0
    assert datetime.fromisoformat(health["retry_at"]) == deadline
    assert source.last_exception.retry_after == local_delay
    assert set(_states(feed).values()) == {"unavailable"}
    assert not feed.events

    feed.http.clear_requests()
    for remaining in (wait, wait // 2, 1):
        freezer.move_to(deadline - timedelta(seconds=remaining))
        await source.async_refresh()
        assert feed.http.call_count == 0
        assert source.retry.deadline == deadline
        assert source.last_exception.retry_after == min(remaining, local_delay)
        assert source._history.source_time == START
        assert not feed.events

    freezer.move_to(deadline)
    await feed.poll(snapshot(cap_alert, timestamp=deadline.isoformat()))
    assert source.last_update_success and source.retry.deadline is None
    assert _states(feed) == {"sensor": "1", "binary_sensor": "on"}
    assert not feed.events


async def test_reload_during_wait_cannot_fetch_or_publish_from_old_entry(
    vma_feed, cap_alert, freezer
):
    feed = vma_feed
    current = snapshot(cap_alert)
    await feed.start(current)
    old = feed.coordinator
    freezer.move_to(NEXT)
    feed.http.clear_requests()
    feed.http.get(feed.url, json=snapshot(cap_alert, timestamp=BEHIND))
    waiting = asyncio.Event()
    resume = asyncio.Event()

    async def pause(_delay):
        waiting.set()
        await resume.wait()

    with patch("custom_components.krisinformation.asyncio", wraps=asyncio) as loop:
        loop.sleep = pause
        task = asyncio.create_task(old.async_refresh())
        try:
            async with asyncio.timeout(3):
                await waiting.wait()
            assert feed.http.call_count == 1
            feed.http.clear_requests()
            feed.http.get(feed.url, json=current)
            assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        finally:
            resume.set()
            await task
    await feed.hass.async_block_till_done()
    assert feed.coordinator is not old and feed.coordinator.last_update_success
    assert not old.last_update_success
    assert feed.http.call_count == 1
    assert not feed.events


async def test_recheck_limit_survives_reload_then_expires(vma_feed, cap_alert, freezer):
    feed = vma_feed
    current = snapshot(cap_alert)
    older = snapshot(cap_alert, timestamp=BEHIND)
    await feed.start(current)
    freezer.move_to(NEXT)
    await _poll_pair(feed, older, current)
    feed.http.clear_requests()
    feed.http.get(feed.url, json=current)
    assert await feed.hass.config_entries.async_reload(feed.entry.entry_id)
    freezer.tick(timedelta(minutes=1))
    await feed.poll(older)
    assert not feed.coordinator.last_update_success
    freezer.tick(timedelta(minutes=3))
    await feed.poll(current)
    freezer.tick(timedelta(minutes=1))
    health = await _poll_pair(feed, older, current)
    assert health["older_snapshots"]["confirmed"] == 1
    assert not feed.events


async def test_confirmation_can_deliver_one_current_cancel(
    vma_feed, cap_alert, freezer
):
    feed = vma_feed
    await feed.start(snapshot(cap_alert))
    freezer.move_to(NEXT)
    cancel = followup(cap_alert, "Cancel", "closed", NEXT)
    current = snapshot(cancel, timestamp=NEXT)
    await _poll_pair(feed, snapshot(cap_alert, timestamp=BEHIND), current)
    assert _states(feed) == {"sensor": "0", "binary_sensor": "off"}
    await feed.poll(current)
    assert [event.data["reason"] for event in feed.events] == ["canceled"]


@pytest.mark.parametrize(
    "case", ["changed", "expired", "large", "previous_error", "late"]
)
async def test_ineligible_snapshot_fails_without_extra_traffic(
    vma_feed, cap_alert, freezer, case
):
    feed = vma_feed
    if case == "expired":
        cap_alert["info"][0]["expires"] = NEXT
    await feed.start(snapshot(cap_alert))
    if case == "previous_error":
        await feed.poll(status=500)
    freezer.tick(timedelta(seconds=180 if case == "late" else 60))
    if case == "changed":
        cap_alert["info"][0]["description"] = "Changed warning"
    await feed.poll(
        snapshot(
            cap_alert, timestamp="2026-12-01T10:04:56Z" if case == "large" else BEHIND
        )
    )
    assert feed.coordinator.health.error == "older_snapshot"
    assert set(_states(feed).values()) == {"unavailable"}
    assert not feed.events


_SIX_BACK = (START - timedelta(seconds=6)).isoformat()


@pytest.mark.parametrize("environment", ["production", "test"])
async def test_equivalent_empty_window(
    hass, aioclient_mock, mock_config_entry, cap_alert, freezer, environment
):
    """Reuse only an empty baseline without rolling it forward or writing it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_config_entry.data),
        options={**mock_config_entry.options, "api_environment": environment},
        version=5,
        minor_version=2,
    )
    feed = VmaFeed(hass, aioclient_mock, entry)
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    await feed.start(snapshot())
    source = feed.coordinator
    baseline = source.data
    older = snapshot(timestamp=_SIX_BACK)
    with (
        patch.object(source._history, "remember_time") as remember,
        patch.object(source, "_schedule_revision_save") as save,
    ):
        for index, seconds in enumerate((60, 120), start=1):
            now = START + timedelta(seconds=seconds)
            freezer.move_to(now)
            await feed.poll(older)
            assert _states(feed) == {"sensor": "0", "binary_sensor": "off"}
            assert source.data is baseline and source._history.source_time == START
            report = await async_get_config_entry_diagnostics(hass, entry)
            health = report["sources"]["vma"]
            assert health["last_success"] and health["error"] is None
            assert datetime.fromisoformat(health["last_attempt_at"]) == now
            assert datetime.fromisoformat(health["last_success_at"]) == START
            stats = health["older_snapshots"]
            assert stats["total"] == stats["consecutive"] == index
            assert stats["last_lag_seconds"] == 6 and not stats["last_content_changed"]
            assert stats["rechecks"] == stats["confirmed"] == 0
        # The count bound applies even before the 150-second limit.
        freezer.tick(timedelta(seconds=1))
        await feed.poll(older)
        assert set(_states(feed).values()) == {"unavailable"}
        assert source.health.error == "older_snapshot"
        remember.assert_not_called()
        save.assert_not_called()
    await feed.poll(snapshot())
    assert _states(feed) == {"sensor": "0", "binary_sensor": "off"}
    assert source.health.older_snapshots.consecutive == 0
    assert not feed.events


@pytest.mark.parametrize(
    "case", ["late", "large", "error", "invalid", "filtered", "active", "reload"]
)
async def test_no_empty_reuse_outside_safe_baseline(vma_feed, cap_alert, freezer, case):
    feed = vma_feed
    feed.listen("krisinformation_missing_alert", "krisinformation_expired_alert")
    if case == "filtered":
        cap_alert["status"] = "Test"
    previous = snapshot(cap_alert) if case in {"filtered", "active"} else snapshot()
    await feed.start(previous)
    freezer.move_to(NEXT)
    lag = 6.001 if case == "large" else 6
    older = snapshot(timestamp=(START - timedelta(seconds=lag)).isoformat())
    if case == "error":
        await feed.poll(status=500)
    elif case == "invalid":
        await feed.poll({"timestamp": _SIX_BACK})
        assert feed.coordinator.health.error == "invalid_response"
    elif case == "late":
        await feed.poll(older)
        assert feed.coordinator.last_update_success
        freezer.move_to(START + timedelta(seconds=150.001))
    elif case == "reload":
        feed.http.clear_requests()
        feed.http.get(feed.url, json=older)
        await feed.hass.config_entries.async_reload(feed.entry.entry_id)
        await feed.hass.async_block_till_done()
        assert feed.entry.state is ConfigEntryState.SETUP_RETRY
        assert not feed.events
        return
    await feed.poll(older)
    assert feed.coordinator.health.error == "older_snapshot"
    assert set(_states(feed).values()) == {"unavailable"}
    assert feed.coordinator._history.source_time == START
    await feed.poll(previous)
    assert _states(feed)["binary_sensor"] == ("on" if case == "active" else "off")
    assert not feed.events


@pytest.mark.parametrize(
    "kind,reason", [("Alert", "new"), ("Update", "updated"), ("Cancel", "canceled")]
)
async def test_changed_older_feed_needs_current_confirmation(
    vma_feed, cap_alert, freezer, kind, reason
):
    """A fresh public revision in a lagging response deserves a bounded recheck."""
    feed = vma_feed
    await feed.start(snapshot() if kind == "Alert" else snapshot(cap_alert))
    freezer.move_to(NEXT)
    if kind == "Alert":
        await feed.poll(snapshot(timestamp=_SIX_BACK))
        freezer.tick(timedelta(minutes=1))
        await feed.poll(snapshot(timestamp=_SIX_BACK))
        freezer.tick(timedelta(minutes=1))
        message = cap_alert
    else:
        message = followup(cap_alert, kind, "latest", NEXT)
    current = snapshot(message, timestamp=NEXT)
    health = await _poll_pair(feed, snapshot(message, timestamp=_SIX_BACK), current)
    assert health["older_snapshots"]["confirmed"] == 1
    assert health["older_snapshots"]["different"] == 1
    assert _states(feed)["binary_sensor"] == ("off" if kind == "Cancel" else "on")
    await feed.poll(current)
    assert [event.data["reason"] for event in feed.events] == [reason]


@pytest.mark.parametrize(
    "kind,reason", [("Alert", "new"), ("Update", "updated"), ("Cancel", "canceled")]
)
async def test_lagging_revision_cannot_confirm_itself(
    vma_feed, cap_alert, freezer, kind, reason
):
    feed = vma_feed
    await feed.start(snapshot() if kind == "Alert" else snapshot(cap_alert))
    freezer.move_to(NEXT)
    message = (
        cap_alert if kind == "Alert" else followup(cap_alert, kind, "latest", NEXT)
    )
    older = snapshot(message, timestamp=_SIX_BACK)
    health = await _poll_pair(feed, older, older)
    assert health["error"] == "older_snapshot"
    assert health["count"] == (0 if kind == "Alert" else 1)
    assert feed.coordinator._history.source_time == START and not feed.events
    current = snapshot(message, timestamp=NEXT)
    await feed.poll(current)
    await feed.poll(current)
    assert [event.data["reason"] for event in feed.events] == [reason]


@pytest.mark.parametrize("case", ["filtered", "private", "cooldown", "large"])
async def test_changed_lag_does_not_bypass_confirmation_limits(
    vma_feed, cap_alert, freezer, case
):
    feed = vma_feed
    await feed.start(snapshot())
    freezer.move_to(NEXT)
    if case == "cooldown":
        await _poll_pair(feed, snapshot(timestamp=BEHIND), snapshot())
        freezer.tick(timedelta(minutes=1))
    elif case == "filtered":
        cap_alert["status"] = "Test"
    elif case == "private":
        cap_alert["scope"] = "Private"
    stamp = "2026-12-01T10:04:53Z" if case == "large" else _SIX_BACK
    await feed.poll(snapshot(cap_alert, timestamp=stamp))
    assert feed.coordinator.health.error == "older_snapshot" and not feed.events
    assert feed.coordinator._history.source_time == START
    if case in {"cooldown", "large"}:
        await feed.poll(snapshot(cap_alert, timestamp=NEXT))
        assert [event.data["reason"] for event in feed.events] == ["new"]
