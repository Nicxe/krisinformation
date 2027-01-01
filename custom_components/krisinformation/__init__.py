import asyncio
import inspect
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import ClientError, ClientResponseError
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    KrisinformationApiClient,
    KrisinformationApiHttpError,
    async_read_feed,
    integration_user_agent,
)
from .card_health import async_card_health
from .const import (
    ACTIVE_ONLY_DEFAULT,
    API_ENV_PRODUCTION,
    API_ENV_TEST,
    CONF_ACTIVE_ONLY,
    CONF_API_ENV,
    CONF_INCLUDE_NATIONAL,
    CONF_INCLUDE_NEWS,
    CONF_INCLUDE_NOTICES,
    CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
    CONF_INCLUDE_UNLOCATED,
    CONF_INCLUDE_UPDATE_CANCEL,
    CONF_LANGUAGE,
    CONF_MAX_ITEMS,
    CONF_MUNICIPALITY,
    CONF_NEWS_DAYS,
    CONF_SEVERITY_MIN,
    CONF_UPDATE_INTERVAL,
    COUNTY_MAPPING,
    DEFAULT_TIMEOUT_SECONDS,
    DOMAIN,
    EVENT_CANCELED_ALERT,
    EVENT_MISSING_ALERT,
    EVENT_EXPIRED_ALERT,
    EVENT_TRANSLATED_ALERT,
    EVENT_TEST_MISSING_ALERT,
    EVENT_TEST_EXPIRED_ALERT,
    EVENT_TEST_TRANSLATED_ALERT,
    EVENT_NEW_ALERT,
    EVENT_UPDATED_ALERT,
    EVENT_TEST_CANCELED_ALERT,
    EVENT_TEST_NEW_ALERT,
    EVENT_TEST_UPDATED_ALERT,
    INCLUDE_UPDATE_CANCEL_DEFAULT,
    INCLUDE_NATIONAL_DEFAULT,
    INCLUDE_NEWS_DEFAULT,
    INCLUDE_NOTICES_DEFAULT,
    INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
    INCLUDE_UNLOCATED_DEFAULT,
    LANGUAGE_DEFAULT,
    MAX_ITEMS_DEFAULT,
    MUNICIPALITY_DEFAULT,
    MUNICIPALITY_MAPPING,
    NEWS_DEFAULT_DAYS,
    PRODUCTION_BASE_URL,
    SEVERITY_MIN_DEFAULT,
    SEVERITY_ORDER,
    TEST_BASE_URL,
    UPDATE_INTERVAL_DEFAULT_SECONDS,
    VMA_PRODUCTION_STATUSES,
    VMA_TEST_STATUSES,
    VMA_UPDATE_INTERVAL_SECONDS,
)
from .coordinator import (
    KrisinformationNewsCoordinator,
    KrisinformationNoticesCoordinator,
)
from .event_tracker import ContentEventTracker
from .frontend import async_setup_frontend
from .health import VmaHealth
from .helpers import (
    legacy_location_slug,
    vma_active_unique_id,
    vma_count_unique_id,
    vma_device_identifier,
)
from .retry import remove_retries, source_retry
from .revision_history import RevisionHistory, fallback_key
from .runtime_data import EntryGuard, KrisinformationRuntimeData
from .vma import (
    FutureReplacement,
    InvalidFeed,
    continuing_fallbacks,
    expired,
    multilingual_expiries,
    parse_time,
    resolve_incidents,
    snapshot_content,
    validate_feed,
)

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_VMA_RECHECK_DELAY = 3
_VMA_RECHECK_LAG = timedelta(seconds=3)
_VMA_RECHECK_INTERVAL = timedelta(minutes=5)
_VMA_MAX_LAG = timedelta(seconds=6)
_VMA_EMPTY_MAX_AGE = timedelta(seconds=150)
_VMA_EMPTY_MAX_POLLS = 2

_EVENT_NAMES = {
    API_ENV_PRODUCTION: {
        "new": EVENT_NEW_ALERT,
        "updated": EVENT_UPDATED_ALERT,
        "canceled": EVENT_CANCELED_ALERT,
        "missing": EVENT_MISSING_ALERT,
        "expired": EVENT_EXPIRED_ALERT,
        "translated": EVENT_TRANSLATED_ALERT,
    },
    API_ENV_TEST: {
        "new": EVENT_TEST_NEW_ALERT,
        "updated": EVENT_TEST_UPDATED_ALERT,
        "canceled": EVENT_TEST_CANCELED_ALERT,
        "missing": EVENT_TEST_MISSING_ALERT,
        "expired": EVENT_TEST_EXPIRED_ALERT,
        "translated": EVENT_TEST_TRANSLATED_ALERT,
    },
}

_RE_WHITESPACE = re.compile(r"\s+")


