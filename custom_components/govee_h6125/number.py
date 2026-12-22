"""Microphone sensitivity of the music modes."""

from homeassistant.components.number import NumberEntity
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
    async_add_entities([MusicSensitivity(entry.runtime_data)])


class MusicSensitivity(GoveeEntity, NumberEntity):
    """Applies at once when a music mode runs, otherwise to the next one."""

    _attr_translation_key = "music_sensitivity"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 99
    _attr_native_step = 1

    def __init__(self, device: GoveeH6125) -> None:
        super().__init__(device, "music_sensitivity")

    @property
    def native_value(self) -> float:
        return self.device.music_sensitivity

    async def async_set_native_value(self, value: float) -> None:
        await self._run(self.device.set_music_sensitivity(int(value)))
