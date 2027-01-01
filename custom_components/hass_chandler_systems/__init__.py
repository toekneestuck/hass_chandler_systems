"""The Chandler Systems integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HassJob, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.storage import Store

from .const import CONF_AUTH_KEY, DOMAIN
from .coordinator import (
    SESSION_STORE_VERSION,
    ChandlerSystemsConfigEntry,
    ChandlerSystemsCoordinator,
)

_LOGGER = logging.getLogger(__name__)

_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH]


async def async_setup_entry(
    hass: HomeAssistant, entry: ChandlerSystemsConfigEntry
) -> bool:
    """Set up Chandler Systems from a config entry."""
    address: str = entry.data[CONF_ADDRESS]
    auth_key: str = entry.data[CONF_AUTH_KEY]

    coordinator = ChandlerSystemsCoordinator(
        hass=hass,
        logger=_LOGGER,
        address=address,
        auth_key=auth_key,
        config_entry=entry,
    )
    entry.runtime_data = coordinator
    await coordinator.async_load_session_log()

    # Start listening for BLE advertisements; unsubscribes on entry unload
    entry.async_on_unload(coordinator.async_start())
    # Disconnect cleanly (with "R") before HA stops the Bluetooth proxies.
    entry.async_on_unload(
        hass.async_add_shutdown_job(HassJob(coordinator.async_shutdown_disconnect))
    )

    # The first setup needs live data to learn the device type. Later setups
    # can use the identification cached from that data, so the entry (and its
    # health entities) still load while polling is off or the device is hung.
    if coordinator.polling_enabled or not coordinator.has_cached_device_data:
        ready = await coordinator.async_wait_ready()
        if not ready and not coordinator.has_cached_device_data:
            raise ConfigEntryNotReady(
                f"Timed out waiting for Chandler Systems device {address} to become ready"
            )
        if not ready:
            _LOGGER.warning(
                "Chandler Systems device %s did not answer during setup; "
                "using cached device information",
                address,
            )

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    return True


async def async_remove_entry(
    hass: HomeAssistant, entry: ChandlerSystemsConfigEntry
) -> None:
    """Delete the saved connection history with the entry."""
    store: Store = Store(
        hass, SESSION_STORE_VERSION, f"{DOMAIN}.sessions.{entry.entry_id}"
    )
    await store.async_remove()


async def async_unload_entry(
    hass: HomeAssistant, entry: ChandlerSystemsConfigEntry
) -> bool:
    """Unload a config entry."""
    coordinator: ChandlerSystemsCoordinator = entry.runtime_data
    await coordinator.async_disconnect()
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)
