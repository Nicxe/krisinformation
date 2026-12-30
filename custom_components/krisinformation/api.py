"""Async client for the public Krisinformation API v3."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

from aiohttp import ClientError, ClientResponse, ClientResponseError, ClientSession
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.util.json import json_loads

from .const import (
    DEFAULT_TIMEOUT_SECONDS,
    INTEGRATION_VERSION,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    NEWS_DEFAULT_DAYS,
    USER_AGENT_PRODUCT,
)
from .models import NewsItem, NoticeItem

_Item = TypeVar("_Item", NewsItem, NoticeItem)
_MAX_FEED_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class NewsSnapshot:
    """Keep local filter evidence with its response, separate from visible news."""

    items: tuple[NewsItem, ...]
    unfiltered_ids: frozenset[str]


class KrisinformationApiError(Exception):
    """Base error raised for Krisinformation API failures."""


class KrisinformationApiConnectionError(KrisinformationApiError):
    """Raised when the Krisinformation API cannot be reached."""


class KrisinformationApiTimeoutError(KrisinformationApiConnectionError):
    """Raised when the content feed exceeds its request deadline."""


class KrisinformationApiResponseError(KrisinformationApiError):
    """Raised when the Krisinformation API returns an invalid response."""


class KrisinformationApiHttpError(KrisinformationApiResponseError):
    """Retain the status code without the URL, headers or server message."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


class KrisinformationApiRetry(KrisinformationApiHttpError):
    """Provide retry guidance without exposing response content."""

    def __init__(self, status: int, retry_after: str | None) -> None:
        super().__init__(status)
        self.retry_after = retry_after


def integration_user_agent() -> str:
    """Return the integration user agent sent to upstream APIs."""
    return (
        f"{USER_AGENT_PRODUCT}/{INTEGRATION_VERSION or '0.0.0'} "
        f"HomeAssistant/{HA_VERSION or 'unknown'}"
    )


async def async_read_feed(response: ClientResponse, *, vma: bool = False) -> Any:
    """Read one complete feed. Callers handle Retry-After before reading."""
    if response.status != 200:
        raise KrisinformationApiHttpError(response.status)
    if "Content-Range" in response.headers:
        raise ValueError("Partial response")
    if vma and response.content_type is not None:
        media_type = response.content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json" and not (
            media_type.startswith("application/") and media_type.endswith("+json")
        ):
            raise ValueError("Unexpected VMA media type")
    body = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(body) + len(chunk) > _MAX_FEED_BYTES:
            raise ValueError("Feed exceeds size limit")
        body.extend(chunk)
    return json_loads(body)


def _newest(items: Iterable[_Item]) -> tuple[_Item, ...]:
    """Resolve each ID before display limits, local filters and event tracking."""
    groups: dict[str, list[_Item]] = {}
    for item in items:
        if not item.identifier:
            raise KrisinformationApiResponseError("Missing content identifier")
        groups.setdefault(item.identifier, []).append(item)

    selected = []
    for group in groups.values():
        first = group[0]
        if len(group) == 1 or all(row == first for row in group):
            selected.append(first)
            continue
        if isinstance(first, NewsItem) and any(
            row.is_test != first.is_test for row in group
        ):
            raise KrisinformationApiResponseError("Conflicting news test flags")
        times = (
            (row.updated or row.published) if isinstance(row, NewsItem) else row.changed
            for row in group
        )
        if any(value is None or value.tzinfo is None for value in times):
            raise KrisinformationApiResponseError("Ambiguous content revision time")
        latest = max(group, key=lambda row: row.sort_datetime)
        if any(
            row.sort_datetime == latest.sort_datetime and row != latest for row in group
        ):
            raise KrisinformationApiResponseError("Conflicting content revisions")
        selected.append(latest)
    return tuple(sorted(selected, key=lambda item: item.sort_datetime, reverse=True))


