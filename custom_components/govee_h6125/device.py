"""One H6125 over Bluetooth: connection, command queue, status polling."""

import asyncio
import logging
import os
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from . import protocol as p
from .scenes import Scene

_LOGGER = logging.getLogger(__name__)

COMMAND_TIMEOUT = 3.0
QUERY_TIMEOUT = 2.0
UPLOAD_TIMEOUT = 6.0
HEARTBEAT = 2.0  # the lamp drops a silent connection, so power is asked this often
STATE_INTERVAL = 15.0
SEGMENT_INTERVAL = 60.0
MAX_MISSES = 5
RETRY_MIN = 5.0
RETRY_MAX = 60.0
DIY_SLOT = 1
_TRACE_LENGTH = 200

type _Key = tuple[int, ...]


class GoveeError(Exception):
    """The lamp could not be reached or refused a command."""


@dataclass
class Segment:
    """Brightness relative to the strip, and colour."""

    brightness: int
    rgb: p.Rgb

    @property
    def lit(self) -> bool:
        return self.brightness > 0 and self.rgb != p.BLACK


@dataclass
class State:
    """What the lamp last reported or acknowledged."""

    on: bool = False
    brightness: int = 100
    mode: int = p.MODE_STATIC
    effect_code: int | None = None  # scene, DIY or music code, depending on the mode
    rgb: p.Rgb = (255, 255, 255)
    kelvin: int | None = None
    gradual: bool | None = None
    segments: list[Segment | None] = field(default_factory=lambda: [None] * p.SEGMENT_COUNT)

    @property
    def all_dark(self) -> bool:
        """Whether every segment was switched off by itself; an effect lights them regardless."""
        return self.mode == p.MODE_STATIC and self.segments_dark

    @property
    def segments_dark(self) -> bool:
        return all(segment is not None and not segment.lit for segment in self.segments)


