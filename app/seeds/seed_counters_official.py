"""
Load hero matchups and pairings from Moonton's public stats service (the
one behind mobilelegends.com/rank) into hero_counters and hero_synergies.

Usage:
    python -m app.seeds.seed_counters_official

Replaces both tables with a fresh snapshot, so it can be re-run at any time.
Heroes the service knows and the heroes table does not are added first.
The hero ratings of that service are deliberately not used: see
app/seeds/seed_meta_tournaments.py.
"""

import asyncio
import json
import re
import urllib.request

from sqlalchemy import delete, select

from app.db.base import async_session, engine
from app.db.models.hero import Hero
from app.db.models.hero_counter import HeroCounter
from app.db.models.hero_synergy import HeroSynergy
from app.services.analytics.scoring import to_effectiveness

API = "https://api.gms.moontontech.com/api/gms/source/"
STATS_SOURCE = "2669606/2756569"  # past 7 days; 2669606/2756567 is the past day
DETAILS_SOURCE = "2669606/2756564"
# Mythical Glory+. Of all ranks its ban rates are the closest to the bans on
# the owner's draft screenshots. Others: 101 all, 5 Epic, 6 Legend, 7 Mythic,
# 8 Mythical Honor.
BIGRANK = "9"
RANK_LABEL = "Mythical Glory+ 7d"
# Ranks to take matchups and pairings from, the best first; a pair keeps the
# number of the first rank that lists it. The service lists only a hero's
# five best and five worst opponents and teammates, so one rank knows 11%
# of the pairs and these five 25%. Where two ranks list the same pair they
# agree on its sign: 648 of 653 matchups for Mythical Glory+ and Mythic.
RANKS = {"9": "Mythical Glory+", "8": "Mythical Honor", "7": "Mythic", "6": "Legend", "101": "all ranks"}

LANES = {"Jungling": "Jungle", "Exp Lane": "EXP", "Roaming": "Roaming", "Mid Lane": "Mid", "Gold Lane": "Gold"}
ROLES = {"Assassin", "Fighter", "Mage", "Marksman", "Support", "Tank"}


def fetch(source: str, filters: list[dict], least: int = 100) -> list[dict]:
    records: list[dict] = []
    # The service gives at most 500 records a page, whatever size is asked.
    for page in range(1, 21):
        body = json.dumps({"pageSize": 500, "pageIndex": page, "filters": filters}).encode()
        # The service answers 405 to Python's default client name.
        request = urllib.request.Request(
            API + source, data=body,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0", "x-lang": "en"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)["data"]
        records += [r["data"] for r in data["records"]]
        if len(records) >= data["total"]:
            break
        if not data["records"]:
            raise RuntimeError(f"source {source} gave {len(records)} of {data['total']} records")
    else:
        raise RuntimeError(f"source {source} has more than 20 pages")
    # A short answer must not wipe the table below.
    if len(records) < least:
        raise RuntimeError(f"source {source} returned only {len(records)} records")
    return records


async def add_missing_heroes(session, names: set[str]) -> None:
    known = {h.name.lower() for h in (await session.execute(select(Hero))).scalars()}
    if not {n.lower() for n in names} - known:
        return
    for record in fetch(DETAILS_SOURCE, []):
        hero = record["hero"]["data"]
        if hero["name"].lower() in known:
            continue
        roles = [r for r in hero["sortlabel"] if r]
        # The name ends up unescaped in the bot's HTML messages.
        if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]{0,39}", hero["name"]) or not set(roles) <= ROLES:
            raise ValueError(f"unexpected hero from the service: {hero['name']!r} {roles}")
        session.add(Hero(
            name=hero["name"],
            role=roles,
            lane_recc=[LANES[lane] for lane in hero["roadsortlabel"] if lane],
        ))
        print(f"  added hero {hero['name']}")
    await session.flush()


async def seed_counters_official():
    # match_type 0 is how a hero does against an opponent, 1 with a teammate.
    listed = {
        match_type: {
            rank: fetch(STATS_SOURCE, [
                {"field": "bigrank", "operator": "eq", "value": rank},
                {"field": "match_type", "operator": "eq", "value": match_type},
            ])
            for rank in RANKS
        }
        for match_type in ("0", "1")
    }
    names = {r["main_heroid"]: r["main_hero"]["data"]["name"] for r in listed["0"][BIGRANK]}

    async with async_session() as session:
        await add_missing_heroes(session, set(names.values()))
        db_id = {h.name.lower(): h.id for h in (await session.execute(select(Hero))).scalars()}
        hero_id = {api_id: db_id[name.lower()] for api_id, name in names.items()}

        def shifts(match_type: str) -> list[tuple[int, int, float, str]]:
            """(hero, other hero, shift of the hero's win rate in points,
            rank) for every pair some rank lists, once per pair. "sub_hero"
            are the five the hero wins most against or with (Lolita against
            Cyclops +9.5), "sub_hero_last" the five it wins least."""
            pairs: dict[frozenset, tuple[int, int, float, str]] = {}
            for rank, label in RANKS.items():
                for r in listed[match_type][rank]:
                    for other in r["sub_hero"] + r["sub_hero_last"]:
                        shift = other["increase_win_rate"] * 100
                        if not -100 <= shift <= 100:
                            raise ValueError(f"win-rate shift out of range: {shift}")
                        pair = (hero_id[r["main_heroid"]], hero_id[other["heroid"]])
                        pairs.setdefault(frozenset(pair), (*pair, shift, label))
            return list(pairs.values())

        await session.execute(delete(HeroCounter))
        await session.execute(delete(HeroSynergy))
        matchups, pairings = shifts("0"), shifts("1")
        for hero, other, shift, label in matchups:
            counter, countered = (hero, other) if shift > 0 else (other, hero)
            session.add(HeroCounter(
                hero_id=countered,
                counter_hero_id=counter,
                effectiveness=to_effectiveness(abs(shift)),
                notes=f"+{abs(shift):.1f}% win rate in this matchup ({label}, 7d)",
            ))
        for hero, other, shift, label in pairings:
            session.add(HeroSynergy(
                hero_id=hero,
                synergy_hero_id=other,
                score=to_effectiveness(shift),
                notes=f"{shift:+.1f}% win rate together ({label}, 7d)",
            ))

        await session.commit()
        print(f"HeroCounter: {len(matchups)} matchups, HeroSynergy: {len(pairings)} pairings ({', '.join(RANKS.values())})")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_counters_official())
