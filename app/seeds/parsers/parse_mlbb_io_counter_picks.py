#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_API = "https://api.mlbb.io/api"
CLIENT_SECRET = "259009191be734535393edc59e865dce"
USER_AGENT = "Mozilla/5.0"


def api_get(path: str, params: dict | None = None) -> dict:
    query = f"?{urlencode(params)}" if params else ""
    req = Request(
        f"{BASE_API}{path}{query}",
        headers={
            "X-Client-Secret": CLIENT_SECRET,
            "User-Agent": USER_AGENT,
        },
    )
    with urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api_post(path: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = Request(
        f"{BASE_API}{path}",
        data=body,
        method="POST",
        headers={
            "X-Client-Secret": CLIENT_SECRET,
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
        },
    )
    with urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_all_heroes() -> list[dict]:
    payload = api_get("/hero/all-heroes")
    if not payload.get("success"):
        raise RuntimeError(payload.get("message", "Failed to fetch heroes"))
    return payload.get("data", [])


def fetch_counters_for_hero(hero_id: int) -> list[dict]:
    payload = api_post("/hero/counter-pick-suggestions", {"enemyHeroes": [hero_id]})
    if not payload.get("success"):
        raise RuntimeError(payload.get("message", "Failed to fetch counter picks"))
    return payload.get("data", [])


def normalize_counter(counter: dict) -> dict:
    return {
        "counter_hero_id": counter.get("id"),
        "counter_hero_name": counter.get("heroName"),
        "score": counter.get("score"),
        "role": counter.get("role", []),
        "lane": counter.get("lane", []),
        "tier": counter.get("tier"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse MLBB.io counter pick data for all heroes.")
    parser.add_argument(
        "--output",
        default="../../data/raw/mlbb_io_counter_picks_all_heroes.json",
        help="Output JSON file path",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.05,
        help="Delay between API requests (seconds)",
    )
    args = parser.parse_args()

    heroes = fetch_all_heroes()
    heroes = sorted(heroes, key=lambda x: x.get("hero_name", ""))
    result: list[dict] = []

    total = len(heroes)
    for idx, hero in enumerate(heroes, start=1):
        hero_id = hero.get("id")
        hero_name = hero.get("hero_name")
        print(f"[{idx}/{total}] {hero_name}")

        counters_raw = fetch_counters_for_hero(hero_id)
        counters = [normalize_counter(c) for c in counters_raw]

        result.append(
            {
                "enemy_hero_id": hero_id,
                "enemy_hero_name": hero_name,
                "enemy_hero_role": [s.strip() for s in str(hero.get("role", "")).split(",") if s.strip()],
                "enemy_hero_lane": [s.strip() for s in str(hero.get("lane", "")).split(",") if s.strip()],
                "counter_picks": counters,
            }
        )
        time.sleep(args.sleep)

    out_path = Path(args.output)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(result)} heroes -> {out_path}")


if __name__ == "__main__":
    main()
