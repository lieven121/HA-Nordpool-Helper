"""Event entities for Nordpool Helper."""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_TOMORROW_PRICES_AVAILABLE
from .coordinator import NordpoolHelperCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nordpool Helper event entities."""
    coordinator: NordpoolHelperCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TomorrowPricesAvailableEvent(coordinator, entry)])


class TomorrowPricesAvailableEvent(EventEntity):
    """Event entity that fires when tomorrow's prices become available."""

    _attr_has_entity_name = True
    _attr_translation_key = "tomorrow_prices_available"
    _attr_event_types = ["tomorrow_prices_available"]

    def __init__(
        self,
        coordinator: NordpoolHelperCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise the event entity."""
        self._coordinator = coordinator
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_tomorrow_prices_available"

    @property
    def device_info(self) -> DeviceInfo:
        """Group under the same device as all other entities."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title,
            manufacturer="Nordpool Helper",
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to the bus event when the entity is added."""
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_TOMORROW_PRICES_AVAILABLE,
                self._handle_bus_event,
            )
        )

    @callback
    def _handle_bus_event(self, event: Event) -> None:
        """Receive the bus event and update entity state."""
        # Ignore events from other helper instances.
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        self._trigger_event(
            "tomorrow_prices_available",
            {
                "area": event.data.get("area"),
                "date": event.data.get("date"),
                "slot_count": event.data.get("slot_count"),
            },
        )
        self.async_write_ha_state()
