"""Small pages of the hub's catalogues, for remotes that cannot hold a whole catalogue (a Philips Pronto asks
through a Home Assistant script). Pure functions: the hub's answers in, short lists out."""

from __future__ import annotations

from typing import Any

LISTS = ("tv", "movie", "series", "favourites", "continue", "search")


def entry(item_id: str, name: str, kind: str, line: str = "") -> dict[str, str]:
    """One row as a remote shows it; the picture is a path on the hub that needs no token."""
    image = f"/api/v1/logo/{item_id}" if kind == "channel" else f"/api/v1/poster/{item_id}.jpg"
    return {"id": item_id, "name": name, "kind": kind, "line": line, "image": image}


def flatten(catalogue: dict[str, Any], kind: str) -> list[dict[str, str]]:
    """Every item of a catalogue once ({"groups": [{"n": group, "c": [{"i", "n", "g"}]}]}). Channels keep the
    hub's order (collections and pinned groups first); films and series are sorted by name, so a remote can
    jump by letter."""
    seen: dict[str, dict[str, str]] = {}
    for group in catalogue.get("groups") or []:
        for c in group.get("c") or []:
            item_id = str(c.get("i") or "")
            if item_id and item_id not in seen:
                seen[item_id] = entry(item_id, str(c.get("n") or ""), kind, str(c.get("g") or group.get("n") or ""))
    items = list(seen.values())
    if kind != "channel":
        items.sort(key=lambda e: e["name"].casefold())
    return items


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def resume(progress: list[list[Any]], names: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """What the profile played lately and has not finished ([[item, position, duration, series, kind], ...],
    newest first). An episode is listed under its series' name when the catalogues do not know the episode."""
    out = []
    for row in progress or []:
        item, position, duration, series, kind = (list(row) + ["", 0, 0, "", ""])[:5]
        item = str(item)
        known = names.get(item) or names.get(str(series)) or {}
        if not known or (duration and position >= 0.95 * duration):
            continue
        line = f"{clock(position)} / {clock(duration)}" if position and duration else ""
        out.append({**entry(item, known["name"], "channel" if kind == "channel" else known["kind"], line),
                    "image": known["image"]})
    return out


def found(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The answer of /api/v1/search."""
    return [entry(str(i["id"]), str(i.get("name") or ""), str(i.get("kind") or "channel"), str(i.get("grp") or ""))
            for i in items or [] if i.get("id") and not i.get("hidden")]


def page(items: list[dict[str, str]], offset: int, limit: int, letter: str = "") -> dict[str, Any]:
    """`limit` rows from `offset`; with `letter`, from the first name that starts with it (or comes after it)."""
    if letter:
        key = letter.casefold()
        offset = next((n for n, e in enumerate(items) if e["name"].casefold() >= key), max(0, len(items) - 1))
    offset = max(0, min(offset, max(0, len(items) - 1)))
    return {"total": len(items), "offset": offset, "items": items[offset:offset + limit]}
