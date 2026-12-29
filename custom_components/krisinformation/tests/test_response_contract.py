"""Verify HTTP boundaries that differ between the SR and content APIs."""

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.krisinformation.api import (
    KrisinformationApiClient,
    KrisinformationApiResponseError,
)
from custom_components.krisinformation.const import KRISINFORMATION_NEWS_URL

from .cap import snapshot


async def test_sr_requires_json_media_type(vma_feed, cap_alert) -> None:
    await vma_feed.start(snapshot(cap_alert))
    await vma_feed.poll(snapshot(), headers={"Content-Type": "text/html"})
    assert not vma_feed.coordinator.last_update_success
    assert vma_feed.coordinator.health.error == "invalid_response"
    assert not vma_feed.events
    await vma_feed.poll(
        snapshot(cap_alert),
        headers={"Content-Type": "application/vnd.sr+json; charset=UTF-8"},
    )
    assert vma_feed.coordinator.last_update_success


async def test_content_allows_json_with_legacy_media_type(hass, aioclient_mock) -> None:
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL, json=[], headers={"Content-Type": "text/plain"}
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    assert await client.async_get_news(language="sv") == ()


async def test_conflicting_test_flags_fail_closed(hass, aioclient_mock) -> None:
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL,
        json=[{"identifier": "test", "IsTest": True, "isTest": False}],
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    with pytest.raises(KrisinformationApiResponseError):
        await client.async_get_news(language="sv")


@pytest.mark.parametrize("latest_first", [False, True])
async def test_conflict_between_obsolete_revisions(hass, aioclient_mock, latest_first):
    """Only conflicts at the newest revision make the result ambiguous."""
    earlier = {"identifier": "a", "published": "2026-03-01T10:00:00Z"}
    latest = {**earlier, "updated": "2026-03-02T10:00:00Z", "headline": "Current"}
    rows = [earlier, {**earlier, "headline": "Other"}, latest]
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL, json=rows[::-1] if latest_first else rows
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    (item,) = await client.async_get_news(language="sv")
    assert item.headline == "Current"


async def test_malformed_update_is_not_a_publication_fallback(hass, aioclient_mock):
    """A broken revision date cannot be ordered against a complete revision."""
    earlier = {"identifier": "a", "published": "2026-03-01T10:00:00Z"}
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL,
        json=[
            {**earlier, "updated": "invalid", "headline": "Unknown revision"},
            {**earlier, "updated": "2026-03-02T10:00:00Z", "headline": "Current"},
        ],
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    with pytest.raises(KrisinformationApiResponseError):
        await client.async_get_news(language="sv")
