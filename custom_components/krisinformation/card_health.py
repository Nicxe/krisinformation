"""Expose the last successful source fetch to authorized dashboard cards."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import (
    API_ENV_PRODUCTION,
    API_ENV_TEST,
    CONF_INCLUDE_NEWS,
    CONF_INCLUDE_NOTICES,
    DOMAIN,
    INCLUDE_NEWS_DEFAULT,
    INCLUDE_NOTICES_DEFAULT,
)
from .helpers import (
    news_unique_id,
    notices_unique_id,
    vma_active_unique_id,
    vma_count_unique_id,
)
from .runtime_data import KrisinformationRuntimeData


def _source_health(
    hass: HomeAssistant, entity: er.RegistryEntry
) -> dict[str, str | None] | None:
    """Resolve a registered, enabled source without relying on its editable name."""
    if entity.platform != DOMAIN or entity.disabled or entity.config_entry_id is None:
        return None
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
        or entry.disabled_by is not None
    ):
        return None
    runtime: KrisinformationRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        return None

    identity = (entity.domain, entity.unique_id)
    environment = API_ENV_PRODUCTION
    if identity in (
        ("sensor", vma_count_unique_id(entry.entry_id)),
        ("binary_sensor", vma_active_unique_id(entry.entry_id)),
    ):
        environment = runtime.vma_coordinator.environment
        if environment not in (API_ENV_PRODUCTION, API_ENV_TEST):
            return None
        health = runtime.vma_coordinator.health
    elif identity == ("sensor", news_unique_id(entry.entry_id)) and entry.options.get(
        CONF_INCLUDE_NEWS, entry.data.get(CONF_INCLUDE_NEWS, INCLUDE_NEWS_DEFAULT)
    ):
        health = runtime.news_coordinator.health
    elif identity == (
        "sensor",
        notices_unique_id(entry.entry_id),
    ) and entry.options.get(
        CONF_INCLUDE_NOTICES,
        entry.data.get(CONF_INCLUDE_NOTICES, INCLUDE_NOTICES_DEFAULT),
    ):
        health = runtime.notices_coordinator.health
    else:
        return None
    success = health.last_success_at
    return {
        "last_success_at": success.isoformat() if success is not None else None,
        "environment": environment,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/card_health",
        vol.Required("entity_ids"): vol.All(
            list, vol.Length(min=1, max=3), [vol.All(str, cv.entity_id)]
        ),
    }
)
@callback
def async_card_health(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return only permitted source timestamps and environments, entirely from memory."""
    registry = er.async_get(hass)
    result = {}
    for entity_id in msg["entity_ids"]:
        if not connection.user.permissions.check_entity(entity_id, POLICY_READ):
            continue
        entity = registry.async_get(entity_id)
        if entity is not None and (source := _source_health(hass, entity)) is not None:
            result[entity_id] = source
    connection.send_result(msg["id"], result)
