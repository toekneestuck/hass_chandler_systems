"""Coordinator for the Chandler Systems integration."""

from __future__ import annotations

import asyncio
from collections import deque
import contextlib
from datetime import datetime
import logging
from typing import Any

from bleak import BleakError
from bleak.backends.device import BLEDevice

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.components.bluetooth.active_update_coordinator import (
    ActiveBluetoothDataUpdateCoordinator,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
    async_delete_issue,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ChandlerSystemsAPI,
    ChandlerSystemsAuthenticationError,
    ChandlerSystemsConnectionError,
)
from .const import (
    CONNECTION_STATUS_AUTH_FAILED,
    CONNECTION_STATUS_CONNECTED,
    CONNECTION_STATUS_CONNECTING,
    CONNECTION_STATUS_DISABLED,
    CONNECTION_STATUS_FAILED,
    CONNECTION_STATUS_IDLE,
    CONNECTION_STATUS_NOT_SEEN,
    DEVICE_DATA_KEYS,
    DEVICE_STARTUP_TIMEOUT,
    DOMAIN,
    IDLE_DISCONNECT_TIMEOUT,
    KEY_VALVE_TYPE,
    MAX_CONNECTION_TIMEOUT,
    MIN_POLL_DURATION,
    OPT_DEVICE_DATA,
    RESPONDING_TIMEOUT,
    OPT_POLLING_ENABLED,
)
from .device_info import format_device_info
from .session_log import (
    END_AUTH_REJECTED,
    END_DROPPED,
    END_ERROR,
    END_MAX_TIME,
    END_SHUTDOWN,
    END_SILENT,
    END_SWITCH_OFF,
    SessionTrace,
)

# Connection attempts kept for the diagnostics download. At one attempt
# every minute or two this covers an hour or more before a hang; with
# hour-long sessions it covers days.
SESSION_LOG_SIZE = 100
SESSION_STORE_VERSION = 1

_LOGGER = logging.getLogger(__name__)

type ChandlerSystemsConfigEntry = ConfigEntry[ChandlerSystemsCoordinator]


