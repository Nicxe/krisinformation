"""Tests for the Krisinformation API client and content models."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
import json
import traceback
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs

import pytest
from aiohttp import ClientConnectionError, ClientResponseError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.krisinformation.api import (
    KrisinformationApiClient,
    KrisinformationApiConnectionError,
    KrisinformationApiError,
    KrisinformationApiResponseError,
    KrisinformationApiTimeoutError,
    NewsSnapshot,
)
from custom_components.krisinformation.const import (
    INTEGRATION_VERSION,
    CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    NEWS_UPDATE_INTERVAL_SECONDS,
    NOTICES_UPDATE_INTERVAL_SECONDS,
    USER_AGENT_PRODUCT,
)
from custom_components.krisinformation.coordinator import (
    KrisinformationNewsCoordinator,
    KrisinformationNoticesCoordinator,
)
from custom_components.krisinformation.event_tracker import ContentEventTracker
from custom_components.krisinformation.helpers import (
    content_matches_geography,
    county_code_for_location,
    county_name_for_location,
)
from custom_components.krisinformation.models import (
    ContentArea,
    NewsItem,
    NoticeItem,
    html_to_text,
)

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)


async def test_news_request_and_normalization(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    news_response: list[dict[str, Any]],
) -> None:
    """Test documented news parameters and safe normalized output."""
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=news_response)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    items = await client.async_get_news(language="sv-SE")

    assert [item.identifier for item in items] == ["news-newer", "news-older"]
    newest = items[0]
    assert newest.headline == "Nyare & viktig nyhet"
    assert newest.body_text == "Första stycket. Råd Följ myndighetens råd."
    assert newest.links[0].as_dict() == {
        "text": "Läs mer",
        "url": "https://example.com/news",
    }
    ((_, url, _, headers),) = aioclient_mock.mock_calls
    query = parse_qs(url.query_string)
    assert query == {
        "allCounties": ["true"],
        "days": ["7"],
        "format": ["json"],
        "includeTest": ["false"],
        "language": ["sv"],
    }
    assert headers["Accept"] == "application/json"
    assert USER_AGENT_PRODUCT in headers["User-Agent"]
    assert INTEGRATION_VERSION in headers["User-Agent"]


async def test_news_count_overrides_days(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test article count follows the API contract and omits days."""
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    client = KrisinformationApiClient(async_get_clientsession(hass))

    await client.async_get_news(language="en-US", number_of_articles=12)

    ((_, url, _, _),) = aioclient_mock.mock_calls
    query = parse_qs(url.query_string)
    assert query["language"] == ["en"]
    assert query["numberOfNewsArticles"] == ["12"]
    assert "days" not in query


async def test_notices_request_and_normalization(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    notices_response: list[dict[str, Any]],
) -> None:
    """Test notice metadata is retained and ordered by change time."""
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=notices_response)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    items = await client.async_get_notices(
        language="sv-SE", county_codes=("14",), all_counties=False
    )

    assert [item.identifier for item in items] == ["notice-newer", "notice-older"]
    newest = items[0]
    assert newest.mobile_body == "Håll dig uppdaterad."
    assert newest.areas[0].description == "Västra Götalands län"
    assert newest.layout.as_dict() == {
        "background_color": "#FFCF00",
        "icon": "notices_announcement",
        "right_aligned_icon": True,
    }
    assert newest.is_smhi_weather_warning is False
    assert newest.as_dict()["is_smhi_weather_warning"] is False
    ((_, url, _, _),) = aioclient_mock.mock_calls
    query = parse_qs(url.query_string)
    assert query == {
        "allCounties": ["false"],
        "counties": ["14"],
        "format": ["json"],
        "language": ["sv"],
    }


async def test_news_timeout_raises_connection_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow response must still be reported as a connection failure."""

    async def delayed_news(method, url, data):
        await asyncio.sleep(0)
        return AiohttpClientMockResponse(method, url, json=[])

    monkeypatch.setattr(
        "custom_components.krisinformation.api.DEFAULT_TIMEOUT_SECONDS", 0
    )
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, side_effect=delayed_news)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    with pytest.raises(KrisinformationApiConnectionError, match="timed out"):
        await client.async_get_news(language="sv-SE")


async def test_invalid_payload_raises_response_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test malformed API payloads do not leak into entity data."""
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json={"unexpected": True})
    client = KrisinformationApiClient(async_get_clientsession(hass))

    with pytest.raises(KrisinformationApiResponseError):
        await client.async_get_news(language="sv-SE")


