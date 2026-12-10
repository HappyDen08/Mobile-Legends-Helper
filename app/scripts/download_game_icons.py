"""
Download what the bot recognises game screens by, from Moonton's public
data service, into assets/:

    hero_avatars/<Hero>.png   round hero avatars (statistics table, scoreboard)
    item_icons/<Item>.png     equipment icons (scoreboard)
    spell_icons/<Spell>.png   battle spell icons (scoreboard)
    hero_names_ru.json        hero names as the Russian game prints them (scoreboard)

Usage:
    python -m app.scripts.download_game_icons

The avatars are a different drawing from the draft portraits (Cyclops is
blue here and purple there), so the draft classifiers do not cover them.
Re-run after a patch that adds a hero or an item, then rebuild the bot image.
"""

import json
import urllib.request
from pathlib import Path

API = "https://api.gms.moontontech.com/api/gms/source/"
ASSETS = Path(__file__).resolve().parents[2] / "assets"
HEADERS = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0", "x-lang": "en"}
HOST = "https://akmweb.youngjoygame.com/"


def fetch(url: str, body: dict | None = None, lang: str = "en") -> bytes:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={**HEADERS, "x-lang": lang})
    with urllib.request.urlopen(request, timeout=60) as resp:
        return resp.read()


def records(source: str, filters: list[dict] | None = None, lang: str = "en") -> list[dict]:
    body = {"pageSize": 300, "pageIndex": 1, "filters": filters or []}
    return [r["data"] for r in json.loads(fetch(API + source, body, lang))["data"]["records"]]


def save(folder: str, icons: dict[str, str]) -> None:
    out = ASSETS / folder
    out.mkdir(exist_ok=True)
    for name, url in icons.items():
        # The name becomes a file name and the address is fetched as is.
        if not name or "/" in name or not url.startswith(HOST):
            raise ValueError(f"unexpected icon record: {name!r} {url!r}")
        (out / f"{name}.png").write_bytes(fetch(url))
    print(f"{len(icons)} icons saved to {out}")


def save_names(lang: str) -> None:
    """assets/hero_names_<lang>.json: each hero's name in that language of
    the game -> the English name the bot knows the hero by."""
    details = "2669606/2756564"
    english = {r["hero_id"]: r["hero"]["data"]["name"] for r in records(details)}
    local = {r["hero_id"]: r["hero"]["data"]["name"] for r in records(details, lang=lang)}
    names = {local[hero]: english[hero] for hero in english}
    path = ASSETS / f"hero_names_{lang}.json"
    path.write_text(json.dumps(names, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(names)} hero names saved to {path}")


def main() -> None:
    # The stats source behind mobilelegends.com/rank carries the avatars.
    ranked = [{"field": "bigrank", "operator": "eq", "value": "101"}, {"field": "match_type", "operator": "eq", "value": "0"}]
    heroes = (r["main_hero"]["data"] for r in records("2669606/2756569", ranked))
    save("hero_avatars", {h["name"]: h["head"] for h in heroes})
    save("item_icons", {e["equipname"]: e["equipicon"] for e in records("2713644/2713995")})
    save("spell_icons", {s["__data"]["skillname"]: s["__data"]["skillicon"] for s in records("2713644/2718122")})
    save_names("ru")


if __name__ == "__main__":
    main()
