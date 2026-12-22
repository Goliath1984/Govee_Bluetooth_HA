"""Shared entity behaviour."""

from collections.abc import Awaitable

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .device import GoveeError, GoveeH6125


class GoveeEntity(Entity):
    """An entity that follows the lamp's state."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: GoveeH6125, key: str) -> None:
        self.device = device
        self._attr_unique_id = f"{device.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            connections={(CONNECTION_BLUETOOTH, device.address)},
            manufacturer="Govee",
            model="H6125",
            name=device.name,
            sw_version=device.firmware,
            hw_version=device.hardware,
        )

    @property
    def available(self) -> bool:
        return self.device.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.device.subscribe(self.async_write_ha_state))

    async def _run(self, command: Awaitable[None]) -> None:
        try:
            await command
        except (GoveeError, ValueError) as err:
            raise HomeAssistantError(f"{self.device.name}: {err}") from err