def _sanitize_text(value: Optional[str]) -> Optional[str]:
    """Normalize text from SR VMA API (CRLF/newlines/odd whitespace)."""
    if value is None:
        return None
    if not isinstance(value, str):
        # Defensive: keep non-string as-is rather than crashing
        return value  # type: ignore[return-value]

    # Normalize newlines: CRLF/CR -> LF
    text = value.replace("\r\n", "\n").replace("\r", "\n")

    # Normalize any whitespace (spaces, tabs, newlines) into a single space
    # This avoids odd-looking multiline rendering in HA attributes.
    text = _RE_WHITESPACE.sub(" ", text)
    return text.strip()


def _get_geocode(selected: Optional[str]) -> str:
    if not selected or selected == "Hela Sverige":
        return ""
    if selected.endswith("län"):
        return COUNTY_MAPPING.get(selected, "")
    return MUNICIPALITY_MAPPING.get(selected, "")


_REMINDER_FAILURES = f"{DOMAIN}_reminder_failures"


@callback
def _test_event_reminder(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Link the reminder to its entry without exporting a title or a location."""
    failures = hass.data.setdefault(_REMINDER_FAILURES, set())
    try:
        # Core added the entry link in 2026.11. Never retry a TypeError
        # from inside the registry as a second call with different arguments.
        link = {}
        if "config_entry_id" in inspect.signature(ir.async_create_issue).parameters:
            link["config_entry_id"] = entry.entry_id
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"test_event_migration_{entry.entry_id}",
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="test_event_migration",
            **link,
        )
    except Exception as err:
        if entry.entry_id not in failures:
            _LOGGER.warning(
                "Cannot create test event reminder (%s), will retry on reload",
                type(err).__name__,
            )
            failures.add(entry.entry_id)
        return False
    failures.discard(entry.entry_id)
    return True


@callback
def _remove_reminder(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Unlinked persistent issues on older Core must be removed explicitly."""
    failures = hass.data.setdefault(_REMINDER_FAILURES, set())
    try:
        ir.async_delete_issue(hass, DOMAIN, f"test_event_migration_{entry.entry_id}")
    except Exception as err:
        if entry.entry_id not in failures:
            _LOGGER.warning(
                "Cannot remove test event reminder (%s)", type(err).__name__
            )
            failures.add(entry.entry_id)
        return
    failures.discard(entry.entry_id)


async def async_setup(hass, config):
    # Core exports all persistent issues for this domain, even for other entries.
    registry = ir.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        issue = registry.async_get_issue(
            DOMAIN, f"test_event_migration_{entry.entry_id}"
        )
        if issue and issue.translation_placeholders:
            _test_event_reminder(hass, entry)
    websocket_api.async_register_command(hass, async_card_health)
    # Slow dashboard storage must not delay time-sensitive feed setup.
    hass.async_create_task(async_setup_frontend(hass), "Install alert card")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    await _async_migrate_registry_identifiers(hass, entry)
    session = async_get_clientsession(hass)
    coordinator = KrisinformationDataUpdateCoordinator(
        hass, session, entry, timedelta(seconds=VMA_UPDATE_INTERVAL_SECONDS)
    )
    if coordinator.environment == API_ENV_PRODUCTION:
        _remove_reminder(hass, entry)
    api_client = KrisinformationApiClient(session)
    guard = EntryGuard(entry)
    event_tracker = ContentEventTracker(hass, entry.entry_id, guard)
    entry.async_on_unload(event_tracker.async_close)
    news_coordinator = KrisinformationNewsCoordinator(
        hass, api_client, entry, event_tracker
    )
    notices_coordinator = KrisinformationNoticesCoordinator(
        hass, api_client, entry, event_tracker
    )

    async def first_refresh(source: DataUpdateCoordinator) -> None:
        try:
            await source.async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            # One failed feed must not prevent setup of the other sources.
            # Its first listener starts polling and the retry guard still applies.
            return

    async def prepare_content() -> None:
        await event_tracker.async_load()
        await asyncio.gather(
            first_refresh(news_coordinator), first_refresh(notices_coordinator)
        )

    await asyncio.gather(first_refresh(coordinator), prepare_content())
    if not guard.current:
        # Core cleans up this attempt and retries with the final saved settings.
        # Do not forward any platforms using a mix of old and new results.
        raise ConfigEntryNotReady()
    enabled: list[DataUpdateCoordinator] = [coordinator]
    for key, default, source in (
        (CONF_INCLUDE_NEWS, INCLUDE_NEWS_DEFAULT, news_coordinator),
        (CONF_INCLUDE_NOTICES, INCLUDE_NOTICES_DEFAULT, notices_coordinator),
    ):
        if entry.options.get(key, entry.data.get(key, default)):
            enabled.append(source)
    if not any(source.last_update_success for source in enabled):
        wait = min(
            getattr(source.last_exception, "retry_after", None)
            or source.update_interval.total_seconds()
            for source in enabled
        )
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="sources_unavailable",
            **(
                {"retry_after": wait}
                if hasattr(ConfigEntryNotReady, "retry_after")
                else {}
            ),
        )
    for source in enabled:
        if not source.last_update_success:
            _LOGGER.warning(
                "%s unavailable during setup, retrying automatically", source.name
            )

    entry.runtime_data = KrisinformationRuntimeData(
        vma_coordinator=coordinator,
        api_client=api_client,
        news_coordinator=news_coordinator,
        notices_coordinator=notices_coordinator,
        event_tracker=event_tracker,
    )

    await hass.config_entries.async_forward_entry_setups(
        entry, ["sensor", "binary_sensor"]
    )

    runtime = entry.runtime_data
    reload_scheduled = False

    async def _options_update_listener(hass: HomeAssistant, updated_entry: ConfigEntry):
        nonlocal reload_scheduled
        if reload_scheduled:
            return
        reload_scheduled = True
        # HA starts listener tasks eagerly. Coalesce edits in this loop turn
        # before creating the next coordinator from the final saved options.
        await asyncio.sleep(0)
        if getattr(updated_entry, "runtime_data", None) is not runtime:
            return
        if (
            updated_entry.data == coordinator.config
            and updated_entry.options == coordinator.options
        ):
            reload_scheduled = False
            return
        hass.config_entries.async_schedule_reload(updated_entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_options_update_listener))
    # A user can submit a second change while the initial requests are waiting.
    if entry.data != coordinator.config or entry.options != coordinator.options:
        await _options_update_listener(hass, entry)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Release per-source pauses and history after permanent removal."""
    remove_retries(hass, entry.entry_id)
    _remove_reminder(hass, entry)
    hass.data[_REMINDER_FAILURES].discard(entry.entry_id)
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        history = RevisionHistory(hass, entry.entry_id, "", "")
        tracker = ContentEventTracker(hass, entry.entry_id)
    else:
        # Core can still remove the entry after a platform failed to unload.
        # Stop late responses and use the original locks and pending timers.
        for source in (
            runtime.vma_coordinator,
            runtime.news_coordinator,
            runtime.notices_coordinator,
        ):
            source._entry_guard.close()
        history = runtime.vma_coordinator._history
        tracker = runtime.event_tracker
    await asyncio.gather(history.async_remove(), tracker.async_remove())


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, ["sensor", "binary_sensor"]
    )
    if unload_ok:
        entry.runtime_data = None
    return unload_ok


async def _async_migrate_registry_identifiers(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Migrate location-dependent entity and device identifiers."""
    municipality = entry.data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT)
    legacy_slug = legacy_location_slug(municipality)
    legacy_unique_ids = {
        f"krisinformation_sensor_{legacy_slug}_{entry.entry_id}": vma_count_unique_id(
            entry.entry_id
        ),
        f"krisinformation_active_{legacy_slug}_{entry.entry_id}": vma_active_unique_id(
            entry.entry_id
        ),
    }

    @callback
    def _migrate_entity(entity_entry: er.RegistryEntry) -> dict[str, str] | None:
        if new_unique_id := legacy_unique_ids.get(entity_entry.unique_id):
            return {"new_unique_id": new_unique_id}
        return None

    await er.async_migrate_entries(hass, entry.entry_id, _migrate_entity)

    device_registry = dr.async_get(hass)
    legacy_identifier = (DOMAIN, f"{legacy_slug}_{entry.entry_id}")
    if get_device := getattr(device_registry, "async_get_device_by_identifier", None):
        device = get_device(legacy_identifier, entry.entry_id)
    else:
        # Home Assistant versions before 2026.8 lack the scoped lookup API.
        device = next(
            (
                candidate
                for candidate in dr.async_entries_for_config_entry(
                    device_registry, entry.entry_id
                )
                if legacy_identifier in candidate.identifiers
            ),
            None,
        )
    if device is not None:
        device_registry.async_update_device(
            device.id,
            new_identifiers=(device.identifiers - {legacy_identifier})
            | {vma_device_identifier(entry.entry_id)},
        )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old entry to the latest version."""
    if entry.version == 1:
        _LOGGER.debug("Migrating config entry from v1 to v2")

        # Keep existing data as-is (name, municipality)
        new_data = {**entry.data}

        # Initialize options with sensible defaults introduced in v2
        new_options = {
            CONF_LANGUAGE: LANGUAGE_DEFAULT,
            CONF_ACTIVE_ONLY: ACTIVE_ONLY_DEFAULT,
            CONF_INCLUDE_UPDATE_CANCEL: INCLUDE_UPDATE_CANCEL_DEFAULT,
            CONF_SEVERITY_MIN: SEVERITY_MIN_DEFAULT,
            CONF_UPDATE_INTERVAL: UPDATE_INTERVAL_DEFAULT_SECONDS,
        }

        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            options=new_options,
            version=2,
        )

        _LOGGER.info("Migration to v2 successful")
    if entry.version == 2:
        _LOGGER.debug("Migrating config entry from v2 to v3")
        # Ensure API environment option exists and defaults to production
        new_options = {**entry.options}
        if CONF_API_ENV not in new_options:
            new_options[CONF_API_ENV] = API_ENV_PRODUCTION
        hass.config_entries.async_update_entry(
            entry,
            options=new_options,
            version=3,
        )
        _LOGGER.info("Migration to v3 successful")
    if entry.version == 3:
        _LOGGER.debug("Migrating config entry from v3 to v4")
        new_data = dict(entry.data)
        new_options = dict(entry.options)
        option_defaults = {
            CONF_LANGUAGE: LANGUAGE_DEFAULT,
            CONF_INCLUDE_UPDATE_CANCEL: INCLUDE_UPDATE_CANCEL_DEFAULT,
            CONF_SEVERITY_MIN: SEVERITY_MIN_DEFAULT,
            CONF_API_ENV: API_ENV_PRODUCTION,
            CONF_INCLUDE_NEWS: INCLUDE_NEWS_DEFAULT,
            CONF_INCLUDE_NOTICES: INCLUDE_NOTICES_DEFAULT,
            CONF_NEWS_DAYS: NEWS_DEFAULT_DAYS,
            CONF_MAX_ITEMS: MAX_ITEMS_DEFAULT,
            CONF_INCLUDE_NATIONAL: INCLUDE_NATIONAL_DEFAULT,
            CONF_INCLUDE_UNLOCATED: INCLUDE_UNLOCATED_DEFAULT,
        }
        for key, default in option_defaults.items():
            if key not in new_options:
                new_options[key] = new_data.get(key, default)
            new_data.pop(key, None)
        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            options=new_options,
            version=4,
        )
        _LOGGER.info("Migration to v4 successful")
    if entry.version == 4:
        _LOGGER.debug("Migrating config entry from v4 to v5")
        new_options = dict(entry.options)
        new_options.setdefault(
            CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
            INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
        )
        hass.config_entries.async_update_entry(
            entry,
            options=new_options,
            version=5,
        )
        _LOGGER.info("Migration to v5 successful")
    if entry.version == 5 and entry.minor_version < 2:
        if entry.options.get(
            CONF_API_ENV, entry.data.get(CONF_API_ENV)
        ) == API_ENV_TEST and not _test_event_reminder(hass, entry):
            # The reminder is the only 5.2 migration. Leave it pending so
            # Core retries it on the next load, without blocking live data.
            return True
        hass.config_entries.async_update_entry(entry, minor_version=2)
    return True


@dataclass(frozen=True, slots=True)
class _VmaDelivery:
    """Events for exactly one accepted coordinator result."""

    result: dict[str, list[dict]]
    events: tuple[tuple[dict, str], ...]


class KrisinformationDataUpdateCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, session, config_entry, update_interval):
        super().__init__(
            hass,
            _LOGGER,
            name="Krisinformation Data Update Coordinator",
            update_interval=update_interval,
            config_entry=config_entry,
        )
        self.session = session
        self.config_entry = config_entry
        self._entry_guard = EntryGuard(config_entry)
        self.config = config_entry.data
        self.options = config_entry.options
        self.environment = self._get_effective_option(CONF_API_ENV, API_ENV_PRODUCTION)
        self._history = RevisionHistory(
            hass,
            config_entry.entry_id,
            self.environment,
            self.config.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT),
        )
        config_entry.async_on_unload(self._history.async_close)

        # State tracking for events
        self._incident_state: Dict[str, Dict[str, Any]] = {}
        self._fallbacks: dict[str, dict] = {}
        self._events_initialized = False
        self._delivery: _VmaDelivery | None = None
        self._selected_languages: set[tuple[str, str]] = set()
        self._source_content: dict[str, tuple] | None = None

        self._user_agent = self._compose_user_agent()

        self.health = VmaHealth()
        self.retry = source_retry(
            hass,
            config_entry.entry_id,
            f"vma_{self.environment}",
            VMA_UPDATE_INTERVAL_SECONDS,
        )

    async def _async_setup(self) -> None:
        await self._history.async_load()

    def _get_effective_option(self, key: str, default: Any) -> Any:
        # Prefer options; fallback to original data for first-time setup values
        if key in self.options:
            return self.options.get(key)
        return self.config.get(key, default)

    def _get_language(self) -> str:
        return self._get_effective_option(CONF_LANGUAGE, LANGUAGE_DEFAULT)

    def _get_filters(self) -> Dict[str, Any]:
        return {
            "include_update_cancel": self._get_effective_option(
                CONF_INCLUDE_UPDATE_CANCEL, INCLUDE_UPDATE_CANCEL_DEFAULT
            ),
            "severity_min": self._get_effective_option(
                CONF_SEVERITY_MIN, SEVERITY_MIN_DEFAULT
            ),
            "statuses": VMA_TEST_STATUSES
            if self.environment == API_ENV_TEST
            else VMA_PRODUCTION_STATUSES,
        }

    def _compose_url_and_params(self) -> Tuple[str, Dict[str, str]]:
        selected = self.config.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT)
        geocode = _get_geocode(selected)
        # Determine API environment
        if self.environment not in (API_ENV_PRODUCTION, API_ENV_TEST):
            raise UpdateFailed("Invalid VMA environment")
        url = TEST_BASE_URL if self.environment == API_ENV_TEST else PRODUCTION_BASE_URL
        params: Dict[str, str] = {}
        if geocode:
            params["geocode"] = geocode
        return url, params

    def _compose_user_agent(self) -> str:
        return integration_user_agent()

    def _build_headers(self) -> Dict[str, str]:
        return {"User-Agent": self._user_agent, "Accept": "application/json"}

    async def _async_fetch_snapshot(
        self, *, recheck: bool = False
    ) -> tuple[datetime, list[dict], dict[str, tuple]]:
        """Validate one complete response without changing incidents or events."""
        self._entry_guard.ensure_current(self)
        self.retry.check()
        url, params = self._compose_url_and_params()
        headers = self._build_headers()
        if recheck:
            headers["Cache-Control"] = "no-cache"
            self.retry.recheck_after = dt_util.utcnow() + _VMA_RECHECK_INTERVAL
            self.health.older_snapshots.rechecks += 1
        self.health.attempt()
        try:
            async with self.session.get(
                url, params=params, headers=headers, allow_redirects=False
            ) as response:
                self._entry_guard.ensure_current(self)
                self.health.observe_headers(response.headers)
                if response.status in (429, 503):
                    self.health.failure(
                        "rate_limited" if response.status == 429 else "unavailable"
                    )
                    raise self.retry.defer(
                        response.status, response.headers.get("Retry-After")
                    )
                data = await async_read_feed(response, vma=True)
        except (TimeoutError, UpdateFailed):
            raise
        except (ClientResponseError, KrisinformationApiHttpError) as err:
            self._entry_guard.ensure_current(self)
            if isinstance(err, ClientResponseError) and 200 <= err.status < 300:
                self.health.failure("invalid_response")
                raise UpdateFailed("Invalid VMA response encoding") from None
            self.health.failure("http")
            raise UpdateFailed(f"VMA API returned HTTP {err.status}") from None
        except ClientError:
            self._entry_guard.ensure_current(self)
            self.health.failure("network")
            raise UpdateFailed("VMA API network error") from None
        except (ValueError, TypeError):
            self._entry_guard.ensure_current(self)
            self.health.failure("invalid_response")
            raise UpdateFailed("Invalid VMA response encoding") from None

        self._entry_guard.ensure_current(self)
        timestamp, records = validate_feed(data, dt_util.utcnow())
        return timestamp, records, snapshot_content(records)

    def _can_keep_empty(
        self, records: list[dict], now: datetime, lag: timedelta
    ) -> bool:
        """Only reuse a confirmed raw empty feed from this loaded coordinator."""
        last = self.health.last_success_at
        return (
            not records
            and self._source_content == {}
            # Preserve the existing confirmation for an isolated <=3s skew.
            and (lag > _VMA_RECHECK_LAG or self.health.older_snapshots.consecutive > 0)
            and not self._incident_state
            and not self._fallbacks
            and not self._history.deferred
            and self.last_update_success
            and self.health.error is None
            and last is not None
            and timedelta(0) <= now - last <= _VMA_EMPTY_MAX_AGE
            and self.health.older_snapshots.consecutive < _VMA_EMPTY_MAX_POLLS
        )

    def _can_recheck(
        self,
        records: list[dict],
        now: datetime,
        last_poll: datetime | None,
        changed: bool,
    ) -> bool:
        """Recheck a regular poll, never apply a lagging revision directly."""
        if (
            not self.last_update_success
            or last_poll is None
            or abs((now - last_poll).total_seconds() - VMA_UPDATE_INTERVAL_SECONDS)
            > DEFAULT_TIMEOUT_SECONDS
            or (self.retry.recheck_after is not None and now < self.retry.recheck_after)
        ):
            return False
        if not changed:
            return self._same_incidents(records, now)
        return self._source_content is not None and any(
            record["status"] == "Actual"
            and record["scope"] == "Public"
            and record["msgType"] in {"Alert", "Update", "Cancel"}
            and record["identifier"] not in self._source_content
            for record in records
        )

    async def _async_update_data(self):
        rechecked = False
        try:
            # One deadline for both requests and the pause. The older response
            # never reaches the event processor, even if confirmation fails.
            async with asyncio.timeout(DEFAULT_TIMEOUT_SECONDS):
                last_attempt = self.health.last_attempt_at
                timestamp, records, content = await self._async_fetch_snapshot()
                previous = self._history.source_time
                now = dt_util.utcnow()
                if (
                    previous is not None
                    and timestamp < previous <= now
                    and previous - timestamp <= _VMA_MAX_LAG
                ):
                    lag = previous - timestamp
                    if self._can_keep_empty(records, now, lag):
                        # No new success time, storage checkpoint or event delivery.
                        self.health.older(lag.total_seconds(), False, pending=True)
                        return self.data
                    changed = content != self._source_content
                    # A new warning can follow two held polls. Measure its cadence
                    # from the last request without extending the empty window.
                    last = last_attempt if changed else self.health.last_success_at
                    if (changed or lag <= _VMA_RECHECK_LAG) and self._can_recheck(
                        records, now, last, changed
                    ):
                        self.health.older(lag.total_seconds(), changed, pending=True)
                        await asyncio.sleep(_VMA_RECHECK_DELAY)
                        timestamp, records, content = await self._async_fetch_snapshot(
                            recheck=True
                        )
                        previous = self._history.source_time
                        rechecked = True
            if previous is not None and timestamp < previous:
                # Only a harmless clock correction can reuse the last result.
                # Never advance events or move the saved SR time backwards.
                if (
                    not rechecked
                    and timestamp >= now
                    and content == self._source_content
                    and self._same_incidents(records, now)
                ):
                    # A correction counts as a successful poll. Retry any
                    # failed checkpoints using only the accepted boundaries.
                    self._history.remember_time(previous, content_changed=False)
                    if not self._history.revision_storage_healthy:
                        self._delivery = _VmaDelivery(self.data, ())
                    self.retry.success()
                    self.health.success()
                    return self.data
                self.health.older(
                    (previous - timestamp).total_seconds(),
                    None
                    if self._source_content is None
                    else content != self._source_content,
                )
                raise UpdateFailed("VMA snapshot predates the last successful one")
            try:
                result = self._process_snapshot(records=records)
            except FutureReplacement as err:
                # The SR clock, incident history and listeners keep the last
                # accepted snapshot. Only remember how long a Cancel must last.
                if err.deferred != self._history.deferred:
                    self._history.deferred = err.deferred
                    self._schedule_revision_save()
                raise
        except TimeoutError:
            self._entry_guard.ensure_current(self)
            self.health.failure("timeout")
            raise UpdateFailed(
                f"VMA API request timed out after {DEFAULT_TIMEOUT_SECONDS} seconds"
            ) from None
        except InvalidFeed as err:
            self.health.failure("invalid_response")
            raise UpdateFailed(f"Invalid VMA response: {err}") from err

        # Do not yield between accepting the feed and updating HA's listeners.
        self._history.remember_time(
            timestamp, content_changed=content != self._source_content
        )
        self._source_content = content
        self.retry.success()
        self.health.success()
        if rechecked:
            self.health.older_snapshots.confirmed += 1
        return result

    def _same_incidents(self, records: list[dict], now: datetime) -> bool:
        """Check time-dependent CAP validity without committing revision changes."""
        statuses = self._get_filters()["statuses"]
        if self._fallbacks != continuing_fallbacks(
            records, self._fallbacks, statuses, now
        ):
            return False
        selected = resolve_incidents(
            self._normalize_data(
                {"alerts": records}, self._get_language(), self._fallbacks
            ),
            statuses,
            now,
            self._history.records.copy(),
            set(),
            future=self._history.deferred.copy(),
            previous=self._incident_state if self._events_initialized else None,
            retention=multilingual_expiries(records),
        )
        return {
            key: msg["identifier"]
            for key, msg in selected.items()
            if not expired(msg, now)
        } == {key: msg["identifier"] for key, msg in self._incident_state.items()}

    @callback
    def async_update_listeners(self) -> None:
        """Publish after enabled entities have written this result to HA."""
        delivery, self._delivery = self._delivery, None
        super().async_update_listeners()
        if (
            delivery is None
            or delivery.result is not self.data
            or not self.last_update_success
            or not self._entry_guard.current
        ):
            return
        for message, reason in delivery.events:
            self._publish_event(message, reason)
        self._schedule_revision_save()

    @callback
    def _schedule_revision_save(self) -> None:
        # Own the write independently of the scheduled refresh. A reload
        # drains the writer even if it cancels that refresh.
        self.config_entry.async_create_task(
            self.hass,
            self._async_save_revisions(),
            "Save VMA revisions",
            eager_start=True,
        )

    async def _async_save_revisions(self) -> None:
        """Finish an accepted write without claiming success for new settings."""
        await self._history.async_save()
        if not self._entry_guard.current:
            self.last_update_success = False

    def _normalize_data(
        self,
        raw: Dict[str, Any],
        language: str,
        continuing: dict[str, dict] | None = None,
    ) -> List[Dict[str, Any]]:
        # Prefer an already selected, still valid fallback over a newly
        # inserted third language. Read the text only from the new response.
        languages = {
            message["identifier"]: message["info"]["language"]
            for message in (continuing or {}).values()
        }
        alerts = raw.get("alerts") or []
        normalized: List[Dict[str, Any]] = []
        for alert in alerts:
            if not isinstance(alert, dict):
                continue
            info_list = alert.get("info") or []
            info_obj = None
            for i in info_list:
                if i and i.get("language") == language:
                    info_obj = i
                    break
            if info_obj is None and info_list:
                prior = languages.get(alert.get("identifier"))
                info_obj = (
                    next(
                        (
                            block
                            for block in info_list
                            if block.get("language") == prior
                        ),
                        info_list[0],
                    )
                    if prior
                    else info_list[0]
                )

            area_list = info_obj.get("area") if info_obj else []
            resources = info_obj.get("resource") if info_obj else []

            normalized.append(
                {
                    "identifier": alert.get("identifier"),
                    "sender": alert.get("sender"),
                    "status": alert.get("status"),
                    "msgType": alert.get("msgType"),
                    "scope": alert.get("scope"),
                    "references": alert.get("references"),
                    "note": alert.get("note"),
                    "incidents": alert.get("incidents"),
                    "sent": alert.get("sent"),
                    "info": {
                        "language": info_obj.get("language") if info_obj else None,
                        "category": info_obj.get("category") if info_obj else None,
                        "event": info_obj.get("event") if info_obj else None,
                        "responseType": info_obj.get("responseType")
                        if info_obj
                        else None,
                        "urgency": info_obj.get("urgency") if info_obj else None,
                        "severity": info_obj.get("severity") if info_obj else None,
                        "certainty": info_obj.get("certainty") if info_obj else None,
                        "effective": info_obj.get("effective") if info_obj else None,
                        "onset": info_obj.get("onset") if info_obj else None,
                        "expires": info_obj.get("expires") if info_obj else None,
                        "headline": _sanitize_text(info_obj.get("headline"))
                        if info_obj
                        else None,
                        "description": _sanitize_text(info_obj.get("description"))
                        if info_obj
                        else None,
                        "instruction": _sanitize_text(info_obj.get("instruction"))
                        if info_obj
                        else None,
                        "contact": info_obj.get("contact") if info_obj else None,
                        "senderName": info_obj.get("senderName") if info_obj else None,
                        "parameters": (info_obj.get("parameters") or [])
                        if info_obj
                        else [],
                        "web": info_obj.get("web") if info_obj else None,
                        "area": area_list or [],
                        "resource": resources or [],
                    },
                }
            )
        return normalized

    @staticmethod
    def _meets_severity(message: dict, filters: dict) -> bool:
        severity = message["info"]["severity"]
        minimum = filters["severity_min"]
        return (
            severity not in SEVERITY_ORDER
            or minimum not in SEVERITY_ORDER
            or SEVERITY_ORDER.index(severity) >= SEVERITY_ORDER.index(minimum)
        )

    def _initial_fallbacks(
        self, records: list[dict], now: datetime
    ) -> tuple[dict[str, dict], set[tuple[str, str]]]:
        """Rebuild only matching fallback candidates from the first live response."""
        candidates = {}
        seen = set()
        preferred = self._get_language()
        selection = fallback_key(preferred, preferred)
        for record in records:
            if record["msgType"] not in {"Alert", "Update"}:
                continue
            matches = {}
            for incident in record["incidents"].split():
                row = self._history.records.get(incident)
                if (
                    not row
                    or row["until"] <= now.timestamp()
                    or row["id"] != record["identifier"]
                    or row["kind"] != record["msgType"]
                    or row["sent"] != parse_time(record["sent"]).timestamp()
                ):
                    continue
                if row.get("selected_language") == selection:
                    seen.add((incident, record["identifier"]))
                if isinstance(row.get("fallback"), str):
                    matches.setdefault(row["fallback"], []).append(incident)
            if not matches:
                continue
            for block in record["info"]:
                language = block["language"]
                incidents = matches.get(fallback_key(preferred, language))
                if not incidents:
                    continue
                (message,) = self._normalize_data({"alerts": [record]}, language)
                for incident in incidents:
                    candidates[incident] = {
                        **message,
                        "incident_id": incident,
                        "environment": self.environment,
                    }
                    if self._history.records[incident].get("preferred_seen") is True:
                        seen.add((incident, record["identifier"]))
        return candidates, seen

    def _process_snapshot(
        self, messages: list[dict] | None = None, *, records: list[dict] | None = None
    ) -> dict[str, list[dict]]:
        """Use the same revisions for states and events, before display filters."""
        filters = self._get_filters()
        now = dt_util.utcnow()
        previous = self._fallbacks
        seen = set()
        if not self._events_initialized:
            previous, seen = self._initial_fallbacks(records or [], now)
        continuing = continuing_fallbacks(
            records or [], previous, filters["statuses"], now
        )
        if messages is None:
            messages = self._normalize_data(
                {"alerts": records}, self._get_language(), continuing
            )
        repeated_cancels: set[str] = set()
        current = resolve_incidents(
            messages,
            filters["statuses"],
            now,
            self._history.records,
            repeated_cancels,
            future=self._history.deferred,
            previous=self._incident_state if self._events_initialized else None,
            retention=multilingual_expiries(records or []),
        )
        expired_ids = {key for key, message in current.items() if expired(message, now)}
        for key in expired_ids:
            del current[key]
        if seen:
            # Only a live, matching incident can carry a prior delivery forward.
            self._selected_languages = {
                (key, message["identifier"])
                for key, message in (continuing | current).items()
                if (key, message["identifier"]) in seen
            }
        active = []
        updates = []
        for message in current.values():
            message["environment"] = self.environment
            if not self._meets_severity(message, filters):
                continue
            if message["msgType"] != "Cancel":
                active.append(message)
            if filters["include_update_cancel"] and message["msgType"] in {
                "Update",
                "Cancel",
            }:
                updates.append(message)
        result = {"alerts": active, "messages": updates}
        self._delivery = _VmaDelivery(
            result,
            tuple(
                self._snapshot_events(
                    current, expired_ids, now, repeated_cancels, continuing
                )
            ),
        )
        return result

    @callback
    def _publish_event(self, message: dict, reason: str) -> None:
        """Attach stable automation context without changing the sensor snapshot."""
        language = message["info"]["language"] or ""
        self.hass.bus.async_fire(
            _EVENT_NAMES[self.environment][reason],
            {
                **message,
                "config_entry_id": self.config_entry.entry_id,
                "source": "vma",
                "reason": reason,
                "confirmed": reason not in {"missing", "expired"},
                "revision": f"{message['identifier']}:{language}",
            },
        )

    def _snapshot_events(
        self,
        current: dict[str, dict],
        expired_ids: set[str],
        now: datetime,
        repeated_cancels: set[str],
        continuing: dict[str, dict],
    ) -> Iterator[tuple[dict, str]]:
        """Compare complete snapshots. Reserve canceled for explicit CAP Cancel."""
        previous_state = self._fallbacks | self._incident_state
        self._incident_state = current
        # A preferred translation can hide an already delivered language.
        # Never restore that language to the sensor or past a newer boundary.
        self._fallbacks = {
            key: message
            for key, message in continuing.items()
            if self._history.records.get(key, {}).get("id") == message["identifier"]
        }
        self._fallbacks.update(
            (key, message)
            for key, message in current.items()
            if message["msgType"] != "Cancel"
            and message["info"]["language"] != self._get_language()
        )
        present = self._fallbacks | current
        # Remember a delivered language only while this incident revision exists.
        selected = {
            (incident, message["identifier"])
            for incident, message in current.items()
            if message["info"]["language"] == self._get_language()
        }
        arrived = selected - self._selected_languages
        self._selected_languages.intersection_update(
            (incident, message["identifier"]) for incident, message in present.items()
        )
        self._selected_languages.update(selected)
        self._history.remember_fallbacks(
            self._get_language(), self._fallbacks, self._selected_languages
        )
        if not self._events_initialized:
            self._events_initialized = True
            return
        reasons = {"Alert": "new", "Update": "updated", "Cancel": "canceled"}
        for incident, message in current.items():
            if incident in repeated_cancels:
                continue
            previous = previous_state.get(incident)
            if previous and (
                previous["identifier"] == message["identifier"]
                and previous["msgType"] == message["msgType"]
            ):
                if (
                    message["msgType"] != "Cancel"
                    and (incident, message["identifier"]) in arrived
                ):
                    yield message, "translated"
                continue
            yield message, reasons[message["msgType"]]

        for incident in sorted(previous_state.keys() - present.keys()):
            previous = previous_state[incident]
            if previous["msgType"] == "Cancel":
                continue
            reason = (
                "expired"
                if incident in expired_ids or expired(previous, now)
                else "missing"
            )
            yield previous, reason
