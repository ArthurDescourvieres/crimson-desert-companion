"""Read the player's items and weapon stats from the save and game data."""
from __future__ import annotations

import collections
import re

from .save import Save

DB_URL = "https://crimsondesert.th.gl/db/equipment/{}"
WEAPON = re.compile(r"(OneHand|TwoHand)([A-Za-z]+)$")
WEAPON_EXTRA = re.compile(r"(Gauntlet|Knuckle|Fist)", re.I)
SOCKET_TYPE = "ItemSocketSaveData"
COMPANIONS = {4: "Damiane", 6: "Oongka"}
ABYSS_GEAR = "_AbyssGear_"


def weapon_type(name: str) -> str | None:
    """Weapon family from the internal item name, e.g. Hwando_TwoHandSword -> TwoHandSword."""
    match = WEAPON.search(name or "")
    if match:
        return match.group(1) + match.group(2)
    return "Fist" if WEAPON_EXTRA.search(name or "") and "Glove" not in name else None


def _stat_at(values: list[float], level: int) -> float | None:
    return values[min(level, len(values) - 1)] if values else None


def _gem_view(key: int, items: dict) -> dict:
    info = items.get(key, {})
    title = info.get("title") or {}
    effect = info.get("effect") or {}
    return {"key": key, "title_fr": title.get("fr"), "title_en": title.get("en"), "effect_fr": effect.get("fr"),
            "kind": "stat" if info.get("name", "").startswith("Item_Stat_") else "skill", "url": db_url(info.get("name", ""))}


def _item_view(state: dict, sockets: list[int], items: dict) -> dict:
    key = state.get("_itemKey")
    info = items.get(key, {})
    title = info.get("title") or {}
    level = state.get("_enchantLevel", 0)
    name = info.get("name") or ""
    view = {"key": key, "name": name, "title_fr": title.get("fr"), "title_en": title.get("en"),
            "type": weapon_type(name), "level": level, "count": state.get("_stackCount", 1),
            "sockets_unlocked": state.get("_validSocketCount", 0), "sockets_filled": len(sockets),
            "sockets": [_gem_view(s, items) for s in sockets]}
    for stat in ("damage", "defense", "attack_speed", "critical"):
        values = info.get(stat) or []
        if values:
            view[stat] = {"now": _stat_at(values, level), "base": values[0], "max": values[-1],
                          "next": values[level + 1] if level + 1 < len(values) else None}
    return view


def _read_items(save: Save, block_name: str, items: dict) -> list[tuple[object, dict]]:
    """Return (owner context, item view) pairs, attaching sockets to the item they follow."""
    pending, context, out = None, None, []

    def flush():
        nonlocal pending
        if pending is not None:
            state, sockets, owner = pending
            if state.get("_itemKey") in items:
                out.append((owner, _item_view(state, sockets, items)))
        pending = None

    for type_name, fields in save.walk(save.block(block_name)):
        if type_name == "ItemSaveData":
            flush()
            pending = (fields, [], context)
        elif type_name == SOCKET_TYPE:
            if pending is not None and fields.get("_itemKey"):
                pending[1].append(fields["_itemKey"])
        else:
            if type_name != "ItemDyeSaveData":
                flush()
            if type_name in ("EquipSlotElementSaveData", "UseItemReserveSlotElementSaveData"):
                context = type_name
            elif type_name == "MercenarySaveData":
                context = fields.get("_characterKey")
    flush()
    return out


def _merge(views: list[dict]) -> list[dict]:
    """Collapse identical weapons so the list stays readable."""
    grouped: dict[tuple, dict] = {}
    for view in views:
        key = (view["key"], view["level"], view["sockets_filled"])
        if key in grouped:
            grouped[key]["count"] += view["count"]
        else:
            grouped[key] = dict(view)
    return list(grouped.values())


def _usable_weapon(view: dict) -> bool:
    """Skip placeholder entries such as bare hands, which carry no stat."""
    return bool(view["type"]) and (view.get("damage") or {}).get("now") != 0


def _power(view: dict) -> tuple:
    return ((view.get("damage") or {}).get("now") or 0, view["sockets_filled"], view["level"])


def build(save: Save, data: dict) -> dict:
    items = data["items"]
    equipment = _read_items(save, "EquipmentSaveData", items)
    equipped = [v for owner, v in equipment if owner == "EquipSlotElementSaveData"]
    inventory = [v for _, v in _read_items(save, "InventorySaveData", items)]
    companions = {}
    for owner, view in _read_items(save, "MercenaryClanSaveData", items):
        if owner in COMPANIONS:
            companions.setdefault(COMPANIONS[owner], []).append(view)
    return {
        "equipped_weapons": sorted((v for v in equipped if _usable_weapon(v)), key=_power, reverse=True),
        "equipped_other": [v for v in equipped if not v["type"]],
        "owned_weapons": sorted(_merge([v for v in inventory if _usable_weapon(v)]), key=_power, reverse=True),
        "companions": {name: {"weapons": sorted((v for v in views if _usable_weapon(v)), key=_power, reverse=True),
                              "other": [v for v in views if not v["type"]]}
                       for name, views in companions.items()},
        "abyss_gear_owned": [dict(_gem_view(v["key"], items), count=v["count"])
                             for v in _merge([v for v in inventory if ABYSS_GEAR in v["name"]])],
        "money": [{"name": v["title_fr"] or v["name"], "internal": v["name"], "count": v["count"]}
                  for v in inventory if v["name"].startswith("Money_")],
        "inventory": [{"title_fr": v["title_fr"], "title_en": v["title_en"], "name": v["name"], "count": v["count"]}
                      for v in _merge([v for v in inventory if not v["type"]])],
    }


def db_url(name: str) -> str:
    slug = name.lower()
    return DB_URL.format(slug if slug.startswith("item_") else f"item_{slug}")


def find(query: str, data: dict) -> list[dict]:
    """Stats of any item by name, owned or not. Explicit lookups only."""
    needle = query.casefold()
    out = []
    for key, info in data["items"].items():
        title = info.get("title") or {}
        if needle in " ".join([info["name"], title.get("fr", ""), title.get("en", "")]).casefold():
            out.append({"key": key, "name": info["name"], "title_fr": title.get("fr"), "title_en": title.get("en"),
                        "type": weapon_type(info["name"]), "damage": info.get("damage"),
                        "effect": (info.get("effect") or {}).get("fr"),
                        "defense": info.get("defense"), "attack_speed": info.get("attack_speed"),
                        "critical": info.get("critical"), "url": db_url(info["name"])})
    return out[:25]


def catalog(type_filter: str, data: dict) -> dict:
    """All weapons of a family, strongest first, at +0 and fully refined. Names can spoil: see the agent rules."""
    rows = [{"name": info["name"], "title_fr": (info.get("title") or {}).get("fr"),
             "title_en": (info.get("title") or {}).get("en"), "type": weapon_type(info["name"]),
             "base": info["damage"][0], "max": info["damage"][-1],
             "attack_speed": (info.get("attack_speed") or [None])[-1], "critical": (info.get("critical") or [None])[-1],
             "url": db_url(info["name"])}
            for info in data["items"].values()
            if info.get("damage") and info.get("title") and type_filter.casefold() in (weapon_type(info["name"]) or "").casefold()]
    rows.sort(key=lambda r: (r["max"], r["base"]), reverse=True)
    families = collections.Counter(weapon_type(i["name"]) for i in data["items"].values() if i.get("damage") and weapon_type(i["name"]))
    return {"families": dict(families.most_common()), "matching": len(rows), "weapons": rows}
