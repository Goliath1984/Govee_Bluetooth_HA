"""Colour blending, and the Bluetooth connection itself."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GoveeConfigEntry
from .device import GoveeH6125
from .entity import GoveeEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    _hass: HomeAssistant, entry: GoveeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([GradualSwitch(entry.runtime_data), ConnectionSwitch(entry.runtime_data)])


class GradualSwitch(GoveeEntity, SwitchEntity):
    """Whether colours blend between neighbouring segments."""

    _attr_translation_key = "gradual"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, device: GoveeH6125) -> None:
        super().__init__(device, "gradual")

    @property
    def is_on(self) -> bool | None:
        return self.device.state.gradual

    async def async_turn_on(self, **_kwargs: Any) -> None:
        await self._run(self.device.set_gradual(True))

    async def async_turn_off(self, **_kwargs: Any) -> None:
        await self._run(self.device.set_gradual(False))


class ConnectionSwitch(GoveeEntity, SwitchEntity):
    """Switch off to let the Govee app connect: the lamp accepts one connection at a time."""

    _attr_translation_key = "connection"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, device: GoveeH6125) -> None:
        super().__init__(device, "connection")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.device.enabled

    async def async_turn_on(self, **_kwargs: Any) -> None:
        await self.device.set_enabled(True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        await self.device.set_enabled(False)
