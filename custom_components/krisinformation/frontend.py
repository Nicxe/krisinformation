"""Install the optional Lovelace card independently of data collection."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import (
    CONF_RESOURCE_TYPE_WS,
    CONF_URL,
    LOVELACE_DATA,
)
from homeassistant.const import CONF_ID, CONF_TYPE, EVENT_COMPONENT_LOADED
from homeassistant.core import Event, HomeAssistant, callback

from .card_files import PreparedCard, prepare_card
from .const import (
    CARD_CANONICAL_BASE_URL,
    CARD_FILENAME,
    CARD_LEGACY_BASE_URL,
    FRONTEND_DATA_COMPONENT_LISTENER,
    FRONTEND_DATA_KEY,
)

_LOGGER = logging.getLogger(__name__)


def _url_base(url: str) -> str:
    """Match only the two exact local paths, even with malformed unrelated URLs."""
    return url.partition("#")[0].partition("?")[0]


def _url_with_version(url: str, base: str, cache_key: str) -> str:
    """Change only the managed path and version, retaining repeated user options."""
    split = urlsplit(url)
    query = [
        (k, v) for k, v in parse_qsl(split.query, keep_blank_values=True) if k != "v"
    ]
    query.append(("v", cache_key))
    return urlunsplit(("", "", base, urlencode(query), split.fragment))


async def _async_ensure_card_resource(
    hass: HomeAssistant, cache_key: str, base: str = CARD_LEGACY_BASE_URL
) -> bool:
    """Maintain one existing resource without deleting other dashboard entries."""
    resources = getattr(hass.data.get(LOVELACE_DATA), "resources", None)
    if resources is None:
        return False

    if not getattr(resources, "loaded", True):
        await resources.async_load()
        resources.loaded = True

    matches = [
        item
        for item in resources.async_items() or ()
        if isinstance(item, dict)
        and isinstance(item.get(CONF_URL), str)
        and _url_base(item[CONF_URL]) in (CARD_LEGACY_BASE_URL, CARD_CANONICAL_BASE_URL)
    ]
    if len(matches) > 1:
        _LOGGER.warning(
            "Multiple alert card resources found, review dashboard resources for duplicates"
        )

    if matches:
        target = next(
            (item for item in matches if _url_base(item[CONF_URL]) == base), matches[0]
        )
        if target.get(CONF_TYPE) not in ("module", "js"):
            _LOGGER.warning(
                "Existing alert card resource is not a script, check dashboard resources"
            )
            return False
        url = _url_with_version(target[CONF_URL], base, cache_key)
        if target[CONF_URL] == url and target.get(CONF_TYPE) == "module":
            return True
        if not hasattr(resources, "async_update_item") or not target.get(CONF_ID):
            # YAML belongs to the user. A manual module with its own version is valid.
            return (
                target.get(CONF_TYPE) == "module"
                and _url_base(target[CONF_URL]) == base
            )
        await resources.async_update_item(
            target[CONF_ID], {CONF_URL: url, CONF_RESOURCE_TYPE_WS: "module"}
        )
        return True

    if not hasattr(resources, "async_create_item"):
        _LOGGER.info("Add the alert card module manually to YAML dashboard resources")
        return False
    await resources.async_create_item(
        {
            CONF_URL: _url_with_version(base, base, cache_key),
            CONF_RESOURCE_TYPE_WS: "module",
        }
    )
    return True


def _async_component_loaded_listener(hass: HomeAssistant) -> Callable[[], None]:
    """Retry when optional frontend components become available."""

    @callback
    def _handle_component_loaded(event: Event) -> None:
        if event.data.get("component") in ("lovelace", "frontend", "http"):
            hass.async_create_task(async_setup_frontend(hass))

    return hass.bus.async_listen(EVENT_COMPONENT_LOADED, _handle_component_loaded)


async def async_setup_frontend(hass: HomeAssistant) -> None:
    """Serialize setup and isolate the optional UI from config entry startup."""
    state: dict[str, Any] = hass.data.setdefault(FRONTEND_DATA_KEY, {})
    async with state.setdefault("lock", asyncio.Lock()):
        if state.get("setup_done"):
            return
        if FRONTEND_DATA_COMPONENT_LISTENER not in hass.data:
            hass.data[FRONTEND_DATA_COMPONENT_LISTENER] = (
                _async_component_loaded_listener(hass)
            )
        try:
            if "card" not in state:
                target = Path(hass.config.path("www", CARD_FILENAME))
                state["card"] = await hass.async_add_executor_job(prepare_card, target)
            card: PreparedCard = state["card"]
            base = CARD_LEGACY_BASE_URL
            if card.created_www:
                # The frontend only mounts /local if www existed during its setup.
                # Expose just this file for the first boot, never the component tree.
                if not state.get("static_registered"):
                    if not getattr(hass, "http", None):
                        return
                    await hass.http.async_register_static_paths(
                        [
                            StaticPathConfig(
                                CARD_CANONICAL_BASE_URL, str(card.source), False
                            )
                        ]
                    )
                    state["static_registered"] = True
                base = CARD_CANONICAL_BASE_URL
            if not await _async_ensure_card_resource(hass, card.cache_key, base):
                return
        except Exception as err:
            # Lovelace storage and custom collections can raise implementation-specific
            # errors. Never propagate them into sensor setup or log paths and URLs.
            if not state.get("warned"):
                _LOGGER.warning(
                    "Unable to install the alert card (%s), check the bundled file, www permissions and dashboard resources",
                    type(err).__name__,
                )
                state["warned"] = True
            return
        state["setup_done"] = True
        hass.data.pop(FRONTEND_DATA_COMPONENT_LISTENER)()
