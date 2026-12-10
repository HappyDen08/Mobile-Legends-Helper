"""
Download current default-skin hero art from the official MLBB site API
into assets/heroes_images/<Name>/{icon,full_photo,head_big}.png.

Usage:
    python -m app.scripts.download_hero_art
"""

import json
import urllib.request
from pathlib import Path

API_URL = "https://api.gms.moontontech.com/api/gms/source/2669606/2756564"
OUT_DIR = Path(__file__).resolve().parents[2] / "assets" / "heroes_images"
HEADERS = {"Content-Type": "application/json", "x-lang": "en", "User-Agent": "Mozilla/5.0"}


def fetch(url: str, body: dict | None = None) -> bytes:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def main() -> None:
    payload = {"pageSize": 500, "pageIndex": 1, "filters": [], "sorts": [], "object": []}
    records = json.loads(fetch(API_URL, payload))["data"]["records"]

    # Keep existing folder spelling (e.g. "Yi Sun-shin") — the DB and
    # trained models are keyed by it.
    existing = {p.name.lower(): p.name for p in OUT_DIR.iterdir() if p.is_dir()}

    missing = []
    for rec in records:
        top, hero = rec["data"], rec["data"]["hero"]["data"]
        name = existing.get(hero["name"].lower(), hero["name"])
        # Older heroes keep the splash under hero.data, newer ones at top level.
        urls = {
            "icon.png": top.get("head") or hero.get("head"),
            "full_photo.png": top.get("painting") or hero.get("painting"),
            "head_big.png": top.get("head_big") or hero.get("squareheadbig"),
        }
        hero_dir = OUT_DIR / name
        hero_dir.mkdir(exist_ok=True)
        for filename, url in urls.items():
            if not url:
                missing.append(f"{name}/{filename}")
                continue
            (hero_dir / filename).write_bytes(fetch(url))
        print(name)

    print(f"\n{len(records)} heroes saved to {OUT_DIR}")
    if missing:
        print("No URL in API for:", ", ".join(missing))


if __name__ == "__main__":
    main()
