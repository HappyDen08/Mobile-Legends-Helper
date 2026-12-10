#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://api.mlbb.io/api/hero/filtered-statistics"
CLIENT_SECRET = "259009191be734535393edc59e865dce"
USER_AGENT = "Mozilla/5.0"


def fetch_hero_stats(rank_id: int, timeframe_id: int) -> list[dict]:
    query = urlencode({"rankId": rank_id, "timeframeId": timeframe_id})
    req = Request(
        f"{API_URL}?{query}",
        headers={
            "X-Client-Secret": CLIENT_SECRET,
            "User-Agent": USER_AGENT,
        },
    )
    with urlopen(req, timeout=45) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("data", [])


def transform(rows: list[dict]) -> list[dict]:
    out = []
    for row in rows:
        out.append(
            {
                "hero_name": row.get("hero_name"),
                "win_rate": row.get("win_rate"),
                "pick_rate": row.get("pick_rate"),
                "ban_rate": row.get("ban_rate"),
                "lane": row.get("lane", []),
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse mlbb.io hero statistics")
    parser.add_argument("--rank-id", type=int, default=6, help="Rank ID (6 = Mythical Glory+)")
    parser.add_argument("--timeframe-id", type=int, default=5, help="Timeframe ID (5 = Past 30 days)")
    parser.add_argument(
        "--output",
        default="../../data/raw/mlbb_io_hero_statistics_mythical_glory_30d.json",
        help="Output JSON file",
    )
    args = parser.parse_args()

    rows = fetch_hero_stats(args.rank_id, args.timeframe_id)
    result = transform(rows)

    out_path = Path(args.output)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(result)} heroes -> {out_path}")


if __name__ == "__main__":
    main()