class ChandlerSystemsCoordinator(ActiveBluetoothDataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for Chandler Systems devices.

    Receives BLE advertisement events and establishes an authenticated GATT
    connection to receive push data from the device.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        logger: logging.Logger,
        address: str,
        auth_key: str,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass=hass,
            logger=logger,
            address=address,
            needs_poll_method=self._needs_poll,
            poll_method=self._async_update,
            mode=BluetoothScanningMode.ACTIVE,
            connectable=True,
        )
        self.auth_key = auth_key
        self.config_entry = config_entry
        self.device_info: DeviceInfo | None = None
        self.ble_device: BLEDevice | None = None
        self._api: ChandlerSystemsAPI | None = None
        self._ready_event = asyncio.Event()
        self._data_received_event = asyncio.Event()
        self.last_connection_successful = True

        # Connection health, exposed through diagnostic entities so a device
        # that stops answering (e.g. hung by a second BLE client) is visible.
        self.polling_enabled: bool = config_entry.options.get(
            OPT_POLLING_ENABLED, True
        )
        self.session_active = False
        self.last_data_received: datetime | None = None
        self.last_contact: datetime | None = None
        self.last_attempt: datetime | None = None
        self.last_success: datetime | None = None
        self.last_error: str | None = None
        self.consecutive_failures = 0
        # Set when the device rejects the API key. Polling then stays paused
        # until the key is replaced (reauth reloads the entry): every rejected
        # attempt is a connect that ends without a session, the pattern that
        # has hung this firmware.
        self.auth_failed = False

        # Recent connection attempts, saved so they survive a restart.
        self._session_log: deque[dict[str, Any]] = deque(maxlen=SESSION_LOG_SIZE)
        self._session_store: Store[dict[str, Any]] = Store(
            hass, SESSION_STORE_VERSION, f"{DOMAIN}.sessions.{config_entry.entry_id}"
        )

        # Identification cached from an earlier run: lets the entry set up with
        # the right device and sensor set while the device is not answering.
        self._cached_device_data: dict[str, Any] = dict(
            config_entry.options.get(OPT_DEVICE_DATA) or {}
        )
        if self._cached_device_data:
            self.device_info = format_device_info(self._cached_device_data)

    @callback
    def _needs_poll(
        self,
        service_info: BluetoothServiceInfoBleak,
        seconds_since_last_poll: float | None,
    ) -> bool:
        """Return True when a poll (BLE connection attempt) is needed."""
        return (
            self.hass.state is CoreState.running
            and self.polling_enabled
            and not self.auth_failed
            and self._api is None
            and (
                seconds_since_last_poll is None
                or seconds_since_last_poll >= MIN_POLL_DURATION
            )
            and bool(
                bluetooth.async_ble_device_from_address(
                    self.hass, service_info.device.address, connectable=True
                )
            )
        )

    async def _async_update(
        self, service_info: BluetoothServiceInfoBleak
    ) -> dict[str, Any]:
        """Connect, authenticate, and request initial data from the device."""
        self.ble_device = service_info.device

        # Tear down any stale connection before creating a new one
        if self._api is not None:
            old_api = self._api
            self._api = None
            await old_api.disconnect()

        api = ChandlerSystemsAPI(self.hass, self.address)
        api.register_callback(self._handle_push_data)
        api.on_activity = self._handle_activity
        self._api = api
        self.session_active = False
        self.last_attempt = dt_util.utcnow()
        self.async_update_listeners()

        try:
            await api.connect(service_info.device)
            if not await api.authenticate(self.auth_key):
                raise ChandlerSystemsConnectionError(
                    "No authentication response from the device"
                )
            self.session_active = True
            self._record_success()
            # Stay connected for the whole session, as the vendor app does:
            # the device pushes data as it changes and keeps the link alive
            # with MARCO/POLO. Reconnecting every minute instead would mean
            # ~1,400 connect/disconnect cycles a day on firmware that is known
            # to hang. The session ends after MAX_CONNECTION_TIMEOUT (a
            # periodic reconnect doubles as a health check), when the device
            # falls silent for IDLE_DISCONNECT_TIMEOUT, or at once when the
            # link drops or polling is switched off (api.disconnect_event).
            try:
                async with asyncio.timeout(MAX_CONNECTION_TIMEOUT):
                    while not api.disconnect_event.is_set():
                        api.activity_event.clear()
                        data_task = self.hass.async_create_task(
                            api.activity_event.wait(), eager_start=True
                        )
                        disconnect_task = self.hass.async_create_task(
                            api.disconnect_event.wait(), eager_start=True
                        )
                        done, pending = await asyncio.wait(
                            {data_task, disconnect_task},
                            timeout=IDLE_DISCONNECT_TIMEOUT,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in pending:
                            task.cancel()

                        if disconnect_task in done:
                            api.trace.finish(
                                END_DROPPED
                                if api.trace.link_dropped_after is not None
                                else "disconnected"
                            )
                            _LOGGER.info(
                                "BLE connection to %s ended, exiting wait loop",
                                self.address,
                            )
                            break
                        if not done:
                            # Not even a keep-alive: the device stopped
                            # responding mid-session.
                            api.trace.finish(END_SILENT)
                            self._record_failure(
                                ChandlerSystemsConnectionError(
                                    "Device went silent during the session"
                                )
                            )
                            break
                        # Activity — loop and keep waiting.
            except TimeoutError:
                api.trace.finish(END_MAX_TIME)
                _LOGGER.debug(
                    "Max connection time reached for %s, disconnecting",
                    self.address,
                )
        except (ChandlerSystemsAuthenticationError, ConfigEntryAuthFailed) as err:
            api.trace.finish(END_AUTH_REJECTED, err)
            self._record_failure(err)
            self.auth_failed = True
            _LOGGER.error(
                "Chandler Systems device %s rejected the API key; polling paused "
                "until a new key is entered",
                self.address,
            )
            self.config_entry.async_start_reauth(self.hass)
            raise UpdateFailed(f"API key rejected by {self.address}: {err}") from err
        except (ChandlerSystemsConnectionError, BleakError, TimeoutError) as err:
            api.trace.finish(
                END_DROPPED if api.trace.link_dropped_after is not None else END_ERROR,
                err,
            )
            self._record_failure(err)
            async_create_issue(
                self.hass,
                DOMAIN,
                "cannot_connect",
                is_fixable=False,
                severity=IssueSeverity.WARNING,
                translation_key="cannot_connect",
                translation_placeholders={"address": self.address},
            )
            raise UpdateFailed(f"Failed to connect to {self.address}: {err}") from err
        except Exception as err:
            api.trace.finish(END_ERROR, err)
            self._record_failure(err)
            raise
        finally:
            # Always disconnect after reading; _needs_poll will reconnect on
            # the next advertisement (rate-limited to once every 60 seconds).
            if self._api is api:
                self._api = None
            self.session_active = False
            await api.disconnect()
            self._record_session(api.trace)
            self.async_update_listeners()

        return self.data or {}

    @callback
    def _handle_activity(self) -> None:
        """Note any packet from the device, keep-alives included.

        Only within an authenticated session: a device that answers but
        rejects the key is not working for us and must not count as
        responding.
        """
        if self.session_active:
            self.last_contact = dt_util.utcnow()

    @property
    def responding(self) -> bool | None:
        """Return whether the device answered recently; None while polling is off."""
        if not self.polling_enabled:
            return None
        if self.last_contact is None:
            return False
        age = (dt_util.utcnow() - self.last_contact).total_seconds()
        return age <= RESPONDING_TIMEOUT

    @property
    def available(self) -> bool:
        """Advertising, or in a live session (it may not advertise while connected)."""
        return super().available or self.session_active

    @callback
    def _handle_push_data(self, data: dict[str, Any]) -> None:
        """Handle a push notification from the device."""
        if self.data is None:
            self.data = {}
        self.data.update(data)
        self.last_data_received = dt_util.utcnow()
        self._cache_device_data(data)
        self._ready_event.set()
        self._data_received_event.set()
        self._set_device_info(self.data)
        self._sync_time(data)
        self.async_update_listeners()

    def _set_device_info(self, data: dict[str, Any]) -> None:
        if (device_info := format_device_info(data)) is not None:
            self.device_info = device_info

    def _cache_device_data(self, data: dict[str, Any]) -> None:
        """Persist identification fields that changed, for setup while offline."""
        changed = {
            key: data[key]
            for key in DEVICE_DATA_KEYS
            if key in data and self._cached_device_data.get(key) != data[key]
        }
        if not changed:
            return
        self._cached_device_data.update(changed)
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={
                **self.config_entry.options,
                OPT_DEVICE_DATA: dict(self._cached_device_data),
            },
        )

    def _record_success(self) -> None:
        self.last_connection_successful = True
        self.last_success = dt_util.utcnow()
        self.last_contact = self.last_success
        self.last_error = None
        self.consecutive_failures = 0
        async_delete_issue(self.hass, DOMAIN, "cannot_connect")
        self.async_update_listeners()

    def _record_failure(self, err: Exception) -> None:
        self.last_connection_successful = False
        self.last_error = str(err) or type(err).__name__
        self.consecutive_failures += 1
        self.async_update_listeners()

    @property
    def valve_type(self) -> int | None:
        """Return the valve type from live data, else from the cached data."""
        if self.data and self.data.get(KEY_VALVE_TYPE) is not None:
            return self.data[KEY_VALVE_TYPE]
        return self._cached_device_data.get(KEY_VALVE_TYPE)

    @property
    def has_cached_device_data(self) -> bool:
        """Return True if identification from an earlier run is available."""
        return self.valve_type is not None and self.device_info is not None

    @property
    def connection_status(self) -> str:
        """Summarize the BLE link state for the connection status sensor."""
        if not self.polling_enabled:
            return CONNECTION_STATUS_DISABLED
        if self.auth_failed:
            return CONNECTION_STATUS_AUTH_FAILED
        if self._api is not None:
            return (
                CONNECTION_STATUS_CONNECTED
                if self.session_active
                else CONNECTION_STATUS_CONNECTING
            )
        if not self.available:
            return CONNECTION_STATUS_NOT_SEEN
        if self.consecutive_failures:
            return CONNECTION_STATUS_FAILED
        return CONNECTION_STATUS_IDLE

    async def async_set_polling_enabled(self, enabled: bool) -> None:
        """Turn HA's BLE polling on or off, persisting the choice.

        Turning it off drops any open session at once so another client
        (the mobile app) can connect without the device seeing two links.
        """
        self.polling_enabled = enabled
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={**self.config_entry.options, OPT_POLLING_ENABLED: enabled},
        )
        if not enabled:
            self._ready_event.set()  # nothing to wait for while disabled
            if self._api is not None:
                self._api.trace.finish(END_SWITCH_OFF)
                # Ends the session's wait loop; its finally block disconnects.
                self._api.disconnect_event.set()
        else:
            # A failure from before the pause says nothing about now.
            self.consecutive_failures = 0
            self.last_error = None
        self.async_update_listeners()

    async def _async_sync_time(
        self, api: ChandlerSystemsAPI, payload: dict[str, Any]
    ) -> None:
        """Send a time-sync command, ignoring connection errors."""
        try:
            await api.send_command(payload)
        except ChandlerSystemsConnectionError:
            _LOGGER.debug(
                "Time sync skipped for %s, device not connected", self.address
            )

    def _sync_time(self, data: dict[str, Any]) -> None:
        """Sync the device clock if it differs from local time."""
        if "dh" not in data or "dm" not in data:
            return

        if self._api is None:
            return

        now = dt_util.now()
        # The device only reports hours and minutes, so we consider it "in sync"
        # if the time is within one minute (plus or minus) of local time.
        if data["dh"] == now.hour and (
            data["dm"] in [now.minute, now.minute - 1, now.minute + 1]
        ):
            _LOGGER.debug("Device time is in sync; no time sync needed")
            return

        _LOGGER.info(
            "Device time %02d:%02d differs from local time %02d:%02d:%02d, syncing",
            data["dh"],
            data["dm"],
            now.hour,
            now.minute,
            now.second,
        )
        # Capture self._api now — by the time the background task runs,
        # the coordinator's finally block may have set self._api to None.
        self.hass.async_create_background_task(
            self._async_sync_time(
                self._api,
                {"dh": now.hour, "dm": now.minute, "ds": now.second},
            ),
            f"{DOMAIN}_sync_time_{self.address}",
        )

    @callback
    def _async_handle_bluetooth_event(
        self,
        service_info: BluetoothServiceInfoBleak,
        change: BluetoothChange,
    ) -> None:
        """Handle a Bluetooth advertisement event."""
        if (
            not self.ble_device
            or service_info.device.address != self.ble_device.address
        ):
            _LOGGER.info("Chandler Systems device %s discovered", self.address)

        self.ble_device = service_info.device
        super()._async_handle_bluetooth_event(service_info, change)

    @callback
    def _async_handle_unavailable(
        self, service_info: BluetoothServiceInfoBleak
    ) -> None:
        """Handle the device going unavailable."""
        super()._async_handle_unavailable(service_info)
        _LOGGER.info("Chandler Systems device %s is unavailable", self.address)
        if self.session_active:
            # Adverts may stop while we hold the connection; the session's own
            # silence timeout decides when the device is really gone.
            return
        if self._api is not None:
            # Schedule disconnect without blocking the event loop
            self.hass.async_create_background_task(
                self._api.disconnect(),
                f"{DOMAIN}_disconnect_{self.address}",
            )
            self._api = None

    async def async_wait_ready(self) -> bool:
        """Wait for the first push data to arrive after connection.

        Returns True if data was received within the startup timeout,
        False if the timeout expired.
        """
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(DEVICE_STARTUP_TIMEOUT):
                await self._ready_event.wait()
                return True
        return False

    async def async_load_session_log(self) -> None:
        """Load the connection attempts saved before the last restart."""
        if stored := await self._session_store.async_load():
            self._session_log.extend(stored.get("sessions", []))

    @callback
    def _record_session(self, trace: SessionTrace) -> None:
        """Keep a finished connection attempt for diagnostics."""
        trace.finish("ended")
        self._session_log.append(trace.as_dict())
        self._session_store.async_delay_save(
            lambda: {"sessions": list(self._session_log)}, 60
        )

    @property
    def session_log(self) -> list[dict[str, Any]]:
        """Return recent connection attempts, oldest first."""
        return list(self._session_log)

    async def async_shutdown_disconnect(self) -> None:
        """End the session cleanly when Home Assistant stops.

        Runs as a shutdown job, i.e. before EVENT_HOMEASSISTANT_STOP, while the
        Bluetooth proxies are still connected. Without it the open session is
        abandoned at shutdown and the link is cut with no "R", which left the
        device hung after a restart (2026-12-26). _needs_poll requires
        CoreState.running, so no new session starts once stopping begins.
        """
        api = self._api
        if api is None:
            return
        _LOGGER.debug("Home Assistant stopping, disconnecting %s", self.address)
        api.trace.finish(END_SHUTDOWN)
        # Ends the session's wait loop; its finally block then finds the API
        # already disconnected.
        api.disconnect_event.set()
        try:
            # The write lock may be held by an auth handshake in progress
            # (up to ~10 s of ACK/response waits); stay under the 20 s limit
            # HA gives all shutdown jobs.
            async with asyncio.timeout(15):
                await api.disconnect()
        except (TimeoutError, BleakError, ChandlerSystemsConnectionError) as err:
            _LOGGER.warning(
                "Could not disconnect %s cleanly at shutdown: %s", self.address, err
            )

    async def async_disconnect(self) -> None:
        """Disconnect from the device and clean up the API instance."""
        if self._api is not None:
            await self._api.disconnect()
            self._api = None
