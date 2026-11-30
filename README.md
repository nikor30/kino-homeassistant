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

## Lists for remotes

A remote control with a small screen (a Philips Pronto, through a Home Assistant script) cannot hold a whole
catalogue. Two actions answer with short pages instead:

- `kino.browse`: `list` is `tv`, `movie`, `series`, `favourites`, `continue` (played lately, not finished) or
  `search`; `offset` and `limit` (7, at most 20) choose the page; `query` is the search text, or for `tv`,
  `movie` and `series` a first letter to jump to. The answer is `{"total", "offset", "items": [{"id", "name",
  "kind", "line", "image"}]}`. `image` is a path on the hub (poster or logo) that needs no token. Films and
  series come sorted by name, channels in the hub's order.
- `kino.info`: `item` → what the hub knows about a film or series (year, plot, minutes, ratings, cast) and
  where the profile stopped (`position`, `duration` in seconds).

Play an item with `media_player.play_media` and its `id`.

The hub gives catalogues only to paired devices, so the integration introduces Home Assistant as one. Approve
the device **Home Assistant** once on the hub's Devices page; a notification in Home Assistant shows the code
to look for. Its key is derived from the integration's token, so a new token means approving again.

## Tests

    python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
    .venv/bin/python -m pytest -q
