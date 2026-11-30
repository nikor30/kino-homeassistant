"""Config flow, player state from the hub's events, and commands."""

from __future__ import annotations

import aiohttp
import pytest

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kino.const import CONF_TOKEN, CONF_URL, DOMAIN

from .conftest import TOKEN, URL, device

PLAYER = "media_player.kinosaal"


async def setup(hass: HomeAssistant, aioclient_mock, devices) -> MockConfigEntry:
    aioclient_mock.get(f"{URL}/api/v1/devices", json={"devices": devices})          # the hub wraps the list
    aioclient_mock.get(f"{URL}/api/v1/search", json=[{"id": "ch42", "kind": "channel"}, {"id": "film7", "kind": "movie"}])
    entry = MockConfigEntry(domain=DOMAIN, unique_id=URL, data={CONF_URL: URL, CONF_TOKEN: TOKEN})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_flow_creates_entry(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    aioclient_mock.get(f"{URL}/api/v1/devices", json={"devices": [device()]})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL + "/", CONF_TOKEN: " " + TOKEN + " "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN}
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == f"Bearer {TOKEN}"


async def test_flow_errors(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(f"{URL}/api/v1/devices", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL, CONF_TOKEN: "bad"})
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{URL}/api/v1/devices", exc=aiohttp.ClientConnectionError())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_player_follows_events(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    entry = await setup(hass, aioclient_mock, [device()])
    assert entry.state is ConfigEntryState.LOADED
    s = hass.states.get(PLAYER)
    assert s.state == "idle" and s.attributes["room"] == "Studio" and "code" not in s.attributes

    hub = entry.runtime_data
    hub.handle({"type": "device", "device": device(state="playing", item="ch42", title="Das Erste", resolution="1920x1080")})
    await hass.async_block_till_done()
    s = hass.states.get(PLAYER)
    assert (s.state, s.attributes["media_title"], s.attributes["media_content_id"]) == ("playing", "Das Erste", "ch42")

    hub.handle({"type": "device", "device": device(state="failed", message="stream gone")})
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).attributes["error"] == "stream gone"

    hub.handle({"type": "device", "device": device(online=False, state="off")})
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).state == "off"

    # a device paired later shows up without a reload
    hub.handle({"type": "device", "device": device(id="dev2", name="Küche")})
    await hass.async_block_till_done()
    assert hass.states.get("media_player.kuche").state == "idle"

    # a broken stream marks the players unavailable until the hub is back
    hub.async_set_update_error(Exception("event stream closed"))
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).state == "unavailable"
    hub.handle({"type": "devices", "devices": [device(state="playing", title="ZDF")]})
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).state == "playing"


async def test_commands(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    await setup(hass, aioclient_mock, [device()])
    aioclient_mock.post(f"{URL}/api/v1/devices/dev1/command", json={"ok": True})
    await hass.services.async_call("media_player", "play_media", {"entity_id": PLAYER, "media_content_id": "ch7",
                                                                  "media_content_type": "channel"}, blocking=True)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": PLAYER}, blocking=True)
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/command" in str(c[1])]
    assert [c[2] for c in posts] == [{"op": "play", "item": "ch7"}, {"op": "stop"}]
    assert all(c[3]["Authorization"] == f"Bearer {TOKEN}" for c in posts)


async def test_hub_down_at_start_retries(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    aioclient_mock.get(f"{URL}/api/v1/devices", exc=aiohttp.ClientConnectionError())
    entry = MockConfigEntry(domain=DOMAIN, unique_id=URL, data={CONF_URL: URL, CONF_TOKEN: TOKEN})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_event_stream_and_reconnect(hass: HomeAssistant, socket_enabled, unused_tcp_port) -> None:
    """listen() against a real WebSocket: full list, one change, hub closes, reconnect gets the list again."""
    import asyncio
    from unittest.mock import patch

    from aiohttp import ClientSession, web

    from custom_components.kino.hub import KinoHub

    connects = []

    async def events(request):
        assert request.query["token"] == TOKEN
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        connects.append(1)
        await ws.send_json({"type": "devices", "devices": [device()]})
        if len(connects) == 1:
            await ws.send_json({"type": "device", "device": device(state="playing", title="ARTE")})
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/api/v1/events", events)
    runner = web.AppRunner(app)
    await runner.setup()
    port = unused_tcp_port
    await web.TCPSite(runner, "127.0.0.1", port).start()
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_URL: f"http://127.0.0.1:{port}", CONF_TOKEN: TOKEN})
    entry.add_to_hass(hass)
    async with ClientSession() as session:
        with patch("custom_components.kino.hub.async_get_clientsession", return_value=session):
            hub = KinoHub(hass, entry)
        seen = []
        hub.async_add_listener(lambda: seen.append(hub.data["dev1"]["state"] if hub.data else None))
        task = asyncio.create_task(hub.listen())
        for _ in range(100):
            if len(connects) >= 2:
                break
            await asyncio.sleep(0.05)
        task.cancel()
    await runner.cleanup()
    assert len(connects) >= 2                      # reconnected after the hub closed the stream
    assert "playing" in seen and seen[-1] == "idle"


