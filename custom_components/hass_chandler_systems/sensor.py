"""Sensor platform for the Chandler Systems integration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .const import CONNECTION_STATUSES
from .coordinator import ChandlerSystemsConfigEntry, ChandlerSystemsCoordinator
from .device_info import excluded_keys_for_valve_type
from .entity import ChandlerSystemsEntity
from .sensor_descriptions import SENSOR_DESCRIPTIONS, VALUE_TRANSFORMS

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChandlerSystemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Chandler Systems sensors from a config entry."""
    coordinator = entry.runtime_data
    excluded = excluded_keys_for_valve_type(coordinator.valve_type)
    async_add_entities(
        ChandlerSystemsSensor(coordinator, description)
        for description in SENSOR_DESCRIPTIONS
        if description.key not in excluded
    )
    async_add_entities(
        [
            ChandlerSystemsConnectionStatusSensor(coordinator),
            ChandlerSystemsLastDataSensor(coordinator),
        ]
    )


class ChandlerSystemsSensor(ChandlerSystemsEntity, SensorEntity):
    """Sensor entity for a Chandler Systems device."""

    def __init__(
        self,
        coordinator: ChandlerSystemsCoordinator,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.address}-{description.key}"
        self._previous_value: StateType = None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self.entity_description.state_class == SensorStateClass.TOTAL:
            current_value = self.native_value
            if current_value is not None:
                if current_value == 0 and self._previous_value != 0:
                    self._attr_last_reset = dt_util.utcnow()
                self._previous_value = current_value
        super()._handle_coordinator_update()

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return device info for the sensor."""
        return self.coordinator.device_info

    @property
    def native_value(self) -> StateType:
        """Return the sensor value."""
        if not self.coordinator.data:
            return None
        raw = self.coordinator.data.get(self.entity_description.key)
        if raw is None:
            return None
        transform = VALUE_TRANSFORMS.get(self.entity_description.key)
        if transform:
            return transform(raw)
        return raw


class ChandlerSystemsHealthSensor(ChandlerSystemsEntity, SensorEntity):
    """Base for connection-health sensors.

    These stay available when the device stops answering or advertising:
    reporting that state is their whole purpose.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ChandlerSystemsCoordinator, key: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}-{key}"

    @property
    def available(self) -> bool:
        """Always available."""
        return True

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return device info for the sensor."""
        return self.coordinator.device_info


class ChandlerSystemsConnectionStatusSensor(ChandlerSystemsHealthSensor):
    """State of HA's BLE link to the device."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = CONNECTION_STATUSES

    def __init__(self, coordinator: ChandlerSystemsCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "connection_status")

    @property
    def native_value(self) -> str:
        """Return the connection status."""
        return self.coordinator.connection_status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return failure details."""
        coordinator = self.coordinator
        return {
            "consecutive_failures": coordinator.consecutive_failures,
            "last_error": coordinator.last_error,
            "last_attempt": _iso(coordinator.last_attempt),
            "last_success": _iso(coordinator.last_success),
            "advertising": coordinator.available,
        }


class ChandlerSystemsLastDataSensor(ChandlerSystemsHealthSensor, RestoreSensor):
    """When the device last pushed data; restored across restarts."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: ChandlerSystemsCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "last_data_received")
        self._restored: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the last value so a device hung since before a restart still shows its age."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) is not None and isinstance(
            last.native_value, datetime
        ):
            self._restored = last.native_value
            if self.coordinator.last_data_received is None:
                self.coordinator.last_data_received = last.native_value

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the last push."""
        return self.coordinator.last_data_received or self._restored


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
