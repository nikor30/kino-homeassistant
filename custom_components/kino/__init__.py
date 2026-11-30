"""Kino: the screens of a Kino media hub as media players, and its catalogues in small pages for remotes."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .browse import LISTS
from .const import DOMAIN
from .hub import KinoConfigEntry, KinoHub

PLATFORMS: list[Platform] = [Platform.MEDIA_PLAYER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
BROWSE = vol.Schema({vol.Required("list"): vol.In(LISTS), vol.Optional("query", default=""): cv.string,
                     vol.Optional("offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
                     vol.Optional("limit", default=7): vol.All(vol.Coerce(int), vol.Range(min=1, max=20))})
INFO = vol.Schema({vol.Required("item"): cv.string})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """The services answer from the first hub that is set up (a household has one)."""
    def hub() -> KinoHub:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("no Kino hub is set up")
        return entries[0].runtime_data

    async def browse(call: ServiceCall) -> ServiceResponse:
        return await hub().browse(call.data["list"], call.data["query"], call.data["offset"], call.data["limit"])

    async def info(call: ServiceCall) -> ServiceResponse:
        return await hub().info(call.data["item"])

    hass.services.async_register(DOMAIN, "browse", browse, BROWSE, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, "info", info, INFO, supports_response=SupportsResponse.ONLY)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KinoConfigEntry) -> bool:
    """Connect to one hub."""
    hub = KinoHub(hass, entry)
    await hub.async_config_entry_first_refresh()
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, hub.listen(), "kino event stream")
    entry.async_create_background_task(hass, _pair(hub), "kino pairing")
    return True


async def _pair(hub: KinoHub) -> None:
    try:
        await hub.pair()
    except HomeAssistantError:
        pass        # the hub may be down at start; the first browse call introduces Home Assistant again


async def async_unload_entry(hass: HomeAssistant, entry: KinoConfigEntry) -> bool:
    """Disconnect; the event stream task ends with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