@pytest.mark.parametrize("failure", ["network", "http", "timeout", "encoding"])
async def test_api_exceptions_hide_provider_details(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    failure: str,
) -> None:
    """Keep unknown response text and request parameters out of tracebacks."""
    private = "private-provider-text"
    url = "https://example.org/private-query"
    errors = {
        "network": ClientConnectionError(f"{private} {url}"),
        "http": ClientResponseError(
            MagicMock(real_url=url), (), status=403, message=private
        ),
        "timeout": TimeoutError(private),
        "encoding": ClientResponseError(
            MagicMock(real_url=url), (), status=200, message=private
        ),
    }
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, exc=errors[failure])
    client = KrisinformationApiClient(async_get_clientsession(hass))
    with pytest.raises(KrisinformationApiError) as caught:
        await client.async_get_news(language="sv-SE")
    trace = "".join(traceback.format_exception(caught.value))
    assert private not in trace
    assert url not in trace
    if failure == "http":
        assert "403" in str(caught.value)
    if failure == "encoding":
        assert "Invalid response encoding" in str(caught.value)


@pytest.mark.parametrize(
    ("error_type", "category"),
    [
        (KrisinformationApiTimeoutError, "timeout"),
        (KrisinformationApiConnectionError, "network"),
        (KrisinformationApiResponseError, "invalid_response"),
    ],
)
async def test_content_errors_use_safe_categories(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    error_type: type[KrisinformationApiError],
    category: str,
) -> None:
    """Keep arbitrary API error descriptions out of logs and HA tracebacks."""
    private = "private-provider-text https://example.org/private-query"
    client = AsyncMock(spec=KrisinformationApiClient)
    client.async_get_notices.side_effect = error_type(private)
    entry = MockConfigEntry(domain="krisinformation", version=5)
    coordinator = KrisinformationNoticesCoordinator(hass, client, entry)
    await coordinator.async_refresh()
    assert coordinator.health.error == category
    assert coordinator.health.last_failure_at is not None
    assert coordinator.last_exception is not None
    trace = "".join(traceback.format_exception(coordinator.last_exception))
    for value in private.split():
        assert value not in trace
        assert value not in caplog.text


async def test_content_coordinators_are_independent(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    notices_response: list[dict[str, Any]],
) -> None:
    """Test a news failure does not prevent notices from updating."""
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        data=dict(mock_config_entry.data),
        options={
            **mock_config_entry.options,
            "include_news": True,
            "include_notices": True,
        },
        entry_id="independent_sources",
        version=5,
    )
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, status=503)
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=notices_response)
    client = KrisinformationApiClient(async_get_clientsession(hass))
    news = KrisinformationNewsCoordinator(hass, client, entry)
    notices = KrisinformationNoticesCoordinator(hass, client, entry)

    await news.async_refresh()
    await notices.async_refresh()

    assert news.last_update_success is False
    assert notices.last_update_success is True
    assert notices.data is not None
    assert len(notices.data) == 1
    assert news.update_interval == timedelta(seconds=NEWS_UPDATE_INTERVAL_SECONDS)
    assert notices.update_interval == timedelta(seconds=NOTICES_UPDATE_INTERVAL_SECONDS)


@pytest.mark.parametrize(
    ("include_smhi_weather_warnings", "expected_identifiers"),
    [
        (True, ["notice-newer", "notice-older"]),
        (False, ["notice-newer"]),
    ],
)
async def test_notices_coordinator_option_filters_smhi_weather_warnings(
    hass: HomeAssistant,
    notices_response: list[dict[str, Any]],
    include_smhi_weather_warnings: bool,
    expected_identifiers: list[str],
) -> None:
    """Test SMHI warnings are filtered before sensors and lifecycle events."""
    response = deepcopy(notices_response)
    response[0]["Area"] = deepcopy(response[1]["Area"])
    response[0]["Layout"]["Icon"] = "warning_SMHI_class_2"
    items = tuple(
        sorted(
            (NoticeItem.from_api(item) for item in response),
            key=lambda item: item.sort_datetime,
            reverse=True,
        )
    )
    assert items[1].is_smhi_weather_warning is True

    client = MagicMock()
    client.async_get_notices = AsyncMock(return_value=items)
    event_tracker = ContentEventTracker(hass, "local_notices")
    event_tracker.async_process = AsyncMock()
    entry = MockConfigEntry(
        domain="krisinformation",
        data={"name": "Local", "municipality": "Göteborg"},
        options={
            "language": "sv-SE",
            "include_notices": True,
            CONF_INCLUDE_SMHI_WEATHER_WARNINGS: include_smhi_weather_warnings,
            "max_items": 10,
            "include_national": False,
            "include_unlocated": False,
        },
        entry_id="local_notices",
        version=5,
    )
    coordinator = KrisinformationNoticesCoordinator(hass, client, entry, event_tracker)

    await coordinator.async_refresh()

    assert coordinator.data is not None
    assert [item.identifier for item in coordinator.data] == expected_identifiers
    processed_items = event_tracker.async_process.await_args.args[1]
    assert [item.identifier for item in processed_items] == expected_identifiers
    scope = json.loads(event_tracker.async_process.await_args.kwargs["scope"])
    assert scope["include_smhi_weather_warnings"] is include_smhi_weather_warnings