class KrisinformationApiClient:
    """Fetch and normalize Krisinformation news and notices."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session
        self._headers = {
            "Accept": "application/json",
            "User-Agent": integration_user_agent(),
        }

    @staticmethod
    def _language_code(language: str) -> str:
        return language.split("-", maxsplit=1)[0].lower()

    @staticmethod
    def _geography_params(
        county_codes: Iterable[str] | None, all_counties: bool
    ) -> dict[str, str]:
        params = {"allCounties": str(all_counties).lower()}
        if county_codes:
            params["counties"] = ",".join(county_codes)
        return params

    async def _async_get(
        self, url: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        try:
            async with asyncio.timeout(DEFAULT_TIMEOUT_SECONDS):
                async with self._session.get(
                    url, params=params, headers=self._headers, allow_redirects=False
                ) as response:
                    if response.status in (429, 503):
                        raise KrisinformationApiRetry(
                            response.status, response.headers.get("Retry-After")
                        )
                    payload = await async_read_feed(response)
        except TimeoutError:
            raise KrisinformationApiTimeoutError(
                f"Request timed out after {DEFAULT_TIMEOUT_SECONDS} seconds"
            ) from None
        except ClientResponseError as err:
            if 200 <= err.status < 300:
                raise KrisinformationApiResponseError(
                    "Invalid response encoding"
                ) from None
            raise KrisinformationApiHttpError(err.status) from None
        except ClientError:
            raise KrisinformationApiConnectionError("Connection failed") from None
        except (TypeError, ValueError):
            raise KrisinformationApiResponseError("API returned invalid JSON") from None

        if not isinstance(payload, list) or not all(
            isinstance(item, dict) for item in payload
        ):
            raise KrisinformationApiResponseError("API response is not a list of items")
        return payload

    async def async_get_news(
        self,
        *,
        language: str,
        county_codes: Iterable[str] | None = None,
        all_counties: bool = True,
        days: int = NEWS_DEFAULT_DAYS,
        number_of_articles: int | None = None,
        include_test: bool = False,
    ) -> tuple[NewsItem, ...]:
        """Return normalized news ordered from newest to oldest."""
        snapshot = await self.async_get_news_snapshot(
            language=language,
            county_codes=county_codes,
            all_counties=all_counties,
            days=days,
            number_of_articles=number_of_articles,
            include_test=include_test,
        )
        return snapshot.items

    async def async_get_news_snapshot(
        self,
        *,
        language: str,
        county_codes: Iterable[str] | None = None,
        all_counties: bool = True,
        days: int = NEWS_DEFAULT_DAYS,
        number_of_articles: int | None = None,
        include_test: bool = False,
    ) -> NewsSnapshot:
        """Return requested articles and IDs observed before local filtering."""
        params = {
            "format": "json",
            "language": self._language_code(language),
            "includeTest": str(include_test).lower(),
            **self._geography_params(county_codes, all_counties),
        }
        if number_of_articles is None:
            params["days"] = str(days)
        else:
            params["numberOfNewsArticles"] = str(number_of_articles)

        payload = await self._async_get(KRISINFORMATION_NEWS_URL, params)
        try:
            items = _newest(NewsItem.from_api(item) for item in payload)
        except (ValueError, OverflowError):
            raise KrisinformationApiResponseError("Invalid news item") from None
        return NewsSnapshot(
            items=tuple(item for item in items if include_test or not item.is_test),
            unfiltered_ids=frozenset(item.identifier for item in items),
        )

    async def async_get_notices(
        self,
        *,
        language: str,
        county_codes: Iterable[str] | None = None,
        all_counties: bool = True,
    ) -> tuple[NoticeItem, ...]:
        """Return normalized notices ordered from newest to oldest."""
        params = {
            "format": "json",
            "language": self._language_code(language),
            **self._geography_params(county_codes, all_counties),
        }
        payload = await self._async_get(KRISINFORMATION_NOTICES_URL, params)
        try:
            return _newest(NoticeItem.from_api(item) for item in payload)
        except (ValueError, OverflowError):
            raise KrisinformationApiResponseError("Invalid notice item") from None