async def test_film_has_kind_and_poster(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    """A film is looked up once in the hub's search; the player says movie and shows the poster through HA's proxy."""
    entry = await setup(hass, aioclient_mock, [device()])
    entry.runtime_data.handle({"type": "device", "device": device(state="playing", item="film7", title="Spider-Man")})
    await hass.async_block_till_done()
    s = hass.states.get(PLAYER)
    assert s.attributes["media_content_type"] == "movie"
    assert s.attributes["entity_picture"].startswith("/api/media_player_proxy/" + PLAYER)
    player = hass.data["media_player"].get_entity(PLAYER)
    assert player.media_image_url == f"{URL}/api/v1/poster/film7.jpg"   # films use the poster endpoint
    searches = [c for c in aioclient_mock.mock_calls if "search" in str(c[1])]
    assert len(searches) == 1                       # looked up once, remembered after that
    entry.runtime_data.handle({"type": "device", "device": device(state="playing", item="film7", title="Spider-Man")})
    await hass.async_block_till_done()
    assert len([c for c in aioclient_mock.mock_calls if "search" in str(c[1])]) == 1


async def test_browse_pages_for_remotes(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    """Home Assistant is a paired device of the hub and hands out short pages of its catalogues."""
    aioclient_mock.get(f"{URL}/api/v1/catalogue?kind=movie", json={"v": "m1", "groups": [
        {"n": "Kino", "c": [{"i": "f2", "n": "nordlicht", "g": "Kino"}, {"i": "f1", "n": "Die Reise", "g": "Kino"}]},
        {"n": "Neu", "c": [{"i": "f1", "n": "Die Reise", "g": "Neu"}, {"i": "f3", "n": "Salzwasser", "g": "Neu"}]}]})
    aioclient_mock.get(f"{URL}/api/v1/catalogue?kind=series", json={"v": "s1", "groups": [{"n": "Serien", "c": [{"i": "s9", "n": "Kupfer"}]}]})
    aioclient_mock.get(f"{URL}/api/v1/catalogue", json={"v": "c1", "favs": ["ch2", "gone"], "groups": [
        {"n": "Germany", "c": [{"i": "ch1", "n": "Das Erste", "g": "Germany"}, {"i": "ch2", "n": "ZDF", "g": "Germany"}]}]})
    aioclient_mock.get(f"{URL}/api/v1/progress", json=[["e5", 600, 2400, "s9", "episode"], ["f3", 2590, 6720, "", "movie"],
                                                        ["f1", 6700, 6720, "", "movie"], ["ch1", 0, 0, "", "channel"]])
    aioclient_mock.get(f"{URL}/api/v1/info/f3", json={"i": "f3", "n": "Salzwasser", "year": 2025, "minutes": 112})
    entry = await setup(hass, aioclient_mock, [device(), device(id="other")])
    hub = entry.runtime_data
    hub.handle({"type": "devices", "devices": [device(), device(id=hub.device_id, name="Home Assistant")]})
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("media_player") == [PLAYER, "media_player.kinosaal_2"]   # not itself

    async def browse(**data):
        return await hass.services.async_call(DOMAIN, "browse", data, blocking=True, return_response=True)

    films = await browse(list="movie", limit=2)
    assert films["total"] == 3 and [f["name"] for f in films["items"]] == ["Die Reise", "nordlicht"]   # once, by name
    assert films["items"][0] == {"id": "f1", "name": "Die Reise", "kind": "movie", "line": "Kino", "image": "/api/v1/poster/f1.jpg"}
    jump = await browse(list="movie", query="s", limit=7)
    assert jump["offset"] == 2 and [f["id"] for f in jump["items"]] == ["f3"]
    assert (await browse(list="movie", offset=99))["offset"] == 2                                  # clamped to the last row
    tv = await browse(list="tv")
    assert [c["id"] for c in tv["items"]] == ["ch1", "ch2"] and tv["items"][0]["image"] == "/api/v1/logo/ch1"
    assert [c["id"] for c in (await browse(list="favourites"))["items"]] == ["ch2"]
    cont = (await browse(list="continue"))["items"]
    # the episode under its series' name and poster, the film with its position; the finished film is left out
    assert [(c["id"], c["name"], c["line"], c["image"]) for c in cont] == [
        ("e5", "Kupfer", "10:00 / 40:00", "/api/v1/poster/s9.jpg"), ("f3", "Salzwasser", "43:10 / 1:52:00", "/api/v1/poster/f3.jpg"),
        ("ch1", "Das Erste", "", "/api/v1/logo/ch1")]
    info = await hass.services.async_call(DOMAIN, "info", {"item": "f3"}, blocking=True, return_response=True)
    assert info == {"i": "f3", "n": "Salzwasser", "year": 2025, "minutes": 112, "position": 2590, "duration": 6720}
    device_calls = [c for c in aioclient_mock.mock_calls if "/catalogue" in str(c[1])]
    assert len(device_calls) == 3 and all(c[3]["Authorization"] == f"Bearer {hub.device_key}" for c in device_calls)   # cached


async def test_browse_waits_for_approval(hass: HomeAssistant, aioclient_mock, no_stream) -> None:
    await setup(hass, aioclient_mock, [device()])
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/api/v1/device/register", json={"paired": False, "code": "857167"})
    aioclient_mock.get(f"{URL}/api/v1/catalogue", status=401)
    with pytest.raises(HomeAssistantError, match="not approved"):
        await hass.services.async_call(DOMAIN, "browse", {"list": "tv"}, blocking=True, return_response=True)
    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert "857167" in notes["kino_pair"]["message"]
