"""A fake H6125 behind bleak's client interface."""

from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bleak.backends.device import BLEDevice

from custom_components.govee_h6125 import protocol as p

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "ihoment_H6125_EEFF"
SESSION_KEY = bytes(range(0x10, 0x20))


class FakeLamp:
    """Answers like a hardware 3.x controller, and records what it is sent."""

    def __init__(self) -> None:
        self.marker: bytes | None = None
        self.sent: list[bytes] = []
        self.silent: set[tuple[int, int]] = set()
        self.refuse: set[tuple[int, int]] = set()
        self.on = True
        self.brightness = 40
        self.mode = bytes([p.MODE_STATIC, 1, 0, 0])
        self.gradual = 0
        self.segments = [[100, 255, 0, 0] for _ in range(p.SEGMENT_COUNT)]
        self.uploaded = bytearray()
        self.uploads: list[bytes] = []
        self.connected = False
        self.on_disconnect: Callable | None = None
        self._notify: Callable | None = None
        self._encrypted = False

    @property
    def services(self) -> SimpleNamespace:
        return SimpleNamespace(
            get_characteristic=lambda uuid: object() if uuid != p.ENCRYPTION_UUID or self.marker is not None else None
        )

    async def read_gatt_char(self, _uuid: str) -> bytearray:
        return bytearray(self.marker or b"")

    async def start_notify(self, uuid: str, callback: Callable) -> None:
        assert uuid == p.NOTIFY_UUID
        self._notify = callback

    async def disconnect(self) -> None:
        self.drop()

    def drop(self) -> None:
        if self.connected:
            self.connected = self._encrypted = False
            assert self.on_disconnect is not None
            self.on_disconnect(self)

    def reply(self, *data: int) -> None:
        raw = p.frame(bytes(data))
        assert self._notify is not None
        self._notify(None, bytearray(p.encrypt(SESSION_KEY, raw) if self._encrypted else raw))

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool) -> None:
        assert uuid == p.WRITE_UUID and not response and self.connected and len(data) == p.FRAME_SIZE
        if self.marker is not None and self.marker[1] == 1:
            request = p.decrypt(p.HANDSHAKE_KEY, data)
            if request[0] == p.HANDSHAKE_MAGIC and p.is_valid(request):
                body = SESSION_KEY if request[1] == 1 else bytes(16)
                assert self._notify is not None
                self._notify(None, bytearray(p.encrypt(p.HANDSHAKE_KEY, p.frame(request[:2] + body))))
                self._encrypted = request[1] == 2
                return
            assert self._encrypted
            data = p.decrypt(SESSION_KEY, data)
        assert p.is_valid(data)
        self.sent.append(data)
        self._handle(data)

    def _handle(self, data: bytes) -> None:
        key = (data[0], data[1])
        if key in self.silent:
            return
        if data[0] == p.QUERY:
            self._query(data)
        elif data[0] == p.UPLOAD:
            if data[1] == 0:
                self.uploaded.clear()
            self.uploaded += data[2:-1]
            if data[1] == 0xFF:
                kind = self.uploaded[2]
                self.uploads.append(bytes(self.uploaded))
                status = int((p.UPLOAD, kind) in self.refuse)
                self.reply(p.UPLOAD, kind, *((self.uploaded[3],) if kind == p.UPLOAD_MUSIC else ()), status)
        elif key in self.refuse:
            self.reply(*key, 1)
        else:
            self._command(data)
            self.reply(*key, 0)

    def _query(self, data: bytes) -> None:
        match data[1]:
            case p.OP_POWER:
                self.reply(p.QUERY, data[1], self.on)
            case p.OP_BRIGHTNESS:
                self.reply(p.QUERY, data[1], self.brightness)
            case p.OP_MODE:
                self.reply(p.QUERY, data[1], *self.mode)
            case p.OP_FIRMWARE:
                self.reply(p.QUERY, data[1], *b"3.04.37")
            case p.OP_HARDWARE:
                self.reply(p.QUERY, data[1], 3, *b"3.01.10")
            case p.OP_GRADUAL:
                self.reply(p.QUERY, data[1], self.gradual)
            case p.OP_SEGMENTS:
                first = (data[2] - 1) * 3
                self.reply(
                    p.QUERY, data[1], data[2], *(value for part in self.segments[first : first + 3] for value in part)
                )

    def _command(self, data: bytes) -> None:
        match data[1]:
            case p.OP_POWER:
                self.on = bool(data[2])
            case p.OP_BRIGHTNESS:
                self.brightness = data[2]
            case p.OP_GRADUAL:
                self.gradual = data[2]
            case p.OP_MODE:
                self.mode = data[2:6]
                if data[2] == p.MODE_STATIC:
                    self._static(data)

    def _static(self, data: bytes) -> None:
        colour = data[3] == 1
        mask = int.from_bytes(data[12:14] if colour else data[5:7], "little")
        rgb = data[9:12] if any(data[7:9]) else data[4:7]
        for index, segment in enumerate(self.segments):
            if mask >> index & 1:
                if colour:
                    segment[1:] = rgb
                else:
                    segment[0] = data[4]

    def commands(self) -> list[bytes]:
        """Sent commands without checksum and padding, uploads and queries left out."""
        return [data[:-1].rstrip(b"\0") for data in self.sent if data[0] == p.COMMAND]


@pytest.fixture
def lamp():
    """A lamp that every connection attempt reaches."""
    fake = FakeLamp()

    async def connect(_cls, _device, _name, disconnected, **_kwargs):
        fake.connected = True
        fake.on_disconnect = disconnected
        return fake

    with patch("custom_components.govee_h6125.device.establish_connection", connect):
        yield fake


@pytest.fixture
def ble_device() -> BLEDevice:
    return BLEDevice(ADDRESS, NAME, {})


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components."""
