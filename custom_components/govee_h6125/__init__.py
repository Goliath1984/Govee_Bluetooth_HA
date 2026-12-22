"""Govee H6125 LED strips over Bluetooth."""

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_LIGHTS, DEFAULT_LIGHTS
from .device import GoveeError, GoveeH6125
from .scenes import load_scenes

PLATFORMS = [Platform.LIGHT, Platform.NUMBER, Platform.SWITCH]

type GoveeConfigEntry = ConfigEntry[GoveeH6125]


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> bool:
    """Connect once, then keep the link up in the background."""
    await hass.async_add_executor_job(load_scenes)
    address: str = entry.data[CONF_ADDRESS]
    device = GoveeH6125(
        lambda: bluetooth.async_ble_device_from_address(hass, address, connectable=True),
        address,
        entry.title,
        entry.options.get(CONF_LIGHTS, DEFAULT_LIGHTS),
    )
    try:
        await device.connect()
    except GoveeError as err:
        raise ConfigEntryNotReady(f"{entry.title}: {err}") from err
    entry.runtime_data = device

    @callback
    def _seen(_info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        device.advertisement_seen()

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _seen,
            BluetoothCallbackMatcher({ADDRESS: address}),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )
    entry.async_on_unload(entry.add_update_listener(_options_changed))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, device.run(), f"govee_h6125 {address}")
    return True


async def _options_changed(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> bool:
    """Release the lamp."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.set_enabled(False)
    return unloaded
