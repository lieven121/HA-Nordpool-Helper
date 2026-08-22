"""Config flow for Nordpool Helper."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AREA,
    CONF_EXTRA_COST_ENTITY,
    CONF_FIXED_COST_PER_KWH,
    CONF_FIXED_COST_PER_KWH_INJECTION,
    CONF_MULTIPLIER,
    CONF_MULTIPLIER_INJECTION,
    CONF_NORDPOOL_ENTRY_ID,
    CONF_RESOLUTION,
    CONF_VAT_PERCENTAGE,
    DOMAIN,
    NORDPOOL_DOMAIN,
    NORDPOOL_SERVICE_GET_PRICE_INDICES,
    RESOLUTION_15,
    RESOLUTION_60,
)

_RESOLUTION_OPTIONS = [
    {"value": str(RESOLUTION_15), "label": "15 minutes"},
    {"value": str(RESOLUTION_60), "label": "60 minutes"},
]


def _nordpool_options(hass: HomeAssistant) -> list[dict]:
    """Return a list of {value, label} dicts for every nordpool config entry."""
    return [
        {"value": entry.entry_id, "label": entry.title}
        for entry in hass.config_entries.async_entries(NORDPOOL_DOMAIN)
    ]


async def _probe_areas(hass: HomeAssistant, nordpool_entry_id: str) -> list[str]:
    """Call the Nordpool service and return available area keys, or [] on failure."""
    try:
        response = await hass.services.async_call(
            NORDPOOL_DOMAIN,
            NORDPOOL_SERVICE_GET_PRICE_INDICES,
            {
                "config_entry": nordpool_entry_id,
                "date": dt_util.now().date().isoformat(),
            },
            blocking=True,
            return_response=True,
        )
        if response:
            return sorted(k for k, v in response.items() if isinstance(v, list))
    except Exception:  # noqa: BLE001
        pass
    return []


def _area_schema(areas: list[str], default: str = "") -> vol.Schema:
    """Build the area dropdown (when areas are known) or free-text schema."""
    key = vol.Required(CONF_AREA, default=default) if default else vol.Required(CONF_AREA)
    if areas:
        field = selector.SelectSelector(
            {"options": [{"value": a, "label": a} for a in areas], "mode": "list"}
        )
    else:
        field = selector.TextSelector({"type": "text"})
    return vol.Schema({key: field})


def _settings_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Schema for the settings step / options flow."""
    return vol.Schema(
        {
            
            vol.Required(
                CONF_VAT_PERCENTAGE,
                default=float(defaults.get(CONF_VAT_PERCENTAGE, 6.0)),
            ): selector.NumberSelector(
                {"mode": "box", "min": 0, "max": 100, "step": 0.1}
            ),
            vol.Required(
                CONF_MULTIPLIER,
                default=float(defaults.get(CONF_MULTIPLIER, 1.02)),
            ): selector.NumberSelector(
                {"mode": "box", "min": 0, "max": 100, "step": 0.001}
            ),
            vol.Required(
                CONF_FIXED_COST_PER_KWH,
                default=float(defaults.get(CONF_FIXED_COST_PER_KWH, 0.004)),
            ): selector.NumberSelector(
                {"mode": "box", "min": -100, "max": 100, "step": 0.001}
            ),
            vol.Required(
                CONF_MULTIPLIER_INJECTION,
                default=float(defaults.get(CONF_MULTIPLIER_INJECTION, 0.98)),
            ): selector.NumberSelector(
                {"mode": "box", "min": 0, "max": 100, "step": 0.001}
            ),
            vol.Required(
                CONF_FIXED_COST_PER_KWH_INJECTION,
                default=float(defaults.get(CONF_FIXED_COST_PER_KWH_INJECTION, -0.015)),
            ): selector.NumberSelector(
                {"mode": "box", "min": -100, "max": 100, "step": 0.001}
            ),
            vol.Required(
                CONF_RESOLUTION,
                default=str(defaults.get(CONF_RESOLUTION, RESOLUTION_15)),
            ): selector.SelectSelector(
                {"options": _RESOLUTION_OPTIONS, "mode": "list"}
            ),
            (
                vol.Optional(CONF_EXTRA_COST_ENTITY, default=_ec)
                if (_ec := defaults.get(CONF_EXTRA_COST_ENTITY))
                else vol.Optional(CONF_EXTRA_COST_ENTITY)
            ): selector.EntitySelector(
                {"domain": "sensor", "multiple": False}
            ),
        }
    )


class NordpoolHelperConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow for setting up a Nordpool Helper entry."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise flow state."""
        self._data: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Initial setup – step 1: pick integration + name
    # ------------------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Step 1: pick the Nordpool integration instance and give a name."""
        if user_input is not None:
            self._data[CONF_NORDPOOL_ENTRY_ID] = user_input[CONF_NORDPOOL_ENTRY_ID]
            self._data["name"] = user_input["name"]
            return await self.async_step_area()

        options = _nordpool_options(self.hass)
        if not options:
            return self.async_abort(reason="no_nordpool_entries")

        return self.async_show_form(
            step_id="user",
            description_placeholders={},
            data_schema=vol.Schema(
                {
                    vol.Required("name", default="Nordpool Helper"): selector.TextSelector(
                        {"type": "text"}
                    ),
                    vol.Required(CONF_NORDPOOL_ENTRY_ID): selector.SelectSelector(
                        {"options": options, "mode": "list"}
                    ),
                }
            ),
        )

    # ------------------------------------------------------------------
    # Initial setup – step 2: pick area
    # ------------------------------------------------------------------

    async def async_step_area(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Step 2: choose the price area (probed from the selected Nordpool entry)."""
        if user_input is not None:
            self._data[CONF_AREA] = user_input[CONF_AREA]
            return await self.async_step_settings()

        areas = await _probe_areas(self.hass, self._data[CONF_NORDPOOL_ENTRY_ID])
        return self.async_show_form(
            step_id="area",
            description_placeholders={},
            data_schema=_area_schema(areas),
        )

    # ------------------------------------------------------------------
    # Initial setup – step 3: price settings
    # ------------------------------------------------------------------

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Step 3: VAT, multipliers, fixed costs and resolution."""
        if user_input is not None:
            user_input[CONF_RESOLUTION] = int(user_input[CONF_RESOLUTION])
            self._data.update(user_input)
            title = self._data.pop("name")
            return self.async_create_entry(title=title, data=self._data)

        return self.async_show_form(
            step_id="settings",
            description_placeholders={},
            data_schema=_settings_schema({}),
        )

    # ------------------------------------------------------------------
    # Options flow
    # ------------------------------------------------------------------

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return NordpoolHelperOptionsFlow(config_entry)

    # ------------------------------------------------------------------
    # Reconfigure – edit an existing entry in-place (3 steps)
    # ------------------------------------------------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Reconfigure step 1: change the Nordpool integration instance."""
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            self._data[CONF_NORDPOOL_ENTRY_ID] = user_input[CONF_NORDPOOL_ENTRY_ID]
            return await self.async_step_reconfigure_area()

        options = _nordpool_options(self.hass)
        if not options:
            return self.async_abort(reason="no_nordpool_entries")

        return self.async_show_form(
            step_id="reconfigure",
            description_placeholders={},
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_NORDPOOL_ENTRY_ID,
                        default=entry.data.get(CONF_NORDPOOL_ENTRY_ID),
                    ): selector.SelectSelector({"options": options, "mode": "list"}),
                }
            ),
        )

    async def async_step_reconfigure_area(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Reconfigure step 2: change the price area."""
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            self._data[CONF_AREA] = user_input[CONF_AREA]
            return await self.async_step_reconfigure_settings()

        areas = await _probe_areas(self.hass, self._data[CONF_NORDPOOL_ENTRY_ID])
        return self.async_show_form(
            step_id="reconfigure_area",
            description_placeholders={},
            data_schema=_area_schema(areas, default=entry.data.get(CONF_AREA, "")),
        )

    async def async_step_reconfigure_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Reconfigure step 3: update price settings."""
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            user_input[CONF_RESOLUTION] = int(user_input[CONF_RESOLUTION])
            return self.async_update_reload_and_abort(
                entry,
                data={**entry.data, **self._data, **user_input},
                reason="reconfigure_successful",
            )

        return self.async_show_form(
            step_id="reconfigure_settings",
            description_placeholders={},
            data_schema=_settings_schema(dict(entry.data)),
        )


class NordpoolHelperOptionsFlow(OptionsFlow):
    """Options flow — change settings after initial setup."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Store the existing config entry."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> dict:
        """Show current settings and allow changes."""
        if user_input is not None:
            user_input[CONF_RESOLUTION] = int(user_input[CONF_RESOLUTION])
            self.hass.config_entries.async_update_entry(
                self._config_entry,
                data={**self._config_entry.data, **user_input},
            )
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="init",
            description_placeholders={},
            data_schema=_settings_schema(dict(self._config_entry.data)),
        )
