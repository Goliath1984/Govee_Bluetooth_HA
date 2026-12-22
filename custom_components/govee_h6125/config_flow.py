"""Set up an H6125 found over Bluetooth."""

from typing import Any

import voluptuous as vol
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .const import CONF_LIGHTS, DEFAULT_LIGHTS, DOMAIN


class GoveeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Discovery, or a choice from the strips in range."""

    def __init__(self) -> None:
        self._name = ""

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._name = discovery_info.name
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            assert self.unique_id is not None
            return self.async_create_entry(title=self._name, data={CONF_ADDRESS: self.unique_id})
        self._set_confirm_only()
        return self.async_show_form(step_id="confirm", description_placeholders={"name": self._name})

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        configured = self._async_current_ids(include_ignore=False)
        found = {
            info.address: info.name
            for info in async_discovered_service_info(self.hass, connectable=True)
            if "H6125" in (info.name or "").upper() and info.address not in configured
        }
        if user_input is not None and (address := user_input[CONF_ADDRESS]) in found:
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=found[address], data={CONF_ADDRESS: address})
        if not found:
            return self.async_abort(reason="no_devices_found")
        choices = {address: f"{name} ({address})" for address, name in found.items()}
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(choices)})
        )

    @staticmethod
    @callback
    def async_get_options_flow(_entry: ConfigEntry) -> OptionsFlow:
        return GoveeOptionsFlow()


class GoveeOptionsFlow(OptionsFlow):
    """How many ICs the strip has, which scales the music modes."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_LIGHTS, DEFAULT_LIGHTS)
        schema = vol.Schema({vol.Required(CONF_LIGHTS, default=current): vol.All(int, vol.Range(min=1, max=255))})
        return self.async_show_form(step_id="init", data_schema=schema)
