"""Command line: python -m companion [status|json|quest TEXT] [--slot slotN] [--refresh]"""
from __future__ import annotations

import argparse
import json
import sys

from . import gamedata, paths, progress
from .save import Save, SaveFormatError


def label(item: dict) -> str:
    fr, en = item.get("title_fr"), item.get("title_en")
    if fr and en and fr != en:
        return f"{fr} ({en})"
    return fr or en or item.get("name") or str(item.get("key"))


def print_status(state: dict) -> None:
    save, main = state["save"], state["main_story"]
    print(f"Sauvegarde : {save['slot']} ({save['modified']})")
    print(f"\nHistoire : {main['done']} quêtes principales terminées sur {main['total']}")
    current = main["current"]
    if current:
        print(f"Quête en cours : {label(current)} [{current['missions_done']}/{current['missions_total']} missions]")
        if current["next_mission"]:
            print(f"Étape suivante : {label(current['next_mission'])}")
        if current["next_description_fr"]:
            print(f"  {current['next_description_fr']}")
    if state["tracked_mission"]:
        print(f"Mission suivie en jeu : {label(state['tracked_mission'])}")
    print(f"\nQuêtes ouvertes ({len(state['active_quests'])}) :")
    for quest in state["active_quests"]:
        print(f"  - {label(quest)} [{quest['category']}]")
    print("\nDernières quêtes terminées :")
    for quest in state["completed_quests"][-8:]:
        print(f"  - {label(quest)} [{quest['category']}]")
    print("\nDéfis (approximatif) :")
    for item in state["challenges"].values():
        print(f"  - {item['label']} : {item['done']}/{item['total']}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="companion", description=__doc__)
    parser.add_argument("command", nargs="?", default="status", choices=("status", "json", "quest"))
    parser.add_argument("query", nargs="?")
    parser.add_argument("--slot", help="Slot precis, ex. slot100 (defaut : le plus recent)")
    parser.add_argument("--refresh", action="store_true", help="Reconstruire les donnees depuis le jeu")
    parser.add_argument("--spoilers", action="store_true", help="Quest : montrer aussi ce qui n'est pas atteint")
    args = parser.parse_args()
    if args.command == "quest" and not args.query:
        parser.error("quest demande un texte a chercher")

    try:
        game = paths.game_dir()
        data = gamedata.load(game, args.refresh)
        save = Save(paths.latest_save(args.slot))
        if args.command == "quest":
            print(json.dumps(progress.lookup(args.query, save, data, args.spoilers), ensure_ascii=False, indent=1))
            return 0
        state = progress.build(save, data)
    except (SaveFormatError, FileNotFoundError, ValueError) as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        print("Avancée non fiable : ne pas la deviner. Le format a peut-être changé avec une mise à jour.", file=sys.stderr)
        return 2

    paths.STATE_DIR.mkdir(exist_ok=True)
    (paths.STATE_DIR / "latest.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.command == "json":
        print(json.dumps(state, ensure_ascii=False, indent=1))
    else:
        print_status(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
