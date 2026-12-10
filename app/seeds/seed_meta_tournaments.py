"""
Build hero_meta from tournament play, newer tournaments counting for more.

Usage:
    python -m app.seeds.seed_meta_tournaments

Every tournament is one file in data/pro_scene/tournaments/ with picks, bans
and wins per hero. The three official league sites below publish such a
table for their current season only, so each run stores what they show
now and the folder grows season by season. Ranked statistics are not used:
win trading inflates them (Sun: 58% ban rate in ranked, not picked or banned
once in 556 league games).
"""

import asyncio
import difflib
import json
import re
import urllib.request
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import delete, select

from app.db.base import async_session, engine
from app.db.models.hero import Hero
from app.db.models.hero_meta import HeroMeta

STORE = Path(__file__).parents[2] / "data" / "pro_scene" / "tournaments"
LEAGUES = {
    "MPL Indonesia": "https://id-mpl.com/statistics",
    "MPL Philippines": "https://ph-mpl.com/data",
    "MPL Malaysia": "https://my.mpl.mobilelegends.com/",
}
# A tournament this many days old counts half as much as one played today.
HALF_LIFE_DAYS = 120
MIN_LANE_GAMES = 10
# Lane labels of the league pages -> the lane names the bot offers the player.
LANES = {"EXP": "Exp", "GOLD": "Gold", "JUNGLE": "Jungle", "MID": "Mid", "ROAM": "Roam"}


def _key(name: str) -> str:
    """Sites and files spell names differently (Yi Sun-shin / Yi Sun-Shin)."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.tables[-1].append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def lane_usage(tables: list[list[list[str]]]) -> dict[str, dict[str, int]]:
    """{hero: {lane: games}}: on which lanes the league's players used a hero.
    A page gives it when it lists every player's lane and, per hero, who
    played it how often. This is what shows the off-role picks (Freya on the
    gold lane, Atlas on the EXP lane) that a hero's class does not."""
    lane_of: dict[str, str] = {}
    pools: list[list[str]] = []
    for table in tables:
        head = [cell.lower() for cell in table[0]] if table else []
        if head[:2] == ["player", "lanes"]:
            lane_of.update({_key(row[0]): LANES[row[1]] for row in table[1:] if len(row) > 1 and row[1] in LANES})
        elif head == ["hero", "total", "players"]:
            pools = [row for row in table[1:] if len(row) == 3]
    usage: dict[str, dict[str, int]] = {}
    for hero, _, players in pools:
        for player, games in re.findall(r"[A-Za-z0-9]+ - (.+?) (\d+) \d+%", players):
            # The two tables spell some nicknames differently (Kevinn / Kevin).
            match = difflib.get_close_matches(_key(player), lane_of, n=1, cutoff=0.8)
            if match:
                lane = lane_of[match[0]]
                usage.setdefault(hero, {})[lane] = usage.get(hero, {}).get(lane, 0) + int(games)
    return usage


