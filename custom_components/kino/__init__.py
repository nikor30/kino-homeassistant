"""Kino: the screens of a Kino media hub as media players."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .hub import KinoConfigEntry, KinoHub

PLATFORMS: list[Platform] = [Platform.MEDIA_PLAYER]


async def async_setup_entry(hass: HomeAssistant, entry: KinoConfigEntry) -> bool:
    """Connect to one hub."""
    hub = KinoHub(hass, entry)
    await hub.async_config_entry_first_refresh()
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, hub.listen(), "kino event stream")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KinoConfigEntry) -> bool:
    """Disconnect; the event stream task ends with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
