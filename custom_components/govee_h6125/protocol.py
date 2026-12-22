"""Govee H6125 BLE protocol ("10/x" controllers, hardware 3.x): frames, uploads, colour tables, v1 encryption.

No Home Assistant imports. The wire format is described in docs/PROTOCOL.md.
"""

from collections.abc import Iterable, Sequence

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

type Rgb = tuple[int, int, int]
BLACK: Rgb = (0, 0, 0)

NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"
WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
ENCRYPTION_UUID = "00010203-0405-0607-0809-0a0b0c0d2b12"

FRAME_SIZE = 20
SEGMENT_COUNT = 15
SEGMENTS_PER_PAGE = 3
SEGMENT_PAGES = SEGMENT_COUNT // SEGMENTS_PER_PAGE
ALL_SEGMENTS = (1 << SEGMENT_COUNT) - 1
KELVIN_MIN = 2000
KELVIN_MAX = 9000

COMMAND = 0x33
QUERY = 0xAA
UPLOAD = 0xA3
REPORT = 0xEE

OP_POWER = 0x01
OP_BRIGHTNESS = 0x04
OP_MODE = 0x05
OP_FIRMWARE = 0x06
OP_HARDWARE = 0x07
OP_GRADUAL = 0xA3
OP_SEGMENTS = 0xA5

MODE_SCENE = 0x04
MODE_DIY = 0x0A
MODE_MUSIC = 0x13
MODE_STATIC = 0x15

UPLOAD_MUSIC = 0x41
UPLOAD_PALETTE_DIY = 0x04

MUSIC_MODES = {
    "Energetic": 0x05,
    "Rhythm": 0x03,
    "Spectrum": 0x04,
    "Rolling": 0x06,
    "Separation": 0x32,
    "Hopping": 0x33,
    "Piano Keys": 0x34,
    "Fountain": 0x35,
    "Day and Night": 0x37,
    "Bloom": 0x30,
    "Shiny": 0x31,
}
MUSIC_NAMES = {code: name for name, code in MUSIC_MODES.items()}
_FIRST_UPLOADED_MUSIC_MODE = 0x30

# key: (family, variant, most colours)
DIY_EFFECTS = {
    "fade": (0, 0, 8),
    "fade_sections": (0, 1, 8),
    "fade_cycle": (0, 2, 8),
    "jumping": (1, 0, 8),
    "jumping_cycle": (1, 2, 8),
    "blinking": (2, 0, 8),
    "blinking_sections": (2, 1, 8),
    "blinking_cycle": (2, 2, 8),
    "marquee_together": (3, 3, 8),
    "marquee_gather": (3, 4, 8),
    "marquee_disperse": (3, 5, 8),
    "music_rhythm": (4, 8, 8),
    "music_spectrum": (4, 6, 8),
    "music_rolling": (4, 7, 8),
    "stream_clockwise": (8, 9, 8),
    "stream_counterclockwise": (8, 10, 8),
    "flow_clockwise": (9, 9, 8),
    "flow_counterclockwise": (9, 10, 8),
    "chase": (10, 0, 3),
}


def checksum(data: bytes) -> int:
    """XOR of all bytes."""
    value = 0
    for byte in data:
        value ^= byte
    return value


def frame(data: bytes | Sequence[int]) -> bytes:
    """Zero-pad to 19 bytes and append the checksum."""
    raw = bytes(data)
    if len(raw) >= FRAME_SIZE:
        raise ValueError("a frame carries at most 19 bytes")
    raw = raw.ljust(FRAME_SIZE - 1, b"\0")
    return raw + bytes([checksum(raw)])


def is_valid(data: bytes) -> bool:
    """Whether this is a complete frame with a correct checksum."""
    return len(data) == FRAME_SIZE and checksum(data[:-1]) == data[-1]


def _mask(mask: int) -> bytes:
    if not 0 < mask <= ALL_SEGMENTS:
        raise ValueError("no such segment")
    return mask.to_bytes(2, "little")


def _percent(value: int) -> int:
    return max(0, min(100, value))


def power(on: bool) -> bytes:
    return frame([COMMAND, OP_POWER, on])


def brightness(percent: int) -> bytes:
    return frame([COMMAND, OP_BRIGHTNESS, _percent(percent)])


def gradual(on: bool) -> bytes:
    """Whether colours blend between neighbouring segments."""
    return frame([COMMAND, OP_GRADUAL, on])