class GoveeH6125:
    """Serialises everything sent to the lamp and keeps its state current."""

    def __init__(self, get_ble_device: Callable[[], BLEDevice | None], address: str, name: str, lights: int) -> None:
        self._get_ble_device = get_ble_device
        self.address = address
        self.name = name
        self.lights = lights
        self.state = State()
        self.firmware: str | None = None
        self.hardware: str | None = None
        self.encryption = 0
        self.music_sensitivity = 99
        self.enabled = True
        self.trace: deque[tuple[float, str, str]] = deque(maxlen=_TRACE_LENGTH)
        self._client: BleakClient | None = None
        self._ready = False
        self._session_key: bytes | None = None
        self._lock = asyncio.Lock()
        self._pending: dict[_Key, asyncio.Future[bytes]] = {}
        self._listeners: set[Callable[[], None]] = set()
        self._wake = asyncio.Event()
        self._misses = 0
        self._last_attempt = 0.0
        self._next_state = self._next_segments = 0.0
        self._upload_kind = 0
        self._last_music: tuple[int, bool, p.Rgb | None] | None = None
        self._colors: list[p.Rgb | None] = [None] * p.SEGMENT_COUNT  # last visible ones; dark segments are black

    # --- observers ---------------------------------------------------------------------------------------------------

    @property
    def available(self) -> bool:
        return self._ready

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "firmware": self.firmware,
            "hardware": self.hardware,
            "encryption": self.encryption,
            "available": self.available,
            "state": asdict(self.state),
            "trace": [list(entry) for entry in self.trace],
        }

    # --- connection --------------------------------------------------------------------------------------------------

    async def connect(self) -> None:
        """Connect and read everything once."""
        async with self._lock:
            await self._connect()
        self._notify()

    async def run(self) -> None:
        """Keep the link up and the state fresh until cancelled."""
        retry = RETRY_MIN
        while True:
            delay = HEARTBEAT
            if self.enabled:
                try:
                    await self._poll()
                    retry = RETRY_MIN
                except GoveeError as err:
                    _LOGGER.debug("%s: %s; next try in %.0f s", self.name, err, retry)
                    delay, retry = retry, min(RETRY_MAX, retry * 2)
            self._wake.clear()
            try:
                async with asyncio.timeout(delay if self.enabled else None):
                    await self._wake.wait()
            except TimeoutError:
                pass

    def advertisement_seen(self) -> None:
        """The lamp is in range and free: do not sit out the retry delay."""
        if self.enabled and not self._ready and time.monotonic() - self._last_attempt > RETRY_MIN:
            self._wake.set()

    async def set_enabled(self, enabled: bool) -> None:
        """Release the lamp, which accepts one connection, so that the Govee app can use it."""
        self.enabled = enabled
        if not enabled:
            await self.disconnect()
        self._wake.set()
        self._notify()

    async def disconnect(self) -> None:
        async with self._lock:
            await self._drop()

    async def _connect(self) -> None:
        if self._ready:
            return
        if not self.enabled:
            raise GoveeError("the Bluetooth connection is switched off")
        if (ble_device := self._get_ble_device()) is None:
            raise GoveeError("the lamp is out of range or connected to another app")
        self._last_attempt = time.monotonic()
        try:
            self._client = client = await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                self.name,
                self._disconnected,
                ble_device_callback=lambda: self._get_ble_device() or ble_device,
            )
            marker = b""
            if client.services.get_characteristic(p.ENCRYPTION_UUID) is not None:
                marker = bytes(await client.read_gatt_char(p.ENCRYPTION_UUID))
            self._session_key = None
            self.encryption = p.encryption_version(marker)
            await client.start_notify(p.NOTIFY_UUID, self._received)
            if self.encryption == 1:
                await self._handshake()
            elif self.encryption:
                raise GoveeError(f"the lamp uses encryption version {self.encryption}, which is not supported")
            self._misses = 0
            await self._read_all()
        except (BleakError, TimeoutError, GoveeError) as err:
            await self._drop()
            raise err if isinstance(err, GoveeError) else GoveeError(f"cannot connect: {err}") from err
        except BaseException:
            await self._drop()
            raise
        self._ready = True

    async def _handshake(self) -> None:
        """Ask for a session key, then confirm it; both steps use the vendor's fixed key."""
        key = b""
        for step in (p.HANDSHAKE_SESSION_KEY, p.HANDSHAKE_CONFIRM):
            request = p.frame(bytes([p.HANDSHAKE_MAGIC, step]) + os.urandom(17))
            pending = self._expect((p.HANDSHAKE_MAGIC, step))
            await self._write_raw(p.encrypt(p.HANDSHAKE_KEY, request))
            reply = await self._answer((p.HANDSHAKE_MAGIC, step), pending, COMMAND_TIMEOUT)
            if reply is None:
                raise GoveeError("the lamp did not answer the encryption handshake")
            if step == p.HANDSHAKE_SESSION_KEY:
                key = reply[2:18]
        self._session_key = key

    async def _drop(self) -> None:
        client, self._client = self._client, None
        self._session_key = None
        self._set_unready()
        if client is not None:
            try:
                await client.disconnect()
            except (BleakError, TimeoutError) as err:
                _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    def _set_unready(self) -> None:
        was_ready, self._ready = self._ready, False
        for pending in self._pending.values():
            pending.cancel()
        self._pending.clear()
        if was_ready:
            self._notify()

    def _disconnected(self, client: BleakClient) -> None:
        if client is self._client:
            self._client = None
            self._session_key = None
            self._set_unready()

    # --- frames ------------------------------------------------------------------------------------------------------

    def _expect(self, key: _Key) -> asyncio.Future[bytes]:
        self._pending[key] = pending = asyncio.get_running_loop().create_future()
        return pending

    async def _answer(self, key: _Key, pending: asyncio.Future[bytes], timeout: float) -> bytes | None:
        try:
            await asyncio.wait((pending,), timeout=timeout)
        finally:
            if self._pending.get(key) is pending:
                del self._pending[key]
        if pending.cancelled():
            raise GoveeError("the connection was lost")
        return pending.result() if pending.done() else None

    async def _write_raw(self, data: bytes) -> None:
        if self._client is None:
            raise GoveeError("the connection was lost")
        try:
            await self._client.write_gatt_char(p.WRITE_UUID, data, response=False)
        except (BleakError, TimeoutError) as err:
            raise GoveeError(f"cannot write: {err}") from err

    async def _write(self, data: bytes) -> None:
        self.trace.append((time.time(), "tx", data.hex()))
        await self._write_raw(p.encrypt(self._session_key, data) if self._session_key else data)

    def _received(self, _characteristic: Any, raw: bytearray) -> None:
        data = bytes(raw)
        if len(data) != p.FRAME_SIZE:
            return
        if self.encryption == 1:
            handshake = p.decrypt(p.HANDSHAKE_KEY, data)
            if handshake[0] == p.HANDSHAKE_MAGIC and handshake[1] in (p.HANDSHAKE_SESSION_KEY, p.HANDSHAKE_CONFIRM):
                self._resolve((p.HANDSHAKE_MAGIC, handshake[1]), handshake)
                return
            if self._session_key is None:
                return
            data = p.decrypt(self._session_key, data)
        self.trace.append((time.time(), "rx", data.hex()))
        if not p.is_valid(data):
            return
        match data[0]:
            case p.QUERY:
                self._apply(data)
                key = (p.QUERY, data[1], data[2]) if data[1] == p.OP_SEGMENTS else (p.QUERY, data[1])
                self._resolve(key, data)
            case p.COMMAND | p.UPLOAD:
                self._resolve((data[0], data[1]), data)
            case p.REPORT:  # changed by its button or remote
                self._next_state = 0.0
                self._wake.set()

    def _resolve(self, key: _Key, data: bytes) -> None:
        if (pending := self._pending.pop(key, None)) is not None and not pending.done():
            pending.set_result(data)

    def _apply(self, data: bytes) -> None:
        state = self.state
        match data[1]:
            case p.OP_POWER:
                state.on = data[2] == 1
            case p.OP_BRIGHTNESS:
                state.brightness = max(1, min(100, data[2]))
            case p.OP_MODE:
                state.mode = data[2]
                if data[2] in (p.MODE_SCENE, p.MODE_DIY):
                    state.effect_code = int.from_bytes(data[3:5], "little")
                elif data[2] == p.MODE_MUSIC:
                    state.effect_code = data[3]
                else:
                    state.effect_code = None
            case p.OP_FIRMWARE:
                self.firmware = _text(data[2:-1])
            case p.OP_HARDWARE:
                self.hardware = _text(data[3:-1])
            case p.OP_GRADUAL:
                state.gradual = data[2] == 1
            case p.OP_SEGMENTS if 1 <= data[2] <= p.SEGMENT_PAGES:
                first = (data[2] - 1) * p.SEGMENTS_PER_PAGE
                for n in range(p.SEGMENTS_PER_PAGE):
                    level, *rgb = data[3 + 4 * n : 7 + 4 * n]
                    self._set_segment(first + n, min(100, level), (rgb[0], rgb[1], rgb[2]))
                if state.mode == p.MODE_STATIC and data[2] == p.SEGMENT_PAGES:
                    self._derive_color()

    def _set_segment(self, index: int, brightness: int, rgb: p.Rgb) -> None:
        self.state.segments[index] = Segment(brightness, rgb)
        if rgb != p.BLACK:
            self._colors[index] = rgb

    def _derive_color(self) -> None:
        """The strip has one colour when all its segments agree; otherwise keep the last one."""
        colors = {segment.rgb for segment in self.state.segments if segment is not None}
        if len(colors) == 1 and (rgb := colors.pop()) != p.BLACK:
            self.state.rgb, self.state.kelvin = rgb, p.rgb_to_kelvin(rgb)

    async def _query(self, domain: int, argument: int = 0) -> bool:
        key = (p.QUERY, domain, argument) if domain == p.OP_SEGMENTS else (p.QUERY, domain)
        pending = self._expect(key)
        await self._write(p.query(domain, argument))
        if await self._answer(key, pending, QUERY_TIMEOUT) is not None:
            self._misses = 0
            return True
        self._misses += 1
        if self._misses >= MAX_MISSES:
            raise GoveeError("the lamp stopped answering")
        return False

    async def _read_segments(self) -> None:
        for page in range(1, p.SEGMENT_PAGES + 1):
            await self._query(p.OP_SEGMENTS, page)
        self._next_segments = time.monotonic() + SEGMENT_INTERVAL

    async def _read_state(self) -> None:
        await self._query(p.OP_BRIGHTNESS)
        await self._query(p.OP_MODE, 1)
        self._next_state = time.monotonic() + STATE_INTERVAL

    async def _read_all(self) -> None:
        if not await self._query(p.OP_POWER) and not await self._query(p.OP_POWER):
            raise GoveeError("the lamp does not answer; is device security switched off in the Govee app?")
        await self._query(p.OP_FIRMWARE)
        await self._query(p.OP_HARDWARE, 3)
        await self._read_state()
        await self._query(p.OP_GRADUAL)
        await self._read_segments()

    async def _poll(self) -> None:
        async with self._lock:
            if not self._ready:
                await self._connect()
            else:
                try:
                    now = time.monotonic()
                    await self._query(p.OP_POWER)
                    if now >= self._next_state:
                        await self._read_state()
                    if now >= self._next_segments and self.state.mode == p.MODE_STATIC:
                        await self._read_segments()
                except GoveeError:
                    await self._drop()
                    raise
        self._notify()

    # --- commands ----------------------------------------------------------------------------------------------------

    async def send(self, frames: Iterable[bytes]) -> None:
        """Write frames in order. Each command, and the last frame of each upload, must be acknowledged."""
        async with self._lock:
            await self._connect()
            try:
                for data in frames:
                    await self._send_one(data)
                    self._acknowledged(data)
            finally:
                self._next_state = 0.0
        self._notify()

    async def _send_one(self, data: bytes) -> None:
        if data[0] == p.UPLOAD:
            if data[1] != 0xFF:
                self._upload_kind = data[4] if data[1] == 0 else self._upload_kind
                await self._write(data)
                return
            key, timeout = (p.UPLOAD, self._upload_kind), UPLOAD_TIMEOUT
        else:
            key, timeout = (data[0], data[1]), COMMAND_TIMEOUT
        pending = self._expect(key)
        await self._write(data)
        reply = await self._answer(key, pending, timeout)
        if reply is None:
            raise GoveeError("the lamp did not confirm the command")
        # Music uploads repeat a mode byte before the status.
        status = reply[3] if key == (p.UPLOAD, p.UPLOAD_MUSIC) else reply[2]
        if data[0] != p.QUERY and status != 0:
            raise GoveeError("the lamp refused the command")

    def _acknowledged(self, data: bytes) -> None:
        """Take over what an acknowledged command changed, ahead of the next poll."""
        if data[0] != p.COMMAND:
            return
        state = self.state
        match data[1]:
            case p.OP_POWER:
                state.on = data[2] == 1
            case p.OP_BRIGHTNESS:
                state.brightness = max(1, data[2])
            case p.OP_GRADUAL:
                state.gradual = data[2] == 1
            case p.OP_MODE:
                state.mode = data[2]
                state.effect_code = None
                if data[2] in (p.MODE_SCENE, p.MODE_DIY):
                    state.effect_code = int.from_bytes(data[3:5], "little")
                elif data[2] == p.MODE_MUSIC:
                    state.effect_code = data[3]
                elif data[3] == 1:
                    self._static_color(data)
                else:
                    self._static_brightness(data)

    def _static_color(self, data: bytes) -> None:
        kelvin = int.from_bytes(data[7:9]) or None
        raw = data[9:12] if kelvin else data[4:7]
        rgb = (raw[0], raw[1], raw[2])
        mask = int.from_bytes(data[12:14], "little")
        for index, segment in enumerate(self.state.segments):
            if mask >> index & 1:
                self._set_segment(index, segment.brightness if segment else 100, rgb)
        if mask == p.ALL_SEGMENTS and rgb != p.BLACK:
            self.state.rgb, self.state.kelvin = rgb, kelvin

    def _static_brightness(self, data: bytes) -> None:
        mask = int.from_bytes(data[5:7], "little")
        for index, segment in enumerate(self.state.segments):
            if mask >> index & 1:
                self.state.segments[index] = Segment(data[4], segment.rgb if segment else self.state.rgb)

    def _power_on(self) -> list[bytes]:
        return [] if self.state.on else [p.power(True)]

    async def turn_on(
        self,
        *,
        brightness: int | None = None,
        rgb: p.Rgb | None = None,
        kelvin: int | None = None,
    ) -> None:
        """Switch on, changing only what is given; a colour ends any running effect."""
        frames = [p.power(True)]
        if brightness is not None:
            frames.append(p.brightness(max(1, brightness)))
        if rgb is not None:
            frames.append(p.color(rgb))
        elif kelvin is not None:
            frames.append(p.color_temperature(kelvin))
        colored = rgb is not None or kelvin is not None
        if self.state.all_dark or (colored and self.state.segments_dark):
            if not colored:
                frames += self._restore_colors()
            frames.append(p.segment_brightness(100, p.ALL_SEGMENTS))
        await self.send(frames)

    def _restore_colors(self) -> list[bytes]:
        colors = [color or self.state.rgb for color in self._colors]
        if self.state.kelvin and set(colors) == {self.state.rgb}:
            return [p.color_temperature(self.state.kelvin)]
        return _color_frames(colors)

    async def turn_off(self) -> None:
        await self.send([p.power(False)])

    async def static(self) -> None:
        """End an effect and go back to the last colour."""
        if self.state.kelvin:
            await self.turn_on(kelvin=self.state.kelvin)
        else:
            await self.turn_on(rgb=self.state.rgb)

    async def play_scene(self, scene: Scene) -> None:
        upload = p.upload(scene.kind, scene.param) if scene.param else []
        await self.send([*self._power_on(), *upload, p.scene(scene.code)])

    async def play_music(
        self, mode: int, sensitivity: int | None = None, calm: bool = False, rgb: p.Rgb | None = None
    ) -> None:
        if sensitivity is not None:
            self.music_sensitivity = sensitivity
        self._last_music = (mode, calm, rgb)
        await self.send(
            [
                *self._power_on(),
                *p.music_upload(mode, self.lights),
                p.music(mode, self.music_sensitivity, calm, rgb),
            ]
        )

    async def set_music_sensitivity(self, value: int) -> None:
        self.music_sensitivity = value
        if self.state.mode == p.MODE_MUSIC and self.state.effect_code in p.MUSIC_NAMES:
            code, calm, rgb = self.state.effect_code, False, None
            if self._last_music is not None and self._last_music[0] == code:
                _, calm, rgb = self._last_music
            await self.send([p.music(code, value, calm, rgb)])
        self._notify()

    async def play_diy(self, effect: str, speed: int, colors: Sequence[p.Rgb]) -> None:
        await self.send([*self._power_on(), *p.diy_upload(effect, speed, colors), p.diy(DIY_SLOT)])

    async def set_segment(self, index: int, *, brightness: int | None = None, rgb: p.Rgb | None = None) -> None:
        """Light one zero-based segment. On a dark strip only this segment lights up."""
        mask = 1 << index

        def frames() -> Iterable[bytes]:
            # Runs while the connection is locked: segments switched together must see each other's changes.
            current = self.state.segments[index]
            color, level = rgb, brightness
            if color is None and current is not None and current.rgb == p.BLACK:
                color = self._colors[index] or self.state.rgb
            if level is None:
                level = current.brightness if current is not None and current.brightness else 100
            if not self.state.on:
                yield p.power(True)
                yield p.color(p.BLACK, p.ALL_SEGMENTS ^ mask)
            if color is not None:
                yield p.color(color, mask)
            yield p.segment_brightness(level, mask)

        await self.send(frames())

    async def turn_off_segment(self, index: int) -> None:
        """Paint one segment black: at 0 % brightness its LEDs still glow. The last one switches the strip off."""

        def frames() -> Iterable[bytes]:
            yield p.color(p.BLACK, 1 << index)
            if self.state.all_dark:
                yield p.power(False)

        await self.send(frames())

    async def set_segments(self, colors: Sequence[p.Rgb], brightness: int | None = None) -> None:
        """Give every segment its colour, with one command per different colour."""
        if len(colors) != p.SEGMENT_COUNT:
            raise ValueError(f"needs {p.SEGMENT_COUNT} colours")
        frames = self._power_on()
        if brightness is not None:
            frames.append(p.brightness(max(1, brightness)))
        frames += _color_frames(colors)
        frames.append(p.segment_brightness(100, p.ALL_SEGMENTS))
        await self.send(frames)

    async def set_gradual(self, on: bool) -> None:
        await self.send([p.gradual(on)])


def _color_frames(colors: Sequence[p.Rgb]) -> list[bytes]:
    """One command per different colour."""
    return [
        p.color(rgb, p.segment_mask(n for n, other in enumerate(colors) if other == rgb))
        for rgb in dict.fromkeys(colors)
    ]


def _text(data: bytes) -> str | None:
    return data.split(b"\0")[0].decode("ascii", "ignore").strip() or None
