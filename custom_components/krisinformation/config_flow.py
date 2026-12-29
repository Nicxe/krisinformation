"""Config flow for the Krisinformation integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    API_ENV_PRODUCTION,
    API_ENV_TEST,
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
    DOMAIN,
    INCLUDE_NATIONAL_DEFAULT,
    INCLUDE_NEWS_DEFAULT,
    INCLUDE_NOTICES_DEFAULT,
    INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
    INCLUDE_UNLOCATED_DEFAULT,
    INCLUDE_UPDATE_CANCEL_DEFAULT,
    LANGUAGE_DEFAULT,
    MAX_ITEMS_DEFAULT,
    MUNICIPALITY_DEFAULT,
    MUNICIPALITY_OPTIONS,
    NEWS_DEFAULT_DAYS,
    SEVERITY_MIN_DEFAULT,
    SEVERITY_ORDER,
)

# Translated selector keys are lowercase. Keep the original API values in entries.
_LANGUAGES = {"sv-se": "sv-SE", "en-us": "en-US"}
_SEVERITIES = {level.lower(): level for level in SEVERITY_ORDER}

_OPTION_DEFAULTS: dict[str, Any] = {
    CONF_LANGUAGE: LANGUAGE_DEFAULT,
    CONF_INCLUDE_UPDATE_CANCEL: INCLUDE_UPDATE_CANCEL_DEFAULT,
    CONF_SEVERITY_MIN: SEVERITY_MIN_DEFAULT,
    CONF_API_ENV: API_ENV_PRODUCTION,
    CONF_INCLUDE_NEWS: INCLUDE_NEWS_DEFAULT,
    CONF_INCLUDE_NOTICES: INCLUDE_NOTICES_DEFAULT,
    CONF_INCLUDE_SMHI_WEATHER_WARNINGS: INCLUDE_SMHI_WEATHER_WARNINGS_DEFAULT,
    CONF_NEWS_DAYS: NEWS_DEFAULT_DAYS,
    CONF_MAX_ITEMS: MAX_ITEMS_DEFAULT,
    CONF_INCLUDE_NATIONAL: INCLUDE_NATIONAL_DEFAULT,
    CONF_INCLUDE_UNLOCATED: INCLUDE_UNLOCATED_DEFAULT,
}


def _option_value(entry: ConfigEntry, key: str) -> Any:
    """Read options while supporting values stored by older releases."""
    if key in entry.options:
        return entry.options[key]
    return entry.data.get(key, _OPTION_DEFAULTS[key])


def _dropdown(key: str, values: list[str]) -> vol.All:
    """Offer translated choices and accept the original mixed-case values."""
    return vol.All(
        vol.Lower,
        selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=values,
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key=key,
            )
        ),
    )


def _number_box(maximum: int) -> selector.NumberSelector:
    """Keep the current value visible even when the field is not focused."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=1, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX
        )
    )


def _options_schema(defaults: dict[str, Any]) -> dict[vol.Marker, Any]:
    """Return the shared source and filter options schema."""
    return {
        vol.Optional(CONF_LANGUAGE, default=defaults[CONF_LANGUAGE].lower()): _dropdown(
            CONF_LANGUAGE, list(_LANGUAGES)
        ),
        vol.Optional(
            CONF_INCLUDE_UPDATE_CANCEL,
            default=defaults[CONF_INCLUDE_UPDATE_CANCEL],
        ): bool,
        vol.Optional(
            CONF_SEVERITY_MIN, default=defaults[CONF_SEVERITY_MIN].lower()
        ): _dropdown(CONF_SEVERITY_MIN, list(_SEVERITIES)),
        vol.Optional(CONF_API_ENV, default=defaults[CONF_API_ENV]): _dropdown(
            CONF_API_ENV, [API_ENV_PRODUCTION, API_ENV_TEST]
        ),
        vol.Optional(CONF_INCLUDE_NEWS, default=defaults[CONF_INCLUDE_NEWS]): bool,
        vol.Optional(
            CONF_INCLUDE_NOTICES, default=defaults[CONF_INCLUDE_NOTICES]
        ): bool,
        vol.Optional(
            CONF_INCLUDE_SMHI_WEATHER_WARNINGS,
            default=defaults[CONF_INCLUDE_SMHI_WEATHER_WARNINGS],
        ): bool,
        vol.Optional(CONF_NEWS_DAYS, default=defaults[CONF_NEWS_DAYS]): _number_box(30),
        vol.Optional(CONF_MAX_ITEMS, default=defaults[CONF_MAX_ITEMS]): _number_box(50),
        vol.Optional(
            CONF_INCLUDE_NATIONAL, default=defaults[CONF_INCLUDE_NATIONAL]
        ): bool,
        vol.Optional(
            CONF_INCLUDE_UNLOCATED, default=defaults[CONF_INCLUDE_UNLOCATED]
        ): bool,
    }


DATA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME, default="Krisinformation"): str,
        vol.Required(CONF_MUNICIPALITY, default=MUNICIPALITY_DEFAULT): vol.In(
            MUNICIPALITY_OPTIONS
        ),
        **_options_schema(_OPTION_DEFAULTS),
    }
)


