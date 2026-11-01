"""Build quest and mission reference data from the player's own game files."""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import lz4.block

from . import paz
from .paths import DATA_DIR

CACHE = DATA_DIR / "gamedata.json"
STATIC_DIR = "gamedata/binarystaticinfo__/bin/"
LANGUAGES = {"fr": "fre", "en": "eng"}
CATEGORIES = {0: "side", 12: "regional", 13: "main"}
CACHE_VERSION = 4
_LOC_KEY = re.compile(rb"[\x05-\x14]\x00\x00\x00(\d{5,20})")
_MISSION_PARENT_OFFSET = 33
_STAT_DAMAGE = re.compile(rb"\x42\x42\x0f\x00(.{4})", re.S)
_STAT_DEFENSE = re.compile(rb"\x43\x42\x0f\x00(.{4})", re.S)
_STAT_SCALE = 1000
_STAT_ATTACK_SPEED = b"\x4a\x42\x0f\x00"
_STAT_CRITICAL = b"\x47\x42\x0f\x00"


def parse_paloc(blob: bytes) -> dict[str, str]:
    if blob[:5] != b"paloc":
        raise ValueError("Fichier paloc invalide")
    uncompressed = struct.unpack_from("<I", blob, 13)[0]
    raw = lz4.block.decompress(blob[512:], uncompressed_size=uncompressed)
    out, pos = {}, 0
    while pos + 12 <= len(raw):
        pos += 8
        length = struct.unpack_from("<I", raw, pos)[0]
        key = raw[pos + 4:pos + 4 + length]
        pos += 4 + length
        length = struct.unpack_from("<I", raw, pos)[0]
        out[key.decode("ascii", "replace")] = raw[pos + 4:pos + 4 + length].decode("utf-8", "replace")
        pos += 4 + length
    return out


def clean_text(text: str) -> str:
    """Turn game markup such as {StaticInfo:Knowledge:X#Name} into its display name."""
    return re.sub(r"\{[^{}#]*#([^{}]*)\}", r"\1", text)


def read_rows(header: bytes, body: bytes) -> list[dict]:
    short = struct.unpack_from("<H", header, 0)[0]
    start, count = (2, short) if 2 + short * 8 == len(header) else (4, struct.unpack_from("<I", header, 0)[0])
    pairs = [struct.unpack_from("<II", header, start + i * 8) for i in range(count)]
    offsets = sorted(off for _, off in pairs)
    next_off = dict(zip(offsets, offsets[1:] + [len(body)]))
    rows = []
    for key, off in pairs:
        length = struct.unpack_from("<I", body, off)[0]
        fields = off + 4 + length
        if struct.unpack_from("<I", body, fields)[0] != key:
            raise ValueError(f"Cle incoherente pour l'entree {key}")
        rows.append({"key": key, "offset": off, "name": body[off + 4:fields].decode("utf-8", "replace"),
                     "fields": fields + 4, "end": next_off[off]})
    return rows


def _texts(body: bytes, row: dict, strings: dict[str, dict[str, str]], limit: int) -> list[dict]:
    texts = []
    for match in _LOC_KEY.finditer(body, row["fields"], row["end"]):
        key = match.group(1).decode()
        if key in strings["en"]:
            texts.append({lang: clean_text(table.get(key, "")) for lang, table in strings.items()})
            if len(texts) == limit:
                break
    return texts


def _stat_by_level(pattern: re.Pattern, body: bytes, row: dict) -> list[float]:
    """Stat value at each refinement level, in the order the item record lists them."""
    values = []
    for match in pattern.finditer(body, row["fields"], row["end"]):
        value = struct.unpack("<I", match.group(1))[0]
        if value >= 10_000_000:
            continue
        # The refinement table only ever grows: a smaller value belongs to another part of the record.
        if values and value / _STAT_SCALE < values[-1]:
            break
        values.append(value / _STAT_SCALE)
    return values


def _level_by_refinement(key: bytes, body: bytes, row: dict) -> list[int]:
    """Level-type stat (attack speed, critical rate) at each refinement level."""
    values = []
    for match in re.finditer(re.escape(key) + rb"(.)", body[row["fields"]:row["end"]], re.S):
        value = match.group(1)[0]
        if values and value < values[-1]:
            break
        values.append(value)
    return values


