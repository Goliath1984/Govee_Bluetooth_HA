"""The strip and its fifteen segments as lights."""

from typing import Any

import voluptuous as vol
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GoveeConfigEntry
from . import protocol as p
from .const import BASIS_COLORS, BASIS_EFFECT, MUSIC_PREFIX
from .device import GoveeH6125, Segment
from .entity import GoveeEntity
from .scenes import load_scenes

PARALLEL_UPDATES = 0

_RGB = vol.All(vol.ExactSequence((cv.byte,) * 3), vol.Coerce(tuple))
_PERCENT = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))


async def async_setup_entry(
    _hass: HomeAssistant, entry: GoveeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    device = entry.runtime_data
    async_add_entities([GoveeStrip(device), *(GoveeSegment(device, n) for n in range(p.SEGMENT_COUNT))])

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "set_segments",
        {
            vol.Required("colors"): vol.All(cv.ensure_list, vol.Length(min=1, max=p.SEGMENT_COUNT), [_RGB]),
            vol.Optional("layout", default="stretch"): vol.In(("stretch", "repeat")),
            vol.Optional("brightness_pct"): _PERCENT,
        },
        "async_set_segments",
    )
    platform.async_register_entity_service(
        "play_diy",
        {
            vol.Required("effect"): vol.In(list(p.DIY_EFFECTS)),
            vol.Required("colors"): vol.All(cv.ensure_list, vol.Length(min=1, max=8), [_RGB]),
            vol.Optional("speed", default=50): _PERCENT,
        },
        "async_play_diy",
    )
    platform.async_register_entity_service(
        "play_music",
        {
            vol.Required("mode"): vol.In(list(p.MUSIC_MODES)),
            vol.Optional("sensitivity"): vol.All(vol.Coerce(int), vol.Range(min=0, max=99)),
            vol.Optional("calm", default=False): cv.boolean,
            vol.Optional("rgb_color"): _RGB,
        },
        "async_play_music",
    )


def _to_percent(value: int) -> int:
    return max(1, round(value * 100 / 255))


class _GoveeLight(GoveeEntity, LightEntity):
    async def async_set_segments(self, **_kwargs: Any) -> None:
        raise ServiceValidationError("use this action on the whole strip, not on a segment")

    async_play_diy = async_play_music = async_set_segments


