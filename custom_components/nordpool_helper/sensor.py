"""Sensor entities for Nordpool Helper."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NordpoolHelperCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nordpool Helper sensor entities."""
    coordinator: NordpoolHelperCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            # Current-slot price sensors
            NordpoolScalarSensor(coordinator, entry, "current_price",              "current_price",              "current_price",           "EUR/kWh", 1,   "mdi:transmission-tower-export"),
            NordpoolScalarSensor(coordinator, entry, "current_price_ct",           "current_price_ct",           "current_price_ct",           "ct/kWh",  1, "mdi:transmission-tower-export"),
            NordpoolScalarSensor(coordinator, entry, "current_price_injection",    "current_price_injection",    "current_price_injection",  "EUR/kWh", 1,   "mdi:transmission-tower-import"),
            NordpoolScalarSensor(coordinator, entry, "current_price_injection_ct", "current_price_injection_ct", "current_price_injection_ct",  "ct/kWh",  1, "mdi:transmission-tower-import"),
            # # Today average sensors
            # NordpoolAverageSensor(coordinator, entry, "today_average",              "today_average",              "today",            "EUR/kWh", 1.0,   "mdi:calendar-today"),
            # NordpoolAverageSensor(coordinator, entry, "today_average_ct",           "today_average_ct",           "today",            "ct/kWh",  100.0, "mdi:calendar-today"),
            # NordpoolAverageSensor(coordinator, entry, "today_average_injection",    "today_average_injection",    "today_injection",  "EUR/kWh", 1.0,   "mdi:calendar-today"),
            # NordpoolAverageSensor(coordinator, entry, "today_average_injection_ct", "today_average_injection_ct", "today_injection",  "ct/kWh",  100.0, "mdi:calendar-today"),
            # # Tomorrow average sensors
            # NordpoolAverageSensor(coordinator, entry, "tomorrow_average",              "tomorrow_average",              "tomorrow",            "EUR/kWh", 1.0,   "mdi:calendar-arrow-right"),
            # NordpoolAverageSensor(coordinator, entry, "tomorrow_average_ct",           "tomorrow_average_ct",           "tomorrow",            "ct/kWh",  100.0, "mdi:calendar-arrow-right"),
            # NordpoolAverageSensor(coordinator, entry, "tomorrow_average_injection",    "tomorrow_average_injection",    "tomorrow_injection",  "EUR/kWh", 1.0,   "mdi:calendar-arrow-right"),
            # NordpoolAverageSensor(coordinator, entry, "tomorrow_average_injection_ct", "tomorrow_average_injection_ct", "tomorrow_injection",  "ct/kWh",  100.0, "mdi:calendar-arrow-right"),
        ]
    )


class NordpoolHelperBaseSensor(
    CoordinatorEntity[NordpoolHelperCoordinator], SensorEntity
):
    """Base class shared by all Nordpool Helper sensors."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: NordpoolHelperCoordinator,
        entry: ConfigEntry,
        unique_suffix: str,
        translation_key: str,
        unit: str,
        icon: str,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{unique_suffix}"
        self._attr_translation_key = translation_key
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon

    @property
    def available(self) -> bool:
        """Available whenever we hold prices.

        Deliberately not the inherited `coordinator.last_update_success`: a
        failed poll — most commonly tomorrow's prices simply not being
        published yet — must not take today's perfectly good prices offline.
        Only a complete absence of price data counts as unavailable.
        """
        data = self.coordinator.data
        return bool(data) and bool(data.get("slots"))

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info so all entities group under one device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title,
            manufacturer="Nordpool Helper",
        )


class NordpoolScalarSensor(NordpoolHelperBaseSensor):
    """Reports a single (optionally scaled) current-slot price value."""

    def __init__(
        self,
        coordinator: NordpoolHelperCoordinator,
        entry: ConfigEntry,
        unique_suffix: str,
        translation_key: str,
        data_key: str,
        unit: str,
        scale: float,
        icon: str,
    ) -> None:
        super().__init__(coordinator, entry, unique_suffix, translation_key, unit, icon)
        self._data_key = data_key
        self._scale = scale

    @property
    def native_value(self) -> float | None:
        """Return the scaled value for the current slot."""
        if not self.coordinator.data:
            return None
        val = self.coordinator.data.get(self._data_key)
        if val is None:
            return None
        return round(val * self._scale, 6)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        if self._data_key == "current_price":
            return {
                "data": data.get("slots", []),
                "tomorrow_available": data.get("tomorrow_available", False),
                "last_updated": data.get("last_updated"),
            }
        if self._data_key == "current_price_ct":
            return {
                "data": data.get("slots_ct", []),
                "tomorrow_available": data.get("tomorrow_available", False),
                "last_updated": data.get("last_updated"),
            }
        return {}


class NordpoolAverageSensor(NordpoolHelperBaseSensor):
    """Reports the (optionally scaled) average of an hourly price list."""

    def __init__(
        self,
        coordinator: NordpoolHelperCoordinator,
        entry: ConfigEntry,
        unique_suffix: str,
        translation_key: str,
        prices_key: str,
        unit: str,
        scale: float,
        icon: str,
    ) -> None:
        super().__init__(coordinator, entry, unique_suffix, translation_key, unit, icon)
        self._prices_key = prices_key
        self._scale = scale

    @property
    def native_value(self) -> float | None:
        """Return the average price (scaled for ct sensors)."""
        if not self.coordinator.data:
            return None
        valid = [
            p
            for p in self.coordinator.data.get(self._prices_key, [])
            if p is not None
        ]
        if not valid:
            return None
        return round(sum(valid) / len(valid) * self._scale, 6)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose hourly prices and min/max on base (scale=1) sensors only."""
        if not self.coordinator.data or self._scale != 1.0:
            return {}
        prices = self.coordinator.data.get(self._prices_key, [])
        valid = [p for p in prices if p is not None]
        attrs: dict[str, Any] = {
            "hourly_prices": prices,
            "min": min(valid) if valid else None,
            "max": max(valid) if valid else None,
        }
        if "tomorrow" in self._prices_key:
            attrs["available"] = self.coordinator.data.get("tomorrow_available", False)
        return attrs
