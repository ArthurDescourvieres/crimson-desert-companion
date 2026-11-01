# Crimson Desert Companion

Un compagnon de jeu qui lit ta sauvegarde et t'aide à avancer, en s'appuyant sur les guides du web, sans te spoiler ce que tu n'as pas encore atteint.

## Installation

```bash
pip install -r requirements.txt
```

Le jeu est détecté dans les bibliothèques Steam habituelles. Sinon, crée `config.local.json` :

```json
{"game_dir": "E:\\SteamLibrary\\steamapps\\common\\Crimson Desert"}
```

## Utilisation

Ouvre Claude Code dans ce dossier et pose ta question : `CLAUDE.md` lui donne les règles de l'agent. Les commandes existent aussi seules :

```bash
python -m companion
```

```bash
python -m companion json
```

```bash
python -m companion quest "Family Concerns"
```

| Option | Effet |
|---|---|
| `--slot slot100` | Lit un slot précis (par défaut : le plus récent) |
| `--refresh` | Reconstruit les données de référence depuis le jeu |
| `--spoilers` | Avec `quest`, montre aussi ce qui n'est pas atteint |

## Fonctionnement

| Fichier | Rôle |
|---|---|
| `companion/save.py` | Déchiffre la sauvegarde (ChaCha20, LZ4, contrôle HMAC) et lit son schéma |
| `companion/paz.py` | Lit les archives du jeu |
| `companion/gamedata.py` | Construit les noms FR/EN des quêtes et missions depuis les fichiers du jeu |
| `companion/progress.py` | Croise les deux et produit `state/latest.json`, limité à ce que tu as atteint |

L'outil ne fait que lire : il n'écrit jamais dans la sauvegarde ni dans le dossier du jeu. `data/` et `state/` sont générés en local et restent hors du dépôt, car ils contiennent des textes du jeu et ton avancée.

## Limites connues

- **Lu :** quêtes, missions et défis. L'inventaire, l'argent et les compétences ne sont pas encore lus.
- **États :** la table d'états vient d'un projet tiers. Une mission est considérée comme faite si elle a une date de fin ou l'état terminé.
- **Défis :** les compteurs sont approximatifs, car le total peut inclure des variantes.
- **Mises à jour du jeu :** le format peut changer. L'outil s'arrête alors avec une erreur plutôt que de donner une avancée fausse.

```bash
python -m unittest
```
