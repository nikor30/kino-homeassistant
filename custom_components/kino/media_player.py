"""One media player per Kino device: what plays there, play an item, stop."""

from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .hub import KinoConfigEntry, KinoHub

STATES = {
    "off": MediaPlayerState.OFF,
    "idle": MediaPlayerState.IDLE,
    "opening": MediaPlayerState.BUFFERING,
    "playing": MediaPlayerState.PLAYING,
    "failed": MediaPlayerState.IDLE,
}
KINDS = {"movie": MediaType.MOVIE, "series": MediaType.TVSHOW, "channel": MediaType.CHANNEL}


async def async_setup_entry(hass: HomeAssistant, entry: KinoConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add a player per device, now and whenever the hub reports a new one."""
    hub = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [i for i in (hub.data or {}) if i not in known]
        known.update(new)
        if new:
            async_add_entities(KinoPlayer(hub, i) for i in new)

    add_new()
    entry.async_on_unload(hub.async_add_listener(add_new))


class KinoPlayer(CoordinatorEntity[KinoHub], MediaPlayerEntity):
    """A screen with the Kino app."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = MediaPlayerEntityFeature.PLAY_MEDIA | MediaPlayerEntityFeature.STOP

    def __init__(self, hub: KinoHub, device_id: str) -> None:
        super().__init__(hub)
        self.device_id = device_id
        d = hub.data[device_id]
        self._attr_unique_id = f"kino_{device_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=d.get("name") or f"Kino {device_id}",
            manufacturer="Kino",
            model=d.get("model") or d.get("platform"),
            # no suggested_area: hub rooms ("Cinema") would create areas next to Home Assistant's own
        )

    @property
    def device(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self.device_id, {})

    @property
    def available(self) -> bool:
        return super().available and bool(self.device)

    @property
    def state(self) -> MediaPlayerState:
        return STATES.get(self.device.get("state", "off"), MediaPlayerState.IDLE)

    @property
    def media_title(self) -> str | None:
        return self.device.get("title") or None

    @property
    def media_content_id(self) -> str | None:
        return self.device.get("item") or None

    @property
    def media_content_type(self) -> MediaType | None:
        item = self.device.get("item")
        return KINDS.get(self.coordinator.kinds.get(item, ""), MediaType.CHANNEL) if item else None

    @property
    def media_image_url(self) -> str | None:
        """A film's or series' poster (the hub's 300x450 JPEG, found at TMDB when the source has none), a channel's
        logo. Home Assistant proxies it."""
        item = self.device.get("item")
        if not item:
            return None
        if self.coordinator.kinds.get(item) in ("movie", "series"):
            return f"{self.coordinator.url}/api/v1/poster/{item}.jpg"
        return f"{self.coordinator.url}/api/v1/logo/{item}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.device
        attrs = {"room": d.get("room") or None, "online": d.get("online"), "resolution": d.get("resolution") or None,
                 "profile": d.get("profile"), "pending_commands": d.get("pending", 0)}
        if d.get("state") == "failed":
            attrs["error"] = d.get("message") or "failed"
        return attrs

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        """Play a catalogue item by its id (see the hub's /api/v1/search)."""
        await self.coordinator.command(self.device_id, {"op": "play", "item": media_id})

    async def async_media_stop(self) -> None:
        await self.coordinator.command(self.device_id, {"op": "stop"})
