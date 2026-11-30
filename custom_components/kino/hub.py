"""Talks to a Kino hub: device list over HTTP, changes over the event WebSocket, commands over HTTP."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import hashlib
import logging
import time
from typing import Any

import aiohttp

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import browse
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
        # Catalogues, progress and film details are for paired devices only, so Home Assistant is one too. Its id
        # and key come from the token: nothing to store, and a new token means pairing again.
        self.device_id = "ha-" + hashlib.sha256(f"kino-ha-id:{self.token}".encode()).hexdigest()[:16]
        self.device_key = hashlib.sha256(f"kino-ha-key:{self.token}".encode()).hexdigest()
        self._catalogues: dict[str, tuple[float, str, list[dict[str, str]]]] = {}   # kind -> (read at, version, items)
        self._favourites: list[str] = []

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

    def _screens(self, devices: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Devices by id, without Home Assistant's own entry: it is no screen."""
        return self._learn({str(d["id"]): d for d in devices if str(d["id"]) != self.device_id})

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            return self._screens(await fetch_devices(self.session, self.url, self.token))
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
            self.async_set_updated_data(self._screens(msg["devices"]))
        elif msg.get("type") == "device":
            self.async_set_updated_data(self._screens([*(self.data or {}).values(), msg["device"]]))

    # ---- catalogues for remotes (browse.py) ------------------------------------------------------------------
    async def pair(self) -> bool:
        """Introduce Home Assistant to the hub as a device. Until the admin has approved it on the hub's Devices
        page, a notification shows the code to look for."""
        try:
            async with self.session.post(
                    f"{self.url}/api/v1/device/register", timeout=TIMEOUT,
                    json={"id": self.device_id, "key": self.device_key, "name": "Home Assistant",
                          "platform": "homeassistant", "model": "remotes"}) as resp:
                resp.raise_for_status()
                answer = await resp.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"Kino hub not reachable: {err}") from err
        if answer.get("paired"):
            persistent_notification.async_dismiss(self.hass, "kino_pair")
            return True
        persistent_notification.async_create(
            self.hass, f"Approve the device **Home Assistant** (code {answer.get('code')}) on the Kino hub's Devices "
            "page. Until then remotes cannot browse films, series and channels.", "Kino", "kino_pair")
        return False

    async def _device_get(self, path: str, **params: str) -> Any:
        """GET as the paired device; None when the hub says the catalogue has not changed."""
        try:
            async with self.session.get(f"{self.url}/api/v1/{path}", params=params, timeout=TIMEOUT,
                                        headers={"Authorization": f"Bearer {self.device_key}"}) as resp:
                if resp.status == 401:
                    await self.pair()
                    raise HomeAssistantError("Home Assistant is not approved on the Kino hub's Devices page yet")
                if resp.status == 304:
                    return None
                resp.raise_for_status()
                return await resp.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"Kino hub: {err}") from err

    async def _catalogue(self, kind: str) -> list[dict[str, str]]:
        """All items of one kind (channel, movie, series); asked again at most every ten minutes."""
        read, version, items = self._catalogues.get(kind, (0.0, "", []))
        if not version or time.monotonic() - read > 600:
            params = {"v": version} if version else {}
            if kind != "channel":
                params["kind"] = kind
            cat = await self._device_get("catalogue", **params)
            if cat is not None:
                version, items = str(cat.get("v") or ""), browse.flatten(cat, kind)
                if kind == "channel":
                    self._favourites = [str(f) for f in cat.get("favs") or []]
            self._catalogues[kind] = (time.monotonic(), version, items)
        return items

    async def browse(self, which: str, query: str, offset: int, limit: int) -> dict[str, Any]:
        """One page of a list (browse.LISTS). `query` is the search text, or a letter to jump to."""
        if which == "search":
            try:
                async with self.session.get(f"{self.url}/api/v1/search", params={"q": query, "limit": 50},
                                            headers={"Authorization": f"Bearer {self.token}"}, timeout=TIMEOUT) as resp:
                    resp.raise_for_status()
                    data = await resp.json()
            except (aiohttp.ClientError, TimeoutError) as err:
                raise HomeAssistantError(f"Kino hub: {err}") from err
            return browse.page(browse.found(data.get("items", []) if isinstance(data, dict) else data), offset, limit)
        if which in ("tv", "movie", "series"):
            return browse.page(await self._catalogue("channel" if which == "tv" else which), offset, limit, query)
        everything = [*await self._catalogue("channel"), *await self._catalogue("movie"), *await self._catalogue("series")]
        names = {e["id"]: e for e in everything}
        if which == "favourites":
            return browse.page([names[f] for f in self._favourites if f in names], offset, limit)
        return browse.page(browse.resume(await self._device_get("progress") or [], names), offset, limit)

    async def info(self, item: str) -> dict[str, Any]:
        """What the hub knows about a film or series, and where the profile stopped ("position", "duration")."""
        out = dict(await self._device_get(f"info/{item}") or {})
        for row in await self._device_get("progress") or []:
            if str(row[0]) == item and len(row) > 2:
                out["position"], out["duration"] = row[1], row[2]
        return out