def _entry_data(user_input: dict[str, Any]) -> dict[str, str]:
    """Keep the entry identity separate from its optional settings."""
    return {
        CONF_NAME: user_input.get(CONF_NAME, "Krisinformation"),
        CONF_MUNICIPALITY: user_input[CONF_MUNICIPALITY],
    }


def _parse_options(
    user_input: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate the submitted limits and restore the stored types and spelling."""
    if user_input is None:
        return {}, {}

    # Number selectors return floats even with a step of one.
    errors = {
        key: "whole_number"
        for key in (CONF_NEWS_DAYS, CONF_MAX_ITEMS)
        if not user_input[key].is_integer()
    }
    if errors:
        return {}, errors

    options = {key: user_input[key] for key in _OPTION_DEFAULTS}
    options[CONF_LANGUAGE] = _LANGUAGES[user_input[CONF_LANGUAGE]]
    options[CONF_SEVERITY_MIN] = _SEVERITIES[user_input[CONF_SEVERITY_MIN]]
    options[CONF_NEWS_DAYS] = int(user_input[CONF_NEWS_DAYS])
    options[CONF_MAX_ITEMS] = int(user_input[CONF_MAX_ITEMS])
    return options, {}


def _title(data: dict[str, Any]) -> str:
    """Match only titles generated from the saved name and location."""
    return f"{data.get(CONF_NAME, 'Krisinformation')} ({data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT)})"


def _merged_options(entry: ConfigEntry, options: dict[str, Any]) -> dict[str, Any]:
    """Preserve old optional keys and skip writes for implicit defaults."""
    return {
        **entry.options,
        **{
            key: value
            for key, value in options.items()
            if value != _option_value(entry, key)
        },
    }


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle source and filter options."""

    async def async_step_init(self, user_input=None):
        options, errors = _parse_options(user_input)
        if user_input is not None and not errors:
            entry = self.config_entry
            merged = _merged_options(entry, options)
            if entry.state is ConfigEntryState.SETUP_RETRY and merged != entry.options:
                # The setup listener is absent until the first successful load.
                self.hass.config_entries.async_update_entry(entry, options=merged)
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_create_entry(title="", data=merged)

        defaults = {
            key: _option_value(self.config_entry, key) for key in _OPTION_DEFAULTS
        }
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(_options_schema(defaults)),
            errors=errors,
        )


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure Krisinformation."""

    VERSION = 5
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._pending_entry_title: str | None = None
        self._pending_entry_data: dict[str, Any] | None = None
        self._pending_entry_options: dict[str, Any] | None = None

    def _show_reload_notice_step(
        self, *, title: str, data: dict[str, Any], options: dict[str, Any]
    ):
        """Store entry payload and show final reload notice step."""
        self._pending_entry_title = title
        self._pending_entry_data = data
        self._pending_entry_options = options
        return self.async_show_form(step_id="reload_notice", data_schema=vol.Schema({}))

    async def async_step_reload_notice(self, user_input=None):
        """Show the final confirmation step before creating an entry."""
        if user_input is None:
            return self.async_show_form(
                step_id="reload_notice", data_schema=vol.Schema({})
            )

        if (
            self._pending_entry_title is None
            or self._pending_entry_data is None
            or self._pending_entry_options is None
        ):
            return self.async_abort(reason="reconfigure_entry_missing")

        title = self._pending_entry_title
        data = self._pending_entry_data
        options = self._pending_entry_options
        self._pending_entry_title = None
        self._pending_entry_data = None
        self._pending_entry_options = None
        return self.async_create_entry(title=title, data=data, options=options)

    async def async_step_user(self, user_input=None):
        options, errors = _parse_options(user_input)
        if user_input is not None and not errors:
            data = _entry_data(user_input)
            title = _title(data)
            return self._show_reload_notice_step(
                title=title, data=data, options=options
            )

        return self.async_show_form(
            step_id="user", data_schema=DATA_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(self, user_input=None):
        entry = getattr(self, "reconfigure_entry", None)
        if entry is None:
            entry_id = self.context.get("entry_id")
            if entry_id:
                entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return self.async_abort(reason="reconfigure_entry_missing")

        defaults = {key: _option_value(entry, key) for key in _OPTION_DEFAULTS}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=entry.data.get(CONF_NAME, "Krisinformation")
                ): str,
                vol.Required(
                    CONF_MUNICIPALITY,
                    default=entry.data.get(CONF_MUNICIPALITY, MUNICIPALITY_DEFAULT),
                ): vol.In(MUNICIPALITY_OPTIONS),
                **_options_schema(defaults),
            }
        )

        new_options, errors = _parse_options(user_input)
        if user_input is not None and not errors:
            data = {**entry.data, **_entry_data(user_input)}
            options = _merged_options(entry, new_options)
            if data == entry.data and options == entry.options:
                return self.async_abort(reason="unchanged")
            title = _title(data) if entry.title == _title(entry.data) else entry.title
            result = self.async_update_and_abort(
                entry,
                title=title,
                data=data,
                options=options,
                reason="reconfigured",
            )
            if entry.state is ConfigEntryState.SETUP_RETRY:
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return result

        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowHandler:
        """Get the options flow for this handler."""
        return OptionsFlowHandler()