def fetch_league(url: str) -> tuple[dict[str, list[int]], dict[str, dict[str, int]]]:
    """({hero: [picks, bans, wins]}, lane usage) from a league statistics page."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        parser = _Tables()
        parser.feed(response.read().decode("utf-8", "replace"))
    for table in parser.tables:
        head = [cell.lower() for cell in table[0]] if table else []
        if {"hero", "pick", "ban", "win"} <= set(head):
            columns = [head.index(name) for name in ("hero", "pick", "ban", "win")]
            heroes = {
                row[columns[0]]: [int(row[i]) for i in columns[1:]]
                for row in table[1:]
                if len(row) == len(head) and all(row[i].isdigit() for i in columns[1:])
            }
            if len(heroes) >= 100:
                return heroes, lane_usage(parser.tables)
    raise RuntimeError(f"no hero table found at {url}")


def store_league(name: str, heroes: dict[str, list[int]], lanes: dict[str, dict[str, int]]) -> None:
    """Keep the league's current season as one file. When the site starts a
    new season its counts drop, and the finished season is set aside under
    its last date instead of being overwritten."""
    path = STORE / f"live_{name.lower().replace(' ', '_')}.json"
    games = sum(counts[0] for counts in heroes.values()) // 10
    today = datetime.now(UTC).date().isoformat()
    if path.exists():
        old = json.loads(path.read_text())
        if old["heroes"] == heroes and old.get("lanes", {}) == lanes:
            return
        if old["games"] > games:
            path.rename(path.with_name(f"{old['date']}_{path.name.removeprefix('live_')}"))
    season = {"name": name, "date": today, "games": games, "heroes": heroes, "lanes": lanes}
    path.write_text(json.dumps(season, ensure_ascii=False, indent=1))
    print(f"  {name}: {games} games stored, lanes known for {len(lanes)} heroes")


def aggregate() -> dict[str, dict]:
    """Recency-weighted picks, bans and wins per hero key (letters only)."""
    tournaments = [json.loads(p.read_text()) for p in sorted(STORE.glob("*.json"))]
    today = datetime.now(UTC).date()
    for t in tournaments:
        t["weight"] = 0.5 ** ((today - date.fromisoformat(t["date"])).days / HALF_LIFE_DAYS)
    stats: dict[str, dict] = {}
    for t in tournaments:
        for hero, (pick, ban, win) in t["heroes"].items():
            s = stats.setdefault(_key(hero), {"pick": 0.0, "ban": 0.0, "win": 0.0, "first": None, "lanes": {}})
            s["pick"] += t["weight"] * pick
            s["ban"] += t["weight"] * ban
            s["win"] += t["weight"] * win
            if pick + ban and (s["first"] is None or t["date"] < s["first"]):
                s["first"] = t["date"]
            for lane, games in t.get("lanes", {}).get(hero, {}).items():
                s["lanes"][lane] = s["lanes"].get(lane, 0.0) + t["weight"] * games
    for s in stats.values():
        # Share of a hero's games per lane. One or two games on a lane are
        # not a pattern yet and are left out.
        # A hero with a handful of games in all gets no shares, so that the
        # bot keeps its usual lanes: Estes had two of three games credited
        # to a mid player and came out as a mid hero.
        played = sum(s["lanes"].values())
        s["lanes"] = {} if played < MIN_LANE_GAMES else {
            lane: round(g / played, 3) for lane, g in s["lanes"].items() if g >= 2 and g / played >= 0.1
        }
        # A hero released later is measured against the games played since
        # it first showed up, not against tournaments it could not be in.
        games = sum(t["weight"] * t["games"] for t in tournaments if s["first"] and t["date"] >= s["first"])
        s["pick_rate"] = s["pick"] / games if games else 0.0
        s["ban_rate"] = s["ban"] / games if games else 0.0
        # With few picks the win rate is pulled towards 50%: two wins in two
        # games must not outrank 55% over a hundred.
        s["win_rate"] = (s["win"] + 5) / (s["pick"] + 10)
    print(f"  {len(tournaments)} tournaments, {sum(t['games'] for t in tournaments)} games, "
          f"{sum(t['weight'] * t['games'] for t in tournaments):.0f} after weighting by age")
    return stats


async def seed_meta_tournaments():
    STORE.mkdir(parents=True, exist_ok=True)
    for name, url in LEAGUES.items():
        store_league(name, *fetch_league(url))
    stats = aggregate()

    top_presence = max(s["pick_rate"] + s["ban_rate"] for s in stats.values())
    low, high = min(s["win_rate"] for s in stats.values()), max(s["win_rate"] for s in stats.values())
    for s in stats.values():
        # How often pros pick or ban a hero says more than its win rate.
        s["score"] = 0.7 * (s["pick_rate"] + s["ban_rate"]) / top_presence + 0.3 * (s["win_rate"] - low) / (high - low)
    ranked = sorted(stats, key=lambda key: -stats[key]["score"])
    for place, key in enumerate(ranked):
        share = place / len(ranked)
        stats[key]["tier"] = "S+" if share < 0.05 else "S" if share < 0.15 else "A" if share < 0.35 else "B" if share < 0.65 else "C"

    async with async_session() as session:
        heroes = {_key(h.name): h for h in (await session.execute(select(Hero))).scalars()}
        unknown = sorted(set(stats) - set(heroes))
        if unknown:
            print(f"  not in the heroes table, skipped: {unknown} (run seed_counters_official to add new heroes)")
        await session.execute(delete(HeroMeta))
        for key, hero in heroes.items():
            s = stats.get(key)
            if s is None:
                continue
            session.add(HeroMeta(
                hero_id=hero.id,
                rank_tier="Tournaments",
                win_rate=round(s["win_rate"] * 100, 2),
                pick_rate=round(s["pick_rate"] * 100, 2),
                ban_rate=round(s["ban_rate"] * 100, 2),
                meta_score=round(s["score"], 4),
                tier=s["tier"],
                lane=s["lanes"] or None,
            ))
        await session.commit()
        print(f"HeroMeta: {len(set(stats) & set(heroes))} heroes from tournaments")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_meta_tournaments())
