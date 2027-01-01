"""Data coordinators for Krisinformation content sources."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging
from typing import Any, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    KrisinformationApiClient,
    KrisinformationApiConnectionError,
    KrisinformationApiError,
    KrisinformationApiHttpError,
    KrisinformationApiRetry,
    KrisinformationApiTimeoutError,
)
from .const import (
    CONF_LANGUAGE,
    CONF_INCLUDE_NATIONAL,
    CONF_INCLUDE_NEWS,
    CONF_INCLUDE_NOTICES,
    CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
    CONF_INCLUDE_UNLOCATED,
    CONF_MAX_ITEMS,
    CONF_MUNICIPALITY,
    CONF_NEWS_DAYS,
    INCLUDE_NATIONAL_DEFAULT,
    INCLUDE_NEWS_DEFAULT,
    INCLUDE_NOTICES_DEFAULT,
    INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
    INCLUDE_UNLOCATED_DEFAULT,
    LANGUAGE_DEFAULT,
    MAX_ITEMS_DEFAULT,
    MUNICIPALITY_DEFAULT,
    NEWS_DEFAULT_DAYS,
    NEWS_UPDATE_INTERVAL_SECONDS,
    NOTICES_UPDATE_INTERVAL_SECONDS,
)
from .content_revision import ContentEdits
from .helpers import county_code_for_location, content_matches_geography
from .health import SourceHealth
from .retry import RetryPolicy, source_retry
from .runtime_data import EntryGuard
from .models import NewsItem, NoticeItem
from .event_tracker import ContentDelivery, ContentEventTracker, ContentSource

_LOGGER = logging.getLogger(__name__)


def _content_failure(
    error: KrisinformationApiError, health: SourceHealth, retry: RetryPolicy
) -> UpdateFailed:
    """Record a bounded category and only expose safe details to HA logs."""
    if isinstance(error, KrisinformationApiRetry):
        health.failure("rate_limited" if error.status == 429 else "unavailable")
        return retry.defer(error.status, error.retry_after)
    if isinstance(error, KrisinformationApiHttpError):
        health.failure("http")
        return UpdateFailed(f"HTTP {error.status}")
    if isinstance(error, KrisinformationApiTimeoutError):
        health.failure("timeout")
        return UpdateFailed("Request timed out")
    if isinstance(error, KrisinformationApiConnectionError):
        health.failure("network")
        return UpdateFailed("Connection failed")
    health.failure("invalid_response")
    return UpdateFailed("Invalid content feed response")


def _entry_option(entry: ConfigEntry, key: str, default: Any) -> Any:
    """Read an option while supporting entries created by older releases."""
    if key in entry.options:
        return entry.options[key]
    return entry.data.get(key, default)


def _display_limit(entry: ConfigEntry) -> int:
    """Accept an exact whole number from storage without rewriting saved options."""
    limit = _entry_option(entry, CONF_MAX_ITEMS, MAX_ITEMS_DEFAULT)
    return int(limit) if isinstance(limit, float) and limit.is_integer() else limit


def _content_scope(entry: ConfigEntry, source: str) -> str:
    """Return a stable key for options that change content event membership."""
    scope = {
        "source": source,
        "location": entry.data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT),
        "language": _entry_option(entry, CONF_LANGUAGE, LANGUAGE_DEFAULT),
        "include_national": _entry_option(
            entry, CONF_INCLUDE_NATIONAL, INCLUDE_NATIONAL_DEFAULT
        ),
        "include_unlocated": _entry_option(
            entry, CONF_INCLUDE_UNLOCATED, INCLUDE_UNLOCATED_DEFAULT
        ),
        "enabled": _entry_option(
            entry,
            CONF_INCLUDE_NEWS if source == "news" else CONF_INCLUDE_NOTICES,
            INCLUDE_NEWS_DEFAULT if source == "news" else INCLUDE_NOTICES_DEFAULT,
        ),
    }
    if source == "news":
        scope["days"] = _entry_option(entry, CONF_NEWS_DAYS, NEWS_DEFAULT_DAYS)
    else:
        scope["include_smhi_weather_warnings"] = _entry_option(
            entry,
            CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
            INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
        )
    return json.dumps(scope, sort_keys=True, separators=(",", ":"))


_Item = TypeVar("_Item", NewsItem, NoticeItem)


class _ContentCoordinator(DataUpdateCoordinator[tuple[_Item, ...]]):
    """Keep content events in the same loop turn as their sensor update."""

    _entry: ConfigEntry
    _edits: ContentEdits[_Item]
    _event_tracker: ContentEventTracker | None
    _delivery: ContentDelivery | None = None
    _writing: asyncio.Task[None] | None = None

    async def _async_select(
        self,
        source: ContentSource,
        items: tuple[_Item, ...],
        scope: str,
        location: str,
        unfiltered_ids: frozenset[str],
        *,
        include_smhi: bool = True,
    ) -> tuple[_Item, ...]:
        """Use the same filtered selection for history and the bounded display."""
        national = _entry_option(
            self._entry, CONF_INCLUDE_NATIONAL, INCLUDE_NATIONAL_DEFAULT
        )
        unlocated = _entry_option(
            self._entry, CONF_INCLUDE_UNLOCATED, INCLUDE_UNLOCATED_DEFAULT
        )

        def matches(item: _Item) -> bool:
            if (
                isinstance(item, NoticeItem)
                and not include_smhi
                and item.is_smhi_weather_warning
            ):
                return False
            return content_matches_geography(
                item.areas,
                location,
                include_national=national,
                include_unlocated=unlocated,
            )

        if self._event_tracker:
            selected, self._delivery = await self._event_tracker.async_process(
                source,
                items,
                scope=scope,
                unfiltered_ids=unfiltered_ids,
                edits=self._edits,
                matches=matches,
                after_listeners=True,
            )
            return selected
        selected, commit = self._edits.prepare(items, scope)
        filtered = tuple(item for item in selected if matches(item))
        commit()
        return filtered

    @callback
    def async_update_listeners(self) -> None:
        """Publish the complete filtered diff after the bounded sensor state."""
        delivery, self._delivery = self._delivery, None
        super().async_update_listeners()
        if delivery is not None and self.last_update_success:
            self._writing = delivery()

    async def async_refresh(self) -> None:
        """Keep manual refresh awaitable through its write, even on slow storage."""
        await super().async_refresh()
        if self._writing is not None:
            await asyncio.shield(self._writing)


class KrisinformationNewsCoordinator(_ContentCoordinator[NewsItem]):
    """Update Krisinformation news independently from other sources."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: KrisinformationApiClient,
        entry: ConfigEntry,
        event_tracker: ContentEventTracker | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Krisinformation news",
            update_interval=timedelta(seconds=NEWS_UPDATE_INTERVAL_SECONDS),
            config_entry=entry,
        )
        self._client = client
        self._entry = entry
        self._entry_guard = EntryGuard(entry)
        self.health = SourceHealth()
        self.retry = source_retry(
            hass, entry.entry_id, "news", NEWS_UPDATE_INTERVAL_SECONDS
        )
        self._event_tracker = event_tracker
        self._edits = (
            event_tracker.news_edits if event_tracker else ContentEdits[NewsItem]()
        )

    async def _async_update_data(self) -> tuple[NewsItem, ...]:
        self._entry_guard.ensure_current(self)
        scope = _content_scope(self._entry, "news")
        if not _entry_option(self._entry, CONF_INCLUDE_NEWS, INCLUDE_NEWS_DEFAULT):
            if self._event_tracker:
                await self._event_tracker.async_process(
                    "news", (), scope=scope, edits=self._edits
                )
            else:
                _, commit = self._edits.prepare((), scope)
                commit()
            self._entry_guard.ensure_current(self)
            return ()
        self.retry.check()
        location = self._entry.data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT)
        county_code = county_code_for_location(location)
        self.health.attempt()
        try:
            snapshot = await self._client.async_get_news_snapshot(
                language=_entry_option(self._entry, CONF_LANGUAGE, LANGUAGE_DEFAULT),
                county_codes=(county_code,) if county_code else None,
                all_counties=county_code is None,
                days=_entry_option(self._entry, CONF_NEWS_DAYS, NEWS_DEFAULT_DAYS),
            )
        except KrisinformationApiError as err:
            self._entry_guard.ensure_current(self)
            raise _content_failure(err, self.health, self.retry) from None
        self._entry_guard.ensure_current(self)
        filtered_items = await self._async_select(
            "news", snapshot.items, scope, location, snapshot.unfiltered_ids
        )
        self._entry_guard.ensure_current(self)
        self.retry.success()
        self.health.success()
        return filtered_items[: _display_limit(self._entry)]


