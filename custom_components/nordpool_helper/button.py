"""Button entity for Nordpool Helper — manual price refresh."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    """Set up the Nordpool Helper refresh button."""
    coordinator: NordpoolHelperCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NordpoolRefreshButton(coordinator, entry)])


class NordpoolRefreshButton(
    CoordinatorEntity[NordpoolHelperCoordinator], ButtonEntity
):
    """Button that triggers an immediate price refresh."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh_prices"
    _attr_icon = "mdi:refresh"

    def __init__(
        self,
        coordinator: NordpoolHelperCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise the button."""
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_refresh_prices"

    @property
    def device_info(self) -> DeviceInfo:
        """Group the button under the same device as the sensors."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title,
            manufacturer="Nordpool Helper",
        )

    @property
    def available(self) -> bool:
        """The button is always available — it is used to trigger a refresh."""
        return True

    async def async_press(self) -> None:
        """Fetch the latest prices immediately when the button is pressed."""
        await self.coordinator.async_refresh()