def _effect_text(texts: dict[str, str]) -> dict[str, str] | None:
    """Keep what follows the generic intro of an item description, without markup."""
    if "<br/><br/>" not in texts.get("en", ""):
        return None
    return {lang: re.sub(r"<[^>]+>", " ", text.rsplit("<br/><br/>", 1)[-1]).strip() for lang, text in texts.items()}


def _read_strings(game: Path, table: str) -> dict[str, dict[str, str]]:
    strings = {}
    for lang, folder in LANGUAGES.items():
        target = f"gamedata/stringtable/binary__/{folder}/{table}.paloc"
        for group in sorted(game.iterdir()):
            if not (group / "0.pamt").exists() or not group.name.isdigit() or int(group.name) < 19:
                continue
            entry = next((e for e in paz.read_index(group) if e.path == target), None)
            if entry:
                strings[lang] = parse_paloc(paz.read_file(game, entry))
                break
        else:
            raise FileNotFoundError(f"Textes {folder}/{table} introuvables")
    return strings


def fingerprint(game: Path) -> str:
    pamt = (game / "0008" / "0.pamt").stat()
    return f"{pamt.st_size}-{int(pamt.st_mtime)}"


def build(game: Path) -> dict:
    index = paz.read_index(game / "0008")
    def static(name: str) -> bytes:
        for entry in index:
            if entry.path == STATIC_DIR + name:
                return paz.read_file(game, entry)
        raise FileNotFoundError(f"{name} introuvable dans les archives du jeu")

    strings = _read_strings(game, "quest")

    quest_body = static("questinfo.staticinfobody")
    quests = {}
    for row in read_rows(static("questinfo.staticinfoheader"), quest_body):
        fields = row["fields"]
        category = quest_body[fields + 6]
        texts = _texts(quest_body, row, strings, 1)
        quests[row["key"]] = {
            "name": row["name"], "category": CATEGORIES.get(category, f"cat_{category}"),
            "group": struct.unpack_from("<H", quest_body, fields + 11)[0], "order": row["offset"],
            "title": texts[0] if texts else None, "missions": [],
        }

    mission_body = static("missioninfo.staticinfobody")
    missions = {}
    for row in read_rows(static("missioninfo.staticinfoheader"), mission_body):
        parent = struct.unpack_from("<I", mission_body, row["fields"] + _MISSION_PARENT_OFFSET)[0]
        texts = _texts(mission_body, row, strings, 3)
        missions[row["key"]] = {"name": row["name"], "quest": parent if parent in quests else None,
                                "order": row["offset"], "title": texts[0] if texts else None,
                                "description": texts[1] if len(texts) > 1 else None,
                                "summary": texts[2] if len(texts) > 2 else None}
        if parent in quests:
            quests[parent]["missions"].append(row["key"])

    item_strings = _read_strings(game, "item")
    item_body = static("iteminfo.staticinfobody")
    items = {}
    for row in read_rows(static("iteminfo.staticinfoheader"), item_body):
        texts = _texts(item_body, row, item_strings, 2)
        items[row["key"]] = {"name": row["name"], "title": texts[0] if texts else None,
                             "effect": _effect_text(texts[1]) if len(texts) > 1 else None,
                             "damage": _stat_by_level(_STAT_DAMAGE, item_body, row),
                             "defense": _stat_by_level(_STAT_DEFENSE, item_body, row),
                             "attack_speed": _level_by_refinement(_STAT_ATTACK_SPEED, item_body, row),
                             "critical": _level_by_refinement(_STAT_CRITICAL, item_body, row)}
    return {"version": CACHE_VERSION, "fingerprint": fingerprint(game), "quests": quests, "missions": missions, "items": items}


def load(game: Path, refresh: bool = False) -> dict:
    if not refresh and CACHE.exists():
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
        if cached.get("version") == CACHE_VERSION and cached.get("fingerprint") == fingerprint(game):
            return {"version": CACHE_VERSION, "fingerprint": cached["fingerprint"],
                    "quests": {int(k): v for k, v in cached["quests"].items()},
                    "missions": {int(k): v for k, v in cached["missions"].items()},
                    "items": {int(k): v for k, v in cached["items"].items()}}
    data = build(game)
    DATA_DIR.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data