class KrisinformationNoticesCoordinator(_ContentCoordinator[NoticeItem]):
    """Update Krisinformation notices independently from other sources."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: KrisinformationApiClient,
        entry: ConfigEntry,
        event_tracker: ContentEventTracker | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Krisinformation notices",
            update_interval=timedelta(seconds=NOTICES_UPDATE_INTERVAL_SECONDS),
            config_entry=entry,
        )
        self._client = client
        self._entry = entry
        self._entry_guard = EntryGuard(entry)
        self.health = SourceHealth()
        self.retry = source_retry(
            hass, entry.entry_id, "notices", NOTICES_UPDATE_INTERVAL_SECONDS
        )
        self._event_tracker = event_tracker
        self._edits = (
            event_tracker.notice_edits if event_tracker else ContentEdits[NoticeItem]()
        )

    async def _async_update_data(self) -> tuple[NoticeItem, ...]:
        self._entry_guard.ensure_current(self)
        scope = _content_scope(self._entry, "notices")
        if not _entry_option(
            self._entry, CONF_INCLUDE_NOTICES, INCLUDE_NOTICES_DEFAULT
        ):
            if self._event_tracker:
                await self._event_tracker.async_process(
                    "notices", (), scope=scope, edits=self._edits
                )
            else:
                _, commit = self._edits.prepare((), scope)
                commit()
            self._entry_guard.ensure_current(self)
            return ()
        self.retry.check()
        location = self._entry.data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT)
        county_code = county_code_for_location(location)
        self.health.attempt()
        try:
            items = await self._client.async_get_notices(
                language=_entry_option(self._entry, CONF_LANGUAGE, LANGUAGE_DEFAULT),
                county_codes=(county_code,) if county_code else None,
                all_counties=county_code is None,
            )
        except KrisinformationApiError as err:
            self._entry_guard.ensure_current(self)
            raise _content_failure(err, self.health, self.retry) from None
        include_smhi_weather_warnings = _entry_option(
            self._entry,
            CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
            INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
        )
        self._entry_guard.ensure_current(self)
        filtered_items = await self._async_select(
            "notices",
            items,
            scope,
            location,
            frozenset(item.identifier for item in items),
            include_smhi=include_smhi_weather_warnings,
        )
        self._entry_guard.ensure_current(self)
        self.retry.success()
        self.health.success()
        return filtered_items[: _display_limit(self._entry)]
