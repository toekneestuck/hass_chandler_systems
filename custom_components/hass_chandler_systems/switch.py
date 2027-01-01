"""Switch platform for the Chandler Systems integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ChandlerSystemsConfigEntry, ChandlerSystemsCoordinator
from .entity import ChandlerSystemsEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChandlerSystemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Chandler Systems switches from a config entry."""
    async_add_entities([ChandlerSystemsPollingSwitch(entry.runtime_data)])


class ChandlerSystemsPollingSwitch(ChandlerSystemsEntity, SwitchEntity):
    """Whether HA connects to the device over Bluetooth.

    The controller hangs if two BLE clients connect at once, so this is turned
    off while the mobile app is in use. Off drops HA's open session at once.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "polling"

    def __init__(self, coordinator: ChandlerSystemsCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}-polling"

    @property
    def available(self) -> bool:
        """Always available: it must work while the device is silent."""
        return True

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return device info for the switch."""
        return self.coordinator.device_info

    @property
    def is_on(self) -> bool:
        """Return True if HA polls the device."""
        return self.coordinator.polling_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume polling."""
        await self.coordinator.async_set_polling_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop polling and drop any open session."""
        await self.coordinator.async_set_polling_enabled(False)