def color(rgb: Rgb, mask: int = ALL_SEGMENTS) -> bytes:
    return frame([COMMAND, OP_MODE, MODE_STATIC, 1, *rgb, 0, 0, 0, 0, 0, *_mask(mask)])


def color_temperature(kelvin: int, mask: int = ALL_SEGMENTS) -> bytes:
    """Kelvin is big-endian and travels with the tone it renders as; the mask is little-endian."""
    kelvin = normalize_kelvin(kelvin)
    return frame(
        [COMMAND, OP_MODE, MODE_STATIC, 1, 255, 255, 255, *kelvin.to_bytes(2), *kelvin_to_rgb(kelvin), *_mask(mask)]
    )


def segment_brightness(percent: int, mask: int) -> bytes:
    """Brightness of single segments, relative to the strip's own."""
    return frame([COMMAND, OP_MODE, MODE_STATIC, 2, _percent(percent), *_mask(mask)])


def scene(code: int) -> bytes:
    return frame([COMMAND, OP_MODE, MODE_SCENE, *code.to_bytes(2, "little")])


def diy(code: int) -> bytes:
    return frame([COMMAND, OP_MODE, MODE_DIY, *code.to_bytes(2, "little")])


def music(mode: int, sensitivity: int, calm: bool = False, rgb: Rgb | None = None) -> bytes:
    """Start a music mode; `calm` and `rgb` exist only for the modes without an uploaded body."""
    head = [COMMAND, OP_MODE, MODE_MUSIC, mode, max(0, min(99, sensitivity))]
    if mode >= _FIRST_UPLOADED_MUSIC_MODE:
        return frame(head)
    return frame([*head, calm, rgb is not None, *(rgb or ())])


def query(domain: int, argument: int = 0) -> bytes:
    return frame([QUERY, domain, argument])


