"""The device client against the fake lamp."""

from unittest.mock import patch

import pytest

from custom_components.govee_h6125 import protocol as p
from custom_components.govee_h6125.device import GoveeError, GoveeH6125
from custom_components.govee_h6125.scenes import load_scenes

from .conftest import ADDRESS, NAME


@pytest.fixture(autouse=True)
def _short_timeouts():
    base = "custom_components.govee_h6125.device."
    with (
        patch(base + "COMMAND_TIMEOUT", 0.02),
        patch(base + "QUERY_TIMEOUT", 0.02),
        patch(base + "UPLOAD_TIMEOUT", 0.02),
    ):
        yield


@pytest.fixture
async def device(lamp, ble_device):
    device = GoveeH6125(lambda: ble_device, ADDRESS, NAME, 50)
    await device.connect()
    lamp.sent.clear()
    yield device
    await device.disconnect()


async def test_connect_reads_everything(device) -> None:
    assert device.available
    assert (device.firmware, device.hardware) == ("3.04.37", "3.01.10")
    assert (device.state.on, device.state.brightness, device.state.rgb) == (True, 40, (255, 0, 0))
    assert device.state.gradual is False
    assert all(segment.rgb == (255, 0, 0) for segment in device.state.segments)


async def test_encrypted_session(lamp, ble_device) -> None:
    lamp.marker = b"\x01\x01"
    device = GoveeH6125(lambda: ble_device, ADDRESS, NAME, 50)
    await device.connect()
    await device.turn_on(rgb=(0, 0, 255))
    assert device.firmware == "3.04.37"
    assert lamp.segments[0] == [100, 0, 0, 255]


async def test_unsupported_encryption_is_named(lamp, ble_device) -> None:
    lamp.marker = b"\x01\x02"
    device = GoveeH6125(lambda: ble_device, ADDRESS, NAME, 50)
    with pytest.raises(GoveeError, match="version 2"):
        await device.connect()
    assert not lamp.connected


async def test_silent_lamp_fails_to_connect(lamp, ble_device) -> None:
    lamp.silent.add((p.QUERY, p.OP_POWER))
    device = GoveeH6125(lambda: ble_device, ADDRESS, NAME, 50)
    with pytest.raises(GoveeError, match="device security"):
        await device.connect()
    assert not lamp.connected and not device.available


async def test_scene_uploads_before_it_starts(device, lamp) -> None:
    scene = load_scenes()["Dracarys"]
    lamp.on = device.state.on = False
    await device.play_scene(scene)
    kinds = [data[0] for data in lamp.sent]
    assert kinds[0] == p.COMMAND and kinds[-1] == p.COMMAND and set(kinds[1:-1]) == {p.UPLOAD}
    assert lamp.uploads[0][2] == 2 and lamp.uploads[0][3:].startswith(scene.param)
    assert (device.state.mode, device.state.effect_code) == (p.MODE_SCENE, scene.code)


async def test_refused_upload_does_not_start_the_scene(device, lamp) -> None:
    lamp.refuse.add((p.UPLOAD, 2))
    with pytest.raises(GoveeError, match="refused"):
        await device.play_scene(load_scenes()["Dracarys"])
    assert lamp.commands() == []
    assert device.state.mode == p.MODE_STATIC


async def test_unconfirmed_command_leaves_the_state_alone(device, lamp) -> None:
    lamp.silent.add((p.COMMAND, p.OP_BRIGHTNESS))
    with pytest.raises(GoveeError, match="confirm"):
        await device.turn_on(brightness=80)
    assert device.state.brightness == 40


async def test_music(device, lamp) -> None:
    await device.play_music(p.MUSIC_MODES["Rhythm"], 70, calm=True, rgb=(1, 2, 3))
    assert lamp.commands()[-1].hex() == "33051303460101010203"
    await device.set_music_sensitivity(20)
    assert lamp.commands()[-1].hex() == "33051303140101010203"
    await device.play_music(p.MUSIC_MODES["Fountain"])
    assert lamp.uploads[-1][2:4] == b"\x41\x35"
    assert lamp.commands()[-1].hex() == "3305133514"


async def test_segment_on_a_dark_strip_lights_alone(device, lamp) -> None:
    await device.turn_off()
    await device.set_segment(3, rgb=(0, 255, 0), brightness=50)
    assert lamp.on
    assert lamp.segments[3] == [50, 0, 255, 0]
    assert all(segment[1:] == [0, 0, 0] for n, segment in enumerate(lamp.segments) if n != 3)


async def test_strip_comes_back_after_all_segments_were_switched_off(device, lamp) -> None:
    await device.set_segment(4, rgb=(0, 0, 255), brightness=30)
    before = [list(segment) for segment in lamp.segments]
    for index in range(p.SEGMENT_COUNT):
        assert lamp.on
        await device.turn_off_segment(index)
    assert not lamp.on and all(segment[1:] == [0, 0, 0] for segment in lamp.segments)
    async with device._lock:
        await device._read_segments()
    await device.turn_on()
    assert lamp.on and [segment[1:] for segment in lamp.segments] == [segment[1:] for segment in before]


async def test_segment_comes_back_in_its_colour(device, lamp) -> None:
    await device.set_segment(4, rgb=(0, 0, 255), brightness=30)
    await device.turn_off_segment(4)
    assert lamp.segments[4][1:] == [0, 0, 0] and lamp.segments[3] == [100, 255, 0, 0]
    await device.set_segment(4)
    assert lamp.segments[4] == [30, 0, 0, 255]


async def test_colour_brings_back_segments_left_at_zero_brightness(device, lamp) -> None:
    for index in range(p.SEGMENT_COUNT):
        await device.set_segment(index, brightness=0)
    await device.play_scene(load_scenes()["Sunrise"])
    await device.turn_on(rgb=(0, 0, 255))
    assert all(segment == [100, 0, 0, 255] for segment in lamp.segments)


async def test_segments_group_equal_colours(device, lamp) -> None:
    red, blue = (255, 0, 0), (0, 0, 255)
    await device.set_segments([red, blue] * 7 + [red])
    assert [segment[1:] == [255, 0, 0] for segment in lamp.segments] == [True, False] * 7 + [True]
    assert len(lamp.commands()) == 3


async def test_poll_sees_outside_changes(device, lamp) -> None:
    lamp.on = False
    lamp.brightness = 90
    device._next_state = 0
    await device._poll()
    assert (device.state.on, device.state.brightness) == (False, 90)


async def test_reconnects_after_a_lost_link(device, lamp) -> None:
    lamp.drop()
    assert not device.available
    await device.turn_on(kelvin=3000)
    assert device.available
    assert device.state.kelvin == 3000


async def test_released_connection_stays_released(device, lamp) -> None:
    await device.set_enabled(False)
    assert not lamp.connected
    with pytest.raises(GoveeError, match="switched off"):
        await device.turn_on()
