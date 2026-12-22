"""Frames against captures and vectors published by other projects, and against docs/PROTOCOL.md."""

import pytest

from custom_components.govee_h6125 import protocol as p
from custom_components.govee_h6125.scenes import load_scenes

RAINBOW = "07ff0000ff7f00ffff0000ff000000ff00ffff8b00ff"


@pytest.mark.parametrize(
    ("built", "expected"),
    [
        (p.power(True), "3301010000000000000000000000000000000033"),
        (p.color((255, 0, 0)), "33051501ff00000000000000ff7f00000000005d"),
        (p.color((0x12, 0x34, 0x56)), "330515011234560000000000ff7f0000000000d2"),
        (p.color_temperature(4000), "33051501ffffff0fa0ffd5a1ff7f"),
        (p.color_temperature(2700, 2), "33051501ffffff0a8cffae540200"),
        (p.brightness(50), "33043200"),
        (p.brightness(200), "330464"),
        (p.segment_brightness(20, 1 << 14), "33051502140040"),
        (p.scene(16182), "330504363f00"),
        (p.diy(1), "33050a010000"),
        (p.music(0x03, 99, calm=True), "33051303630100"),
        (p.music(0x04, 50, rgb=(1, 2, 3)), "33051304320001010203"),
        (p.music(0x35, 99, calm=True, rgb=(1, 2, 3)), "330513356300000000"),
        (p.query(p.OP_SEGMENTS, 5), "aaa505"),
    ],
)
def test_frames(built: bytes, expected: str) -> None:
    assert built.hex().startswith(expected)
    assert p.is_valid(built)


def test_uploads_use_the_final_index_and_a_terminator() -> None:
    body = bytes(range(1, 41))
    assert [f[:-1].hex() for f in p.upload(2, body[:14])] == ["a300010202" + body[:14].hex(), "a3ff" + "00" * 17]
    assert [f[1] for f in p.upload(2, body[:15])] == [0, 0xFF]
    frames = p.upload(1, body)
    assert [f[1] for f in frames] == [0, 1, 0xFF]
    assert b"".join(f[2:-1] for f in frames) == (b"\x01\x03\x01" + body).ljust(51, b"\0")
    with pytest.raises(ValueError):
        p.upload(1, bytes(5000))


@pytest.mark.parametrize(
    ("mode", "body"),
    [
        (0x33, "33" + RAINBOW + "010101196201030614"),
        (0x34, "34" + RAINBOW + "000f230107"),
        (0x35, "35" + RAINBOW + "01020555"),
    ],
)
def test_music_presets_for_50_ics(mode: int, body: str) -> None:
    payload = b"".join(f[2:-1] for f in p.music_upload(mode, 50))
    assert payload[2] == 0x41
    assert payload[3:].hex().startswith(body)


def test_every_music_mode_and_diy_effect_builds() -> None:
    for mode in p.MUSIC_MODES.values():
        for lights in (1, 29, 30, 50, 255):
            assert bool(p.music_upload(mode, lights)) == (mode >= 0x30)
    for effect in p.DIY_EFFECTS:
        assert p.diy_upload(effect, 50, [(1, 2, 3)])
    assert p.diy_upload("stream_clockwise", 50, [(255, 0, 0), (0, 0, 255)])[0][4:15].hex() == "0408093206ff00000000ff"
    with pytest.raises(ValueError):
        p.diy_upload("chase", 50, [(0, 0, 0)] * 4)


def test_kelvin_grid() -> None:
    assert [p.normalize_kelvin(k) for k in (1000, 2749, 65000)] == [2000, 2700, 9000]
    assert all(p.rgb_to_kelvin(p.kelvin_to_rgb(k)) == k for k in range(2000, 9001, 100))
    assert p.rgb_to_kelvin((255, 0, 0)) is None


def test_scenes_have_unique_codes_and_fit_an_upload() -> None:
    scenes = load_scenes()
    assert len(scenes) == 240
    assert len({scene.code for scene in scenes.values()}) == 240
    for scene in scenes.values():
        assert scene.kind in (0, 1, 2)
        assert bool(scene.param) == (scene.kind != 0)
        if scene.param:
            assert p.upload(scene.kind, scene.param)[-1][1] == 0xFF


def test_v1_encryption_vectors() -> None:
    request = p.frame(b"\xe7\x01" + bytes(range(17)))
    assert p.encrypt(p.HANDSHAKE_KEY, request).hex() == "4d59159c56527d09941c0344c948c99166e150a9"
    reply = p.decrypt(p.HANDSHAKE_KEY, bytes.fromhex("2a66e4d3367c78e244591c6a1c9f3d1176f140b9"))
    key = reply[2:18]
    assert key == bytes(range(0x10, 0x20))
    assert p.encrypt(key, p.power(True)).hex() == "d7c94bb5254c7e1aabf9db93f0e760634bb000ff"
    assert p.decrypt(key, p.encrypt(key, p.power(True))) == p.power(True)


@pytest.mark.parametrize(
    ("marker", "version"), [("", 0), ("00020000", 0), ("ff0102", 0), ("01000000", 0), ("0101", 1), ("020201000301", 2)]
)
def test_encryption_marker(marker: str, version: int) -> None:
    assert p.encryption_version(bytes.fromhex(marker)) == version
