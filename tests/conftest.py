"""A fake hub: the device list over HTTP; events go straight into KinoHub.handle()."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

URL = "http://hub.test:8787"
TOKEN = "kino_test"


def device(**kw):
    d = {"id": "dev1", "name": "Kinosaal", "room": "Studio", "platform": "tizen", "model": "UBD-M9500",
         "paired": True, "code": "123456", "online": True, "state": "idle", "item": "", "title": "",
         "message": "", "resolution": "", "position": 0.0, "profile": 1, "pending": 0}
    d.update(kw)
    return d


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def no_stream():
    """The event stream is tested through handle(); keep the real WebSocket out of the tests."""
    async def idle(self):
        await asyncio.Event().wait()

    with patch("custom_components.kino.hub.KinoHub.listen", idle):
        yield


@pytest.fixture(autouse=True)
def paired(request):
    """The hub knows Home Assistant as an approved device (the integration introduces itself at every start)."""
    if "aioclient_mock" in request.fixturenames:
        request.getfixturevalue("aioclient_mock").post(f"{URL}/api/v1/device/register", json={"paired": True})
