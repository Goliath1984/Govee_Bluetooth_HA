"""Downloadable diagnostics, with the last frames in both directions but without the address."""

from typing import Any

from homeassistant.core import HomeAssistant

from . import GoveeConfigEntry


async def async_get_config_entry_diagnostics(_hass: HomeAssistant, entry: GoveeConfigEntry) -> dict[str, Any]:
    return {"options": dict(entry.options), **entry.runtime_data.diagnostics()}
