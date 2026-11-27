"""Talks to a Kino hub: device list over HTTP, changes over the event WebSocket, commands over HTTP."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=10)

type KinoConfigEntry = ConfigEntry[KinoHub]


class InvalidAuth(Exception):
    """The hub refused the token."""


class CannotConnect(Exception):
    """The hub did not answer."""


async def fetch_devices(session: aiohttp.ClientSession, url: str, token: str) -> list[dict[str, Any]]:
    """GET /api/v1/devices; raises InvalidAuth or CannotConnect."""
    try:
        async with session.get(f"{url}/api/v1/devices", headers={"Authorization": f"Bearer {token}"},
                               timeout=TIMEOUT) as resp:
            if resp.status in (401, 403):
                raise InvalidAuth
            resp.raise_for_status()
            data = await resp.json()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect(str(err)) from err
    # The hub answers {"devices": [...]}; accept a bare list as well.
    devices = data.get("devices") if isinstance(data, dict) else data
    if not isinstance(devices, list):
        raise CannotConnect("unexpected answer from the hub")
    return devices


class KinoHub(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Devices of one hub by id. Pushed by the hub; a refresh every five minutes catches anything missed."""

    def __init__(self, hass: HomeAssistant, entry: KinoConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(minutes=5))
        self.url: str = entry.data[CONF_URL].rstrip("/")
        self.token: str = entry.data[CONF_TOKEN]
        self.session = async_get_clientsession(hass)
        # item id -> "channel", "movie" or "series"; the device list does not say, the hub's search does
        self.kinds: dict[str, str] = {}

    def _learn(self, data: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Look up the kind of every item not seen before, once, in the background."""
        for d in data.values():
            item = d.get("item")
            if item and item not in self.kinds:
                self.kinds[item] = ""
                self.config_entry.async_create_background_task(
                    self.hass, self._lookup(item, d.get("title") or ""), "kino item kind")
        return data

    async def _lookup(self, item: str, title: str) -> None:
        try:
            async with self.session.get(f"{self.url}/api/v1/search", params={"q": title, "limit": 50},
                                        headers={"Authorization": f"Bearer {self.token}"}, timeout=TIMEOUT) as resp:
                resp.raise_for_status()
                found = await resp.json()
        except (aiohttp.ClientError, TimeoutError):
            del self.kinds[item]  # try again with the next update
            return
        items = found.get("items", []) if isinstance(found, dict) else found
        self.kinds[item] = next((i.get("kind") for i in items if str(i.get("id")) == item and i.get("kind")), "channel")
        self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            return self._learn({str(d["id"]): d for d in await fetch_devices(self.session, self.url, self.token)})
        except InvalidAuth as err:
            raise UpdateFailed("the hub refused the token") from err
        except CannotConnect as err:
            raise UpdateFailed(f"hub not reachable: {err}") from err

    async def command(self, device_id: str, body: dict[str, str]) -> None:
        """POST a command; a device that is off gets it when its app starts."""
        async with self.session.post(f"{self.url}/api/v1/devices/{device_id}/command", json=body,
                                     headers={"Authorization": f"Bearer {self.token}"}, timeout=TIMEOUT) as resp:
            resp.raise_for_status()

    async def listen(self) -> None:
        """Follow the event stream for as long as the entry is loaded; reconnect with backoff."""
        ws_url = self.url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/api/v1/events"
        delay = 1
        while True:
            try:
                async with self.session.ws_connect(ws_url, params={"token": self.token}, heartbeat=60) as ws:
                    delay = 1
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            self.handle(msg.json())
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Kino event stream: %s", err)
            self.async_set_update_error(UpdateFailed("event stream closed"))
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    def handle(self, msg: dict[str, Any]) -> None:
        """Apply one event: the full list on connect, then one device per change."""
        if msg.get("type") == "devices":
            self.async_set_updated_data(self._learn({str(d["id"]): d for d in msg["devices"]}))
        elif msg.get("type") == "device":
            d = msg["device"]
            self.async_set_updated_data(self._learn({**(self.data or {}), str(d["id"]): d}))
