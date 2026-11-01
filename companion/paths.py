"""Locate the save folder and game install on either PC."""
from __future__ import annotations

import json
import os
import string
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STATE_DIR = ROOT / "state"
LOCAL_CONFIG = ROOT / "config.local.json"
GAME_SUBPATHS = (
    r"SteamLibrary\steamapps\common\Crimson Desert",
    r"Program Files (x86)\Steam\steamapps\common\Crimson Desert",
    r"Program Files\Steam\steamapps\common\Crimson Desert",
)


def _config() -> dict:
    return json.loads(LOCAL_CONFIG.read_text(encoding="utf-8")) if LOCAL_CONFIG.exists() else {}


def game_dir() -> Path:
    configured = os.environ.get("CRIMSON_GAME_DIR") or _config().get("game_dir")
    if configured:
        return Path(configured)
    for letter in string.ascii_uppercase:
        for sub in GAME_SUBPATHS:
            candidate = Path(f"{letter}:\\") / sub
            if (candidate / "0008" / "0.pamt").exists():
                return candidate
    raise FileNotFoundError("Jeu introuvable : renseigne game_dir dans config.local.json")


def save_root() -> Path:
    configured = os.environ.get("CRIMSON_SAVE_DIR") or _config().get("save_dir")
    return Path(configured) if configured else Path(os.environ["LOCALAPPDATA"]) / "Pearl Abyss" / "CD" / "save"


def latest_save(slot: str | None = None) -> Path:
    pattern = f"*/{slot}/save.save" if slot else "*/slot*/save.save"
    saves = sorted(save_root().glob(pattern), key=lambda p: p.stat().st_mtime)
    if not saves:
        raise FileNotFoundError(f"Aucune sauvegarde trouvee dans {save_root()}")
    return saves[-1]
