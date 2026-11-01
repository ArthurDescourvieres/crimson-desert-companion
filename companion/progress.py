"""Combine a save with game data into a spoiler-aware picture of the player's progress."""
from __future__ import annotations

import collections
import datetime as dt
import re

from . import gear
from .save import Save, SaveFormatError

STATES = {0: "unknown", 1: "locked", 2: "available", 3: "in_progress", 4: "completion_ready", 5: "completed", 6: "reward_received"}
SYSTEM_PREFIXES = ("Func_", "LevelSequencer", "Schedule_", "Shop_", "StartGame", "Contents", "Monster", "Animal", "NPC", "Pet",
                   "Challenge_")
CHALLENGES = {"SealedArtifact": "Artefacts scellés", "AbyssRuins": "Ruines abyssales", "Standstone": "Standstones",
              "Abyss": "Lieux abyssaux", "Discover": "Découvertes", "Anamorphic": "Anamorphoses",
              "WildBeasts": "Bêtes sauvages", "AbyssIslandCore": "Noyaux d'îles abyssales"}
MIN_KNOWN_RATIO = 0.98


def _done(state: dict) -> bool:
    return bool(state.get("_completedTime")) or state.get("_state") in (5, 6)


def _title(info: dict | None, fallback: str = "?") -> str:
    title = (info or {}).get("title") or {}
    return title.get("fr") or title.get("en") or (info or {}).get("name") or fallback


def _is_top_level(name: str) -> bool:
    return not re.search(r"_\d+$", name)


def _mission_view(key: int, state: dict | None, data: dict) -> dict:
    info = data["missions"].get(key, {})
    title = info.get("title") or {}
    return {"key": key, "name": info.get("name"), "title_fr": title.get("fr"), "title_en": title.get("en"),
            "state": STATES.get((state or {}).get("_state"), "unknown"), "done": _done(state or {})}


def _quest_view(key: int, state: dict, data: dict) -> dict:
    info = data["quests"].get(key, {})
    title = info.get("title") or {}
    return {"key": key, "name": info.get("name"), "title_fr": title.get("fr"), "title_en": title.get("en"),
            "category": info.get("category"), "state": STATES.get(state.get("_state"), "unknown"),
            "completed_time": state.get("_completedTime")}


