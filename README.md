# Kino for Home Assistant

Shows the screens of a [Kino](https://github.com/nikor30/kino) media hub in Home Assistant: one
media player per device, with what it plays, and play and stop.

The hub pushes every change over its event stream, so states follow within a second. Home
Assistant also refreshes the list every five minutes.

## Install

1. In HACS add `nikor30/kino-homeassistant` as a custom repository of type *Integration* and
   download it, then restart Home Assistant.
2. On the hub's admin page open **People**, and under **Access for other programs** make a token.
3. In Home Assistant: Settings, Devices & services, Add integration, **Kino**. Enter the hub's
   address (for example `http://<hub address>:8787`) and the token.

## What you get

| Kino state | Media player |
|---|---|
| off | off |
| idle | idle |
| opening | buffering |
| playing | playing, with the title |
| failed | idle, with the reason in the attribute `error` |

Attributes: `room`, `online`, `resolution`, `profile`, `pending_commands`.

Play something: `media_player.play_media` with `media_content_id` set to an item id from the
hub's `/api/v1/search`. A device that is off gets the command when its app starts within five
minutes, so the order "send play, then switch the room on" works.

## Tests

    python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
    .venv/bin/python -m pytest -q