def upload(kind: int, body: bytes) -> list[bytes]:
    """Split an effect body into A3 frames; a body that fits one frame is followed by an empty terminator."""
    size = FRAME_SIZE - 3
    count = max(2, -(-(len(body) + 3) // size))
    if count > 0xFF:
        raise ValueError("effect is too long")
    payload = (bytes([1, count, kind]) + body).ljust(count * size, b"\0")
    return [
        frame(bytes([UPLOAD, 0xFF if index == count - 1 else index]) + payload[index * size : (index + 1) * size])
        for index in range(count)
    ]


_RAINBOW = bytes.fromhex("ff0000 ff7f00 ffff00 00ff00 0000ff 00ffff 8b00ff")


def music_upload(mode: int, lights: int) -> list[bytes]:
    """The app's preset for a music mode, scaled to the ICs on the strip; empty when the mode needs none."""
    if mode < _FIRST_UPLOADED_MUSIC_MODE:
        return []
    long = lights >= 30
    match mode:
        case 0x30:  # no-rhythm speed, rhythm speed
            tail = [10, 80]
        case 0x31:  # minimum and maximum brightness, speed
            tail = [5, 100, 10]
        case 0x32:  # point, gradient, speed
            tail = [3, 0, 99 if long else 97]
        case 0x33:  # background (01 01 01: none), brightness, speed, piece length and count bounds
            tail = [1, 1, 1, 25, 98, 1, 3, max(1, (lights * 6 + 49) // 50), max(1, (lights * 2 + 4) // 5)]
        case 0x34:  # gradient, keys, speed, fewest and most keys off
            keys = 15 if long else max(1, lights * 3 // 4)
            off = 1 if long else max(1, (lights + 3) // 4)
            tail = [0, keys, 35 if lights > 30 else 10, off, max(off, keys // 2)]
        case 0x35:  # start (1: both ways), piece length, pieces, speed
            tail = [1, 2, (lights + 9) // 10, 85] if long else [1, 1, max(1, lights // 4), 80]
        case 0x37:  # pieces, speed, gradient
            tail = [7 if long else max(1, lights // 2), 20, 0]
        case _:
            raise ValueError("unknown music mode")
    return upload(UPLOAD_MUSIC, bytes([mode, len(_RAINBOW) // 3]) + _RAINBOW + bytes(tail))


def diy_upload(effect: str, speed: int, colors: Sequence[Rgb]) -> list[bytes]:
    """A palette effect from the app's DIY editor."""
    family, variant, most = DIY_EFFECTS[effect]
    if not 1 <= len(colors) <= most:
        raise ValueError(f"{effect} takes 1 to {most} colours")
    palette = b"".join(bytes(rgb) for rgb in colors)
    return upload(UPLOAD_PALETTE_DIY, bytes([family, variant, _percent(speed), len(palette)]) + palette)


def segment_mask(segments: Iterable[int]) -> int:
    """Mask for zero-based segments."""
    mask = 0
    for segment in segments:
        mask |= 1 << segment
    return mask


# The tone the app sends beside each Kelvin value, one per 100 K from 2000 K.
_KELVIN_RGB: list[Rgb] = [
    tuple(bytes.fromhex(tone))  # type: ignore[misc]
    for tone in [
        "ff8d0b",
        "ff921d",
        "ff9829",
        "ff9d33",
        "ffa23c",
        "ffa645",
        "ffaa4d",
        "ffae54",
        "ffb25b",
        "ffb662",
        "ffb969",
        "ffbd6f",
        "ffc076",
        "ffc37c",
        "ffc682",
        "ffc987",
        "ffcb8d",
        "ffce92",
        "ffd097",
        "ffd39c",
        "ffd5a1",
        "ffd7a6",
        "ffd9ab",
        "ffdbaf",
        "ffddb4",
        "ffdfb8",
        "ffe1bc",
        "ffe2c0",
        "ffe4c4",
        "ffe5c8",
        "ffe7cc",
        "ffe8d0",
        "ffead3",
        "ffebd7",
        "ffedda",
        "ffeede",
        "ffefe1",
        "fff0e4",
        "fff1e7",
        "fff3ea",
        "fff4ed",
        "fff5f0",
        "fff6f3",
        "fff7f7",
        "fff8f8",
        "fff9fb",
        "fff9fd",
        "fefaff",
        "fcf8ff",
        "faf7ff",
        "f7f5ff",
        "f5f4ff",
        "f3f3ff",
        "f1f1ff",
        "eff0ff",
        "eeefff",
        "eceeff",
        "eaedff",
        "e9ecff",
        "e7eaff",
        "e5e9ff",
        "e4e9ff",
        "e3e8ff",
        "e1e7ff",
        "e0e6ff",
        "dfe5ff",
        "dde4ff",
        "dce3ff",
        "dbe2ff",
        "dae2ff",
        "d9e1ff",
    ]
]


def normalize_kelvin(kelvin: int) -> int:
    """Clamp and round to the 100 K grid the lamp knows."""
    return (max(KELVIN_MIN, min(KELVIN_MAX, kelvin)) + 50) // 100 * 100


def kelvin_to_rgb(kelvin: int) -> Rgb:
    return _KELVIN_RGB[(normalize_kelvin(kelvin) - KELVIN_MIN) // 100]


def rgb_to_kelvin(rgb: Rgb) -> int | None:
    """The Kelvin value that renders as this tone; None for any other colour."""
    return KELVIN_MIN + 100 * _KELVIN_RGB.index(rgb) if rgb in _KELVIN_RGB else None


# --- v1 encryption: one AES-ECB block, then RC4 over the last four bytes ---------------------------------------------

HANDSHAKE_KEY = b"MakingLifeSmarte"
HANDSHAKE_MAGIC = 0xE7
HANDSHAKE_SESSION_KEY = 1
HANDSHAKE_CONFIRM = 2


def _rc4(key: bytes, data: bytes) -> bytes:
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) % 256
        box[i], box[j] = box[j], box[i]
    out = bytearray()
    j = 0
    for i, byte in enumerate(data, 1):
        j = (j + box[i]) % 256
        box[i], box[j] = box[j], box[i]
        out.append(byte ^ box[(box[i] + box[j]) % 256])
    return bytes(out)


def _aes(key: bytes) -> Cipher[modes.ECB]:
    return Cipher(algorithms.AES(key), modes.ECB())


def encrypt(key: bytes, data: bytes) -> bytes:
    return _aes(key).encryptor().update(data[:16]) + _rc4(key, data[16:])


def decrypt(key: bytes, data: bytes) -> bytes:
    return _aes(key).decryptor().update(data[:16]) + _rc4(key, data[16:])


def encryption_version(marker: bytes) -> int:
    """The session encryption characteristic 2b12 declares; 0 is plain text."""
    return marker[1] if len(marker) >= 2 and marker[0] in (1, 2) else 0