def build(save: Save, data: dict) -> dict:
    block = save.block("QuestSaveData")
    quest_states = {s["_questKey"]: s for s in save.elements(block, "QuestStateData") if "_questKey" in s}
    mission_states = {s["_key"]: s for s in save.elements(block, "MissionStateData") if "_key" in s}
    if not quest_states or not mission_states:
        raise SaveFormatError("Aucune quete lue : le format de la sauvegarde a probablement change")
    known_q = sum(k in data["quests"] for k in quest_states) / len(quest_states)
    known_m = sum(k in data["missions"] for k in mission_states) / len(mission_states)
    if min(known_q, known_m) < MIN_KNOWN_RATIO:
        raise SaveFormatError(f"Trop de cles inconnues (quetes {known_q:.0%}, missions {known_m:.0%})")

    pointers = save.trailing_fields(block)
    main = sorted((k for k, q in data["quests"].items() if q["category"] == "main"),
                  key=lambda k: (data["quests"][k]["group"], data["quests"][k]["order"]))
    main_done = [k for k in main if _done(quest_states.get(k, {}))]
    current_key = next((k for k in main if not _done(quest_states.get(k, {}))), None)

    current = None
    if current_key is not None:
        info = data["quests"][current_key]
        missions = sorted(info["missions"], key=lambda k: data["missions"][k]["order"])
        tops = [k for k in missions if _is_top_level(data["missions"][k]["name"])]
        done = [k for k in tops if _done(mission_states.get(k, {}))]
        next_key = next((k for k in tops if not _done(mission_states.get(k, {}))), None)
        next_info = data["missions"].get(next_key, {})
        description = next_info.get("description") or {}
        current = {"key": current_key, "name": info["name"], "title_fr": (info["title"] or {}).get("fr"),
                   "title_en": (info["title"] or {}).get("en"), "group": info["group"],
                   "missions_done": len(done), "missions_total": len(tops),
                   "next_mission": _mission_view(next_key, mission_states.get(next_key), data) if next_key else None,
                   "next_description_fr": description.get("fr"), "next_description_en": description.get("en")}

    visible = [k for k in quest_states if k in data["quests"]
               and data["quests"][k]["title"] and not data["quests"][k]["name"].startswith(SYSTEM_PREFIXES)
               and "BackGroundStage" not in data["quests"][k]["name"]]
    def started(key: int) -> bool:
        state = quest_states[key]
        return state.get("_state") in (3, 4) or any(
            _done(mission_states.get(m, {})) for m in data["quests"][key]["missions"])

    finished = sorted((k for k in visible if _done(quest_states[k])),
                      key=lambda k: quest_states[k].get("_completedTime") or 0)
    active = [k for k in visible if not _done(quest_states[k]) and started(k)]

    challenges = {}
    for prefix, label in CHALLENGES.items():
        pattern = re.compile(rf"^Challenge_{prefix}_(?!.*_\d+_\d+$)")
        keys = [k for k, m in data["missions"].items() if pattern.match(m["name"])]
        challenges[prefix] = {"label": label, "total": len(keys),
                              "done": sum(_done(mission_states.get(k, {})) for k in keys)}

    done_missions = sorted((k for k, s in mission_states.items() if _done(s) and k in data["missions"]),
                           key=lambda k: mission_states[k].get("_completedTime") or 0)
    states = collections.Counter(STATES.get(s.get("_state"), "unknown") for s in quest_states.values())

    return {
        "save": {"path": str(save.path), "slot": save.path.parent.name,
                 "modified": dt.datetime.fromtimestamp(save.path.stat().st_mtime).isoformat(timespec="seconds")},
        "game_fingerprint": data["fingerprint"],
        "main_story": {"done": len(main_done), "total": len(main), "current": current,
                       "groups_total": len({data["quests"][k]["group"] for k in main})},
        "tracked_mission": _mission_view(pointers["_savedTraceMissionKey"], mission_states.get(pointers["_savedTraceMissionKey"]), data)
        if pointers.get("_savedTraceMissionKey") in data["missions"] else None,
        "active_quests": [_quest_view(k, quest_states[k], data) for k in active],
        "completed_quests": [_quest_view(k, quest_states[k], data) for k in finished],
        "recent_missions": [_mission_view(k, mission_states[k], data) for k in done_missions[-25:]],
        "challenges": challenges,
        "raw_quest_states": dict(states),
        "gear": gear.build(save, data),
        "coverage": {"quests_known": round(known_q, 4), "missions_known": round(known_m, 4)},
    }


def lookup(query: str, save: Save, data: dict, spoilers: bool = False) -> list[dict]:
    """Find quests by name. Unstarted quests stay hidden unless spoilers are requested."""
    block = save.block("QuestSaveData")
    quest_states = {s["_questKey"]: s for s in save.elements(block, "QuestStateData") if "_questKey" in s}
    mission_states = {s["_key"]: s for s in save.elements(block, "MissionStateData") if "_key" in s}
    needle = query.casefold()
    results = []
    for key, info in data["quests"].items():
        title = info["title"] or {}
        if needle not in " ".join([info["name"], title.get("fr", ""), title.get("en", "")]).casefold():
            continue
        state = quest_states.get(key, {})
        missions = [_mission_view(m, mission_states.get(m), data) for m in
                    sorted(info["missions"], key=lambda k: data["missions"][k]["order"])
                    if _is_top_level(data["missions"][m]["name"])]
        touched = _done(state) or any(m["done"] for m in missions) or state.get("_state") in (3, 4)
        if not touched and not spoilers:
            continue
        reveal = spoilers or _done(state)
        shown = missions if reveal else [m for m in missions if m["done"] or m["state"] in ("in_progress", "completion_ready")]
        results.append({"quest": _quest_view(key, state, data), "done": _done(state), "missions": shown,
                        "hidden_missions": len(missions) - len(shown)})
    return results
