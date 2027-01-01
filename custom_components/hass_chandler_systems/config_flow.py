"""Config flow for the Chandler Systems integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowError
from homeassistant.helpers.device_registry import DeviceInfo

from .api import ChandlerSystemsAuthenticationError
from .const import CONF_AUTH_KEY, DOMAIN, MANUFACTURER_ID, SIGNATURE_SERVICE_UUID

_LOGGER = logging.getLogger(__name__)

STEP_KEY_DATA_SCHEMA = vol.Schema({vol.Required(CONF_AUTH_KEY): str})

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ADDRESS): str,
        vol.Required(CONF_AUTH_KEY): str,
    }
)


class ChandlerSystemsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Chandler Systems."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._device_info: DeviceInfo | None = None
        self._user_input: dict[str, Any] | None = None
        super().__init__()

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle the bluetooth discovery step."""
        _LOGGER.debug("Bluetooth discovery: %s", discovery_info)

        # Check if this is a Chandler Systems device
        if (
            discovery_info.manufacturer_data.get(MANUFACTURER_ID) is not None
            or SIGNATURE_SERVICE_UUID in discovery_info.service_uuids
        ):
            await self.async_set_unique_id(discovery_info.address)
            self._abort_if_unique_id_configured()

            self._discovery_info = discovery_info
            self.context["title_placeholders"] = {
                "name": discovery_info.name or discovery_info.address,
                "address": discovery_info.address,
            }

            # Do not connect here. Discovery runs unattended (on every HA
            # start and whenever the device is seen), and an unattended
            # connect — identify, then drop the link — has left the controller
            # hung until it was power cycled. The first connection is the
            # coordinator's authenticated session, after the user submits.
            return await self.async_step_bluetooth_confirm()

        return self.async_abort(reason="not_supported")

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm discovery."""
        assert self._discovery_info is not None

        if self._device_info is not None:
            name = self._device_info.get("name") or self._discovery_info.name
            model = self._device_info.get("model") or self._discovery_info.name
        else:
            name = self._discovery_info.name or self._discovery_info.address
            model = self._discovery_info.name or self._discovery_info.address

        # First time showing the form
        if user_input is None:
            return self.async_show_form(
                step_id="bluetooth_confirm",
                data_schema=self.add_suggested_values_to_schema(
                    STEP_USER_DATA_SCHEMA,
                    {CONF_ADDRESS: self._discovery_info.address},
                ),
                description_placeholders={
                    "name": name,
                    "model": model,
                },
            )

        # Processing user input
        data = {**user_input, CONF_ADDRESS: self._discovery_info.address}
        errors: dict[str, str] = {}

        try:
            info = await self.validate_input(data)
        except ChandlerSystemsAuthenticationError as err:
            errors["base"] = err.translation_key or "invalid_auth"
        except FlowError as err:
            errors["base"] = err.translation_key or "connection_failed"

        if errors:
            return self.async_show_form(
                step_id="bluetooth_confirm",
                errors=errors,
                data_schema=self.add_suggested_values_to_schema(
                    STEP_USER_DATA_SCHEMA,
                    data,
                ),
                description_placeholders={
                    "name": name,
                    "model": model,
                },
            )

        # Everything is good, creating the entry
        title = (
            self._device_info.get("name") or info["title"]
            if self._device_info
            else info["title"]
        )
        return self.async_create_entry(title=title, data=data)

    async def validate_input(self, data: dict[str, Any]) -> dict[str, str]:
        """Validate the user input without connecting to the device.

        Each extra connection risks hanging the controller, so the key is only
        checked for format here; the coordinator's first session authenticates
        and surfaces a rejected key.
        """
        address: str = data[CONF_ADDRESS]
        auth_key: str = (data.get(CONF_AUTH_KEY) or "").strip()
        if not auth_key:
            raise FlowError(translation_key="invalid_key_format")
        try:
            token = bytes.fromhex(auth_key.replace("-", ""))
        except ValueError as err:
            raise ChandlerSystemsAuthenticationError(
                translation_key="invalid_key_format"
            ) from err
        if len(token) != 16:
            raise ChandlerSystemsAuthenticationError(
                translation_key="invalid_key_format"
            )

        if self._discovery_info:
            address = self._discovery_info.address
        elif async_ble_device_from_address(self.hass, address) is None:
            raise FlowError("No BLE device found for the provided address")

        return {"title": f"Chandler Systems ({address})"}

    async def async_step_create_entry(
        self, _user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create config entry after user flow identification."""
        assert self._user_input is not None

        address = self._user_input[CONF_ADDRESS]
        title = (
            self._device_info.get("name") or f"Chandler Systems ({address})"
            if self._device_info
            else f"Chandler Systems ({address})"
        )
        return self.async_create_entry(title=title, data=self._user_input)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                await self.validate_input(user_input)
            except ChandlerSystemsAuthenticationError as err:
                errors["base"] = err.translation_key or "invalid_auth"
            except Exception as err:  # noqa: BLE001
                _LOGGER.error("Unexpected exception: %s", err)
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(user_input[CONF_ADDRESS])
                self._abort_if_unique_id_configured()

                self._user_input = user_input
                return await self.async_step_create_entry()

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth: the device rejected the stored API key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new API key and reload the entry with it."""
        return await self._async_step_new_key(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user replace the API key (e.g. after re-enabling the API in the app)."""
        return await self._async_step_new_key(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_step_new_key(
        self,
        step_id: str,
        entry: ConfigEntry,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Show the key form; on submit store the key and reload the entry.

        Like setup, this does not connect: the reloaded coordinator's first
        session authenticates with the new key.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_AUTH_KEY: user_input[CONF_AUTH_KEY].strip()}
            try:
                await self.validate_input(data)
            except ChandlerSystemsAuthenticationError as err:
                errors["base"] = err.translation_key or "invalid_auth"
            except FlowError as err:
                errors["base"] = err.translation_key or "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_AUTH_KEY: data[CONF_AUTH_KEY]}
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=STEP_KEY_DATA_SCHEMA,
            errors=errors,
            description_placeholders={"name": entry.title},
        )