def test_html_to_text_accepts_plain_and_html_content() -> None:
    """Test text extraction is stable for mixed API fields."""
    assert html_to_text("Vanlig text") == "Vanlig text"
    assert html_to_text("<p>Rad ett<br>rad två&nbsp;</p>") == "Rad ett rad två"


def test_municipality_is_mapped_to_krisinformation_county() -> None:
    """Test local VMA selections map to the API's county-level geography."""
    assert county_code_for_location("Göteborg") == "14"
    assert county_name_for_location("Göteborg") == "Västra Götalands län"
    assert county_code_for_location("Västra Götalands län") == "14"
    assert county_code_for_location("Hela Sverige") is None


def test_geography_filter_distinguishes_national_and_unlocated() -> None:
    """Test users can independently include national and untagged content."""
    national = (ContentArea(type="Country", description="Sverige"),)
    stockholm = (ContentArea(type="County", description="Stockholms län"),)

    assert content_matches_geography(
        national,
        "Göteborg",
        include_national=True,
        include_unlocated=False,
    )
    assert not content_matches_geography(
        national,
        "Göteborg",
        include_national=False,
        include_unlocated=True,
    )
    assert not content_matches_geography(
        stockholm,
        "Göteborg",
        include_national=True,
        include_unlocated=True,
    )
    assert content_matches_geography(
        (),
        "Göteborg",
        include_national=False,
        include_unlocated=True,
    )


async def test_news_coordinator_applies_source_and_geographic_options(
    hass: HomeAssistant,
    news_response: list[dict[str, Any]],
) -> None:
    """Test news uses the derived county and local post-filtering options."""
    news_response[0]["Area"][0]["Description"] = "Västra Götalands län"
    items = tuple(NewsItem.from_api(item) for item in news_response)
    client = MagicMock()
    client.async_get_news_snapshot = AsyncMock(
        return_value=NewsSnapshot(items, frozenset(item.identifier for item in items))
    )
    entry = MockConfigEntry(
        domain="krisinformation",
        data={"name": "Local", "municipality": "Göteborg"},
        options={
            "language": "sv-SE",
            "include_news": True,
            "news_days": 14,
            "max_items": 1,
            "include_national": False,
            "include_unlocated": False,
        },
        entry_id="local_news",
        version=5,
    )
    coordinator = KrisinformationNewsCoordinator(hass, client, entry)

    await coordinator.async_refresh()

    client.async_get_news_snapshot.assert_awaited_once_with(
        language="sv-SE",
        county_codes=("14",),
        all_counties=False,
        days=14,
    )
    assert coordinator.data is not None
    assert [item.identifier for item in coordinator.data] == ["news-older"]


async def test_disabled_news_source_avoids_api_requests(
    hass: HomeAssistant,
) -> None:
    """Test disabling news avoids unnecessary cloud polling."""
    client = MagicMock()
    client.async_get_news = AsyncMock()
    client.async_get_news_snapshot = AsyncMock()
    entry = MockConfigEntry(
        domain="krisinformation",
        data={"name": "VMA only", "municipality": "Hela Sverige"},
        options={"include_news": False},
        entry_id="vma_only",
        version=5,
    )
    coordinator = KrisinformationNewsCoordinator(hass, client, entry)

    await coordinator.async_refresh()

    assert coordinator.data == ()
    client.async_get_news.assert_not_awaited()
    client.async_get_news_snapshot.assert_not_awaited()