class GoveeStrip(_GoveeLight):
    """The whole strip, with scenes and music modes as effects."""

    _attr_name = None
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}  # noqa: RUF012
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_min_color_temp_kelvin = p.KELVIN_MIN
    _attr_max_color_temp_kelvin = p.KELVIN_MAX

    def __init__(self, device: GoveeH6125) -> None:
        super().__init__(device, "strip")
        self._scenes = load_scenes()
        self._scene_names = {scene.code: name for name, scene in self._scenes.items()}
        self._attr_effect_list = [
            BASIS_EFFECT,
            EFFECT_OFF,
            *(MUSIC_PREFIX + name for name in p.MUSIC_MODES),
            *sorted(self._scenes),
        ]

    @property
    def is_on(self) -> bool:
        return self.device.state.on

    @property
    def brightness(self) -> int:
        return round(self.device.state.brightness * 255 / 100)

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.COLOR_TEMP if self.device.state.kelvin else ColorMode.RGB

    @property
    def color_temp_kelvin(self) -> int | None:
        return self.device.state.kelvin

    @property
    def rgb_color(self) -> p.Rgb:
        return self.device.state.rgb

    @property
    def effect(self) -> str | None:
        state = self.device.state
        match state.mode:
            case p.MODE_STATIC:
                shown = [segment.rgb if segment and segment.lit else None for segment in state.segments]
                return BASIS_EFFECT if shown == BASIS_COLORS else EFFECT_OFF
            case p.MODE_SCENE:
                return self._scene_names.get(state.effect_code or 0)
            case p.MODE_MUSIC if state.effect_code in p.MUSIC_NAMES:
                return MUSIC_PREFIX + p.MUSIC_NAMES[state.effect_code]
        return None  # a DIY effect, or one this integration does not know

    async def async_turn_on(self, **kwargs: Any) -> None:
        effect: str | None = kwargs.get(ATTR_EFFECT)
        brightness = _to_percent(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
        rgb, kelvin = kwargs.get(ATTR_RGB_COLOR), kwargs.get(ATTR_COLOR_TEMP_KELVIN)
        if effect is None or effect == EFFECT_OFF:
            if effect == EFFECT_OFF and rgb is None and kelvin is None:
                await self._run(self.device.static())
                if brightness is None:
                    return
            await self._run(self.device.turn_on(brightness=brightness, rgb=rgb, kelvin=kelvin))
            return
        if effect == BASIS_EFFECT:
            await self._run(self.device.set_segments(BASIS_COLORS, brightness))
            return
        name = effect.removeprefix(MUSIC_PREFIX)
        if effect.startswith(MUSIC_PREFIX) and name in p.MUSIC_MODES:
            command = self.device.play_music(p.MUSIC_MODES[name])
        elif effect in self._scenes:
            command = self.device.play_scene(self._scenes[effect])
        else:
            raise ServiceValidationError(f"unknown effect {effect}")
        await self._run(command)
        if brightness is not None:
            await self._run(self.device.turn_on(brightness=brightness))

    async def async_turn_off(self, **_kwargs: Any) -> None:
        await self._run(self.device.turn_off())

    async def async_set_segments(  # type: ignore[override]
        self, colors: list[p.Rgb], layout: str, brightness_pct: int | None = None
    ) -> None:
        count = len(colors)
        pattern = [
            colors[n % count] if layout == "repeat" else colors[n * count // p.SEGMENT_COUNT]
            for n in range(p.SEGMENT_COUNT)
        ]
        await self._run(self.device.set_segments(pattern, brightness_pct))

    async def async_play_diy(self, effect: str, colors: list[p.Rgb], speed: int) -> None:  # type: ignore[override]
        await self._run(self.device.play_diy(effect, speed, colors))

    async def async_play_music(  # type: ignore[override]
        self, mode: str, calm: bool, sensitivity: int | None = None, rgb_color: p.Rgb | None = None
    ) -> None:
        await self._run(self.device.play_music(p.MUSIC_MODES[mode], sensitivity, calm, rgb_color))


class GoveeSegment(_GoveeLight):
    """One of the fifteen segments; its brightness is relative to the strip's."""

    _attr_translation_key = "segment"
    _attr_supported_color_modes = {ColorMode.RGB}  # noqa: RUF012
    _attr_color_mode = ColorMode.RGB

    def __init__(self, device: GoveeH6125, index: int) -> None:
        super().__init__(device, f"segment_{index + 1}")
        self._index = index
        self._attr_translation_placeholders = {"number": str(index + 1)}

    @property
    def _shown(self) -> Segment | None:
        """What the segment shows; unknown during an effect, else Home Assistant would skip restoring its colour."""
        state = self.device.state
        return state.segments[self._index] if state.mode == p.MODE_STATIC else None

    @property
    def is_on(self) -> bool:
        state = self.device.state
        segment = state.segments[self._index]
        # While an effect runs, the stored segment state does not say what is lit.
        return state.on and (state.mode != p.MODE_STATIC or segment is None or segment.lit)

    @property
    def brightness(self) -> int | None:
        segment = self._shown
        return round(segment.brightness * 255 / 100) if segment else None

    @property
    def rgb_color(self) -> p.Rgb | None:
        segment = self._shown
        return segment.rgb if segment else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = _to_percent(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
        await self._run(self.device.set_segment(self._index, brightness=brightness, rgb=kwargs.get(ATTR_RGB_COLOR)))

    async def async_turn_off(self, **_kwargs: Any) -> None:
        if self.device.state.on:
            await self._run(self.device.turn_off_segment(self._index))
