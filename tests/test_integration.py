"""The integration inside Home Assistant."""

import asyncio
from unittest.mock import patch

import pytest
import voluptuous as vol
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from habluetooth import BluetoothServiceInfoBleak
from homeassistant.components.light import DOMAIN as LIGHT
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.govee_h6125 import protocol as p
from custom_components.govee_h6125.const import BASIS_COLORS, DOMAIN
from custom_components.govee_h6125.diagnostics import async_get_config_entry_diagnostics

from .conftest import ADDRESS, NAME

STRIP = "light.vitrine"


@pytest.fixture(autouse=True)
async def _bluetooth(hass, enable_bluetooth, ble_device):
    with (
        patch("custom_components.govee_h6125.bluetooth.async_ble_device_from_address", return_value=ble_device),
        patch("custom_components.govee_h6125.device.COMMAND_TIMEOUT", 0.02),
    ):
        yield


@pytest.fixture
async def entry(hass, lamp):
    entry = MockConfigEntry(domain=DOMAIN, title="Vitrine", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    lamp.sent.clear()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(entry.entry_id)


async def call(hass, domain, service, entity, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)


async def test_entities(hass, entry) -> None:
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 1 + 15 + 1 + 2
    state = hass.states.get(STRIP)
    assert state.state == "on"
    assert state.attributes["rgb_color"] == (255, 0, 0)
    assert state.attributes["brightness"] == 102
    assert state.attributes["effect"] == "off"
    assert len(state.attributes["effect_list"]) == 2 + 11 + 240
    assert hass.states.get("light.vitrine_segment_15").state == "on"


async def test_strip_controls(hass, entry, lamp) -> None:
    await call(hass, LIGHT, "turn_on", STRIP, rgb_color=[0, 0, 255], brightness_pct=70)
    assert lamp.brightness == 70 and lamp.segments[14][1:] == [0, 0, 255]
    await call(hass, LIGHT, "turn_on", STRIP, color_temp_kelvin=2700)
    state = hass.states.get(STRIP)
    assert (state.attributes["color_mode"], state.attributes["color_temp_kelvin"]) == ("color_temp", 2700)
    await call(hass, LIGHT, "turn_on", STRIP, effect="Dracarys")
    assert hass.states.get(STRIP).attributes["effect"] == "Dracarys"
    await call(hass, LIGHT, "turn_on", STRIP, effect="Music: Bloom")
    assert hass.states.get(STRIP).attributes["effect"] == "Music: Bloom"
    await call(hass, LIGHT, "turn_on", STRIP, effect="off")
    assert hass.states.get(STRIP).attributes["color_temp_kelvin"] == 2700
    await call(hass, LIGHT, "turn_off", STRIP)
    assert not lamp.on and hass.states.get(STRIP).state == "off"


async def test_segment_and_settings(hass, entry, lamp) -> None:
    await call(hass, LIGHT, "turn_on", "light.vitrine_segment_2", rgb_color=[0, 255, 0])
    assert lamp.segments[1] == [100, 0, 255, 0] and lamp.segments[0] == [100, 255, 0, 0]
    await call(hass, LIGHT, "turn_off", "light.vitrine_segment_2")
    assert hass.states.get("light.vitrine_segment_2").state == "off"
    await call(hass, "switch", "turn_on", "switch.vitrine_blend_colours")
    assert lamp.gradual == 1
    await call(hass, "number", "set_value", "number.vitrine_music_sensitivity", value=30)
    assert hass.states.get("number.vitrine_music_sensitivity").state == "30"


async def test_actions(hass, entry, lamp) -> None:
    await call(hass, DOMAIN, "set_segments", STRIP, colors=[[255, 0, 0], [0, 255, 0], [0, 0, 255]])
    assert [s[1:] for s in lamp.segments[::5]] == [[255, 0, 0], [0, 255, 0], [0, 0, 255]]
    await call(hass, DOMAIN, "play_diy", STRIP, effect="flow_clockwise", colors=[[1, 2, 3]], speed=80)
    assert lamp.uploads[-1][2:11].hex() == "0409095003010203" + "00"
    assert lamp.commands()[-1].hex() == "33050a01"
    await call(hass, DOMAIN, "play_music", STRIP, mode="Spectrum", rgb_color=[9, 8, 7])
    assert lamp.commands()[-1].hex() == "33051304630001090807"
    with pytest.raises(ServiceValidationError):
        await call(hass, DOMAIN, "set_segments", "light.vitrine_segment_1", colors=[[1, 2, 3]])
    with pytest.raises(vol.Invalid):
        await call(hass, DOMAIN, "set_segments", STRIP, colors=[[1, 2, 300]])
    with pytest.raises(HomeAssistantError):
        await call(hass, DOMAIN, "play_diy", STRIP, effect="chase", colors=[[1, 2, 3]] * 4)


async def test_failure_reaches_the_user(hass, entry, lamp) -> None:
    lamp.refuse.add((p.COMMAND, p.OP_POWER))
    with pytest.raises(HomeAssistantError, match="refused"):
        await call(hass, LIGHT, "turn_off", STRIP)
    assert hass.states.get(STRIP).state == "on"


async def test_connection_switch(hass, entry, lamp) -> None:
    switch = "switch.vitrine_bluetooth_connection"
    await call(hass, "switch", "turn_off", switch)
    assert not lamp.connected
    assert hass.states.get(STRIP).state == "unavailable" and hass.states.get(switch).state == "off"
    await call(hass, "switch", "turn_on", switch)
    async with asyncio.timeout(5):
        while hass.states.get(STRIP).state == "unavailable":
            await asyncio.sleep(0.01)
    assert lamp.connected


async def test_diagnostics_hide_the_address(hass, entry) -> None:
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["firmware"] == "3.04.37" and result["trace"]
    assert ADDRESS not in str(result)


async def test_unload_releases_the_lamp(hass, entry, lamp) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not lamp.connected


async def test_setup_retries_without_the_lamp(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="x", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    with patch("custom_components.govee_h6125.bluetooth.async_ble_device_from_address", return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


def _info():
    advertisement = AdvertisementData(NAME, {}, {}, [], None, -60, ())
    return BluetoothServiceInfoBleak(
        NAME, ADDRESS, -60, {}, {}, [], "local", BLEDevice(ADDRESS, NAME, {}), advertisement, True, 0.0, None
    )


async def test_flows(hass, lamp) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=_info())
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "confirm")
    with patch("custom_components.govee_h6125.config_flow.async_discovered_service_info", return_value=[_info()]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["step_id"] == "user"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["data"] == {CONF_ADDRESS: ADDRESS}
    await hass.async_block_till_done()

    entry = result["result"]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"light_count": 100})
    await hass.async_block_till_done()
    assert entry.runtime_data.lights == 100

    with patch("custom_components.govee_h6125.config_flow.async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["reason"] == "no_devices_found"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_several_segments_at_once(hass, entry, lamp) -> None:
    """A light group switches its members in one call; on a dark strip they must not darken each other."""
    group = [f"light.vitrine_segment_{n}" for n in (1, 2, 3)]
    await call(hass, LIGHT, "turn_off", STRIP)
    await call(hass, LIGHT, "turn_on", group, rgb_color=[0, 255, 0])
    assert [segment[1:] for segment in lamp.segments] == [[0, 255, 0]] * 3 + [[0, 0, 0]] * 12
    await call(hass, LIGHT, "turn_off", group)
    assert not lamp.on and all(segment[1:] == [0, 0, 0] for segment in lamp.segments)
    assert hass.states.get(STRIP).state == "off"


async def test_saved_colours_come_back(hass, entry, lamp) -> None:
    """A Home Assistant scene of the segments restores them after an effect, and from a dark strip."""
    segments = [f"light.vitrine_segment_{n}" for n in range(1, 16)]
    assert await async_setup_component(hass, "scene", {})
    await hass.async_block_till_done()
    colors = [[0, 255, 0]] * 3 + [[0, 0, 255]] * 4 + [[128, 0, 255]] * 4 + [[255, 128, 0]] * 4
    await call(hass, DOMAIN, "set_segments", STRIP, colors=colors)
    await hass.services.async_call("scene", "create", {"scene_id": "x", "snapshot_entities": segments}, blocking=True)

    async def restored() -> bool:
        lamp.sent.clear()
        await call(hass, "scene", "turn_on", "scene.x")
        return lamp.on and lamp.mode[0] == p.MODE_STATIC and [list(s[1:]) for s in lamp.segments] == colors

    await call(hass, LIGHT, "turn_on", STRIP, rgb_color=[255, 0, 0])
    assert await restored(), "after another colour"
    await call(hass, LIGHT, "turn_off", STRIP)
    assert await restored(), "after off"
    await call(hass, LIGHT, "turn_on", STRIP, effect="Sunrise")
    assert await restored(), "after an effect"


async def test_basis_effect(hass, entry, lamp) -> None:
    assert hass.states.get(STRIP).attributes["effect_list"][:2] == ["Basis", "off"]
    await call(hass, LIGHT, "turn_on", STRIP, effect="Sunrise")
    await call(hass, LIGHT, "turn_off", STRIP)
    await call(hass, LIGHT, "turn_on", STRIP, effect="Basis")
    assert lamp.on and lamp.mode[0] == p.MODE_STATIC
    assert [tuple(segment[1:]) for segment in lamp.segments] == BASIS_COLORS
    assert hass.states.get(STRIP).attributes["effect"] == "Basis"
    await call(hass, LIGHT, "turn_on", STRIP, brightness=128)
    assert hass.states.get(STRIP).attributes["effect"] == "Basis"
    await call(hass, LIGHT, "turn_on", STRIP, effect="off")
    assert len({tuple(segment[1:]) for segment in lamp.segments}) == 1
    assert hass.states.get(STRIP).attributes["effect"] == "off"
