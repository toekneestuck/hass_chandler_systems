"""Diagnostics for the Chandler Systems integration.

Settings → Devices & services → Chandler Systems → ⋮ → Download diagnostics.
The file holds the connection history (see session_log.py) and the current
connection state. The API key, Bluetooth address and serial numbers are
redacted, and no device readings are included.
"""

from __future__ import annotations

from typing import Any

from habluetooth import get_manager

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import (
    CONF_AUTH_KEY,
    IDLE_DISCONNECT_TIMEOUT,
    KEY_SERIAL_A,
    KEY_SERIAL_B,
    MAX_CONNECTION_TIMEOUT,
    MIN_CONNECT_RSSI,
    MIN_POLL_DURATION,
)
from .coordinator import ChandlerSystemsConfigEntry

TO_REDACT = {CONF_AUTH_KEY, CONF_ADDRESS, KEY_SERIAL_A, KEY_SERIAL_B}


def _isoformat(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ChandlerSystemsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    address = entry.data[CONF_ADDRESS]

    paths = [
        {
            "scanner": dev.scanner.name,
            "rssi": dev.advertisement.rssi,
            "connectable": dev.scanner.connectable,
        }
        for dev in bluetooth.async_scanner_devices_by_address(
            hass, address, connectable=False
        )
    ]
    allocations = []
    manager = get_manager()
    for dev in bluetooth.async_scanner_devices_by_address(
        hass, address, connectable=True
    ):
        for slot in manager.async_current_allocations(dev.scanner.source) or []:
            allocations.append(
                {
                    "scanner": dev.scanner.name,
                    "slots": slot.slots,
                    "free": slot.free,
                    "allocated_to_this_device": address in slot.allocated,
                    "allocated_total": len(slot.allocated),
                }
            )

    return {
        "entry": async_redact_data(
            {"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT
        ),
        "settings": {
            "idle_disconnect_timeout_s": IDLE_DISCONNECT_TIMEOUT,
            "max_connection_s": MAX_CONNECTION_TIMEOUT,
            "min_poll_interval_s": MIN_POLL_DURATION,
            "min_connect_rssi": MIN_CONNECT_RSSI,
        },
        "state": {
            "connection_status": coordinator.connection_status,
            "polling_enabled": coordinator.polling_enabled,
            "session_active": coordinator.session_active,
            "responding": coordinator.responding,
            "auth_failed": coordinator.auth_failed,
            "consecutive_failures": coordinator.consecutive_failures,
            "last_error": coordinator.last_error,
            "last_attempt": _isoformat(coordinator.last_attempt),
            "last_success": _isoformat(coordinator.last_success),
            "last_contact": _isoformat(coordinator.last_contact),
            "last_data_received": _isoformat(coordinator.last_data_received),
        },
        "bluetooth": {"heard_by": paths, "connection_slots": allocations},
        "sessions": coordinator.session_log,
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ChandlerSystemsConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for the device (same content as the entry)."""
    return await async_get_config_entry_diagnostics(hass, entry)
