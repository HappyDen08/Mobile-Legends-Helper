"""
Load items, battle spells, emblem talents and hero builds from Moonton's
public data service into the items, spells, talents and builds tables.

Usage:
    python -m app.seeds.seed_builds_official

Replaces the tables with a fresh snapshot, so it can be re-run after a
patch. Items: every current one with its stats, passive text and tags for
situational matching. Builds: for every hero and lane, the three-item core
that Mythical Glory+ players pick most on that lane, the two runner-up cores
and every spell + emblem + talents set those are played with. The service
has a build for each of the five lanes of each hero, so off-role lanes are
covered too.
"""

import asyncio
import re

from sqlalchemy import delete, select

from app.db.base import async_session, engine
from app.db.models.build import Build
from app.db.models.hero import Hero
from app.db.models.hero_meta import HeroMeta
from app.db.models.item import Item
from app.db.models.spell import Spell
from app.db.models.talent import Talent
from app.seeds.seed_counters_official import BIGRANK, RANK_LABEL, STATS_SOURCE, fetch
from app.seeds.seed_items_and_builds import ITEM_TAGS

ITEMS_SOURCE = "2713644/2713995"
BUILDS_SOURCE = "2713644/2776688"
SPELLS_SOURCE = "2713644/2718122"  # last written 2024-08
TALENTS_SOURCE = "2713644/2718121"  # last written 2025-01
# "real_road" of a build record -> the lane names the bot offers the player.
# Checked on the spell (road 4 is 99% Retribution) and on heroes with one
# clear lane (Tigreal 3, Layla 5, Pharsa 2, Terizla 1).
LANES = {1: "Exp", 2: "Mid", 3: "Roam", 4: "Jungle", 5: "Gold"}
LANE_RECC = {"EXP": "Exp", "Mid": "Mid", "Roaming": "Roam", "Jungle": "Jungle", "Gold": "Gold"}

# The service's item list was last written on 2026-05-08: the site section
# it fed, MLBB Academy, closed that June. What the official patch notes have
# changed since is put in by hand — so far patch 2.1.88 of 2026-06-17 — as
# (part of the item name, old text, new text). Patches smaller than the
# ones posted on mobilelegends.com/news are not covered.
PATCHES = [
    ("Berserker's Fury", "+65 Extra Physical Attack", "+60 Extra Physical Attack"),
    ("Berserker's Fury", "+40% Crit Damage", "+30% Crit Damage"),
    ("Berserker's Fury", "Critical strikes grant 5% extra Physical Attack for 2s.",
     "Basic Attack crits deal extra True Damage equal to 12% of the damage before reduction."),
    ("Rapid Boots", "+65 Movement Speed", "+55 Movement Speed"),
    ("Rapid Boots", "Side Effect: Loses 20 Movement Speed for 5s upon dealing or taking damage.", ""),
    # Every roaming blessing carries this line.
    ("", "During the first 5 minutes, Minion rewards are reduced to 50% when earned alone.",
     "During the first 8 minutes, Minion rewards are reduced to 30% when earned alone."),
]
TEXT_FIELDS = ("equiptips", "equipskilldesc", *(f"equipskill{i}" for i in range(1, 8)))
SPELL_PATCHES = [("Retribution", "520 (+80*Hero Level)", "750 (+150*Hero Level)")]
# What a finished item's own stats and passive say it is good against.
TEXT_TAGS = [
    (r"reduc\w* (?:the )?(?:shield and )?hp regen", ["anti_heal"]),
    (r"reduce the attack speed", ["anti_attack_speed"]),
    (r"crit damage reduction", ["anti_crit"]),
    (r"\d+% (?:magic|physical) penetration|penetration by \d+%", ["anti_armor"]),
    (r"immune to all physical damage", ["anti_physical"]),
    (r"immune to all damage", ["anti_physical", "anti_magic"]),
]


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()


def item_tags(name: str, kind: str, stats: list[str], passive: str, finished: bool) -> list[str]:
    """The hand-made tags of the old seed where the item is still there,
    plus the ones that can be read off a finished item itself. Components
    get none: the advisor offers a tagged item as the thing to buy."""
    tags = set(ITEM_TAGS.get(name, []))
    if not finished:
        return sorted(tags)
    for pattern, told in TEXT_TAGS:
        if re.search(pattern, " ".join(stats) + " " + passive, re.IGNORECASE):
            tags.update(told)
    for stat in stats:
        # A full defence item gives 40 and more of its kind of defence; the
        # 15-20 of Oracle or Immortality is not what they are bought for.
        match = re.fullmatch(r"\+(\d+) (?:Extra )?(Physical|Magic) Defense", stat)
        if match and kind == "Defense" and int(match[1]) >= 30:
            tags.add("anti_physical" if match[2] == "Physical" else "anti_magic")
    return sorted(tags)


def apply_patches(records: list[dict], name_field: str, fields: tuple[str, ...], patches: list[tuple]) -> None:
    for name, old, new in patches:
        hits = 0
        for record in records:
            if name in record[name_field]:
                for field in fields:
                    hits += old in record[field]
                    record[field] = record[field].replace(old, new)
        # The list has been refreshed: the entry is done with or needs a look.
        if not hits:
            raise RuntimeError(f"patch matches nothing: {name!r} {old!r}")


def setups(options: list[dict], talent_name: dict[int, str]) -> list[dict]:
    """The spell + emblem + talents sets of a build's options, the most
    picked first. Options that differ only in items are one set: their pick
    rates add up and the win rate is their average weighted by picks."""
    merged: dict[tuple, list[float]] = {}
    for o in options:
        key = (
            o["battleskill"]["data"]["__data"]["skillname"],
            o["emblem"]["data"]["emblemname"],
            # A talent newer than the talent list shows as its number.
            tuple(talent_name.get(int(i), f"#{i}") for i in o["new_rune_skill"]),
        )
        total = merged.setdefault(key, [0.0, 0.0])
        total[0] += o["build_pick_rate"]
        total[1] += o["build_pick_rate"] * o["build_win_rate"]
    return [
        {"spell": spell, "emblem": emblem, "talents": list(talents),
         "pick": round(pick, 4), "win": round(wins / pick, 4) if pick else 0.0}
        for (spell, emblem, talents), (pick, wins) in sorted(merged.items(), key=lambda kv: -kv[1][0])
    ]


async def seed_builds_official():
    items = fetch(ITEMS_SOURCE, [])
    apply_patches(items, "equipname", TEXT_FIELDS, PATCHES)
    spells = [r["__data"] for r in fetch(SPELLS_SOURCE, [], least=10)]
    apply_patches(spells, "skillname", ("skilldesc",), SPELL_PATCHES)
    talents = fetch(TALENTS_SOURCE, [], least=20)
    builds = fetch(BUILDS_SOURCE, [{"field": "big_rank", "operator": "eq", "value": BIGRANK}])
    stats_filters = [
        {"field": "bigrank", "operator": "eq", "value": BIGRANK},
        {"field": "match_type", "operator": "eq", "value": "0"},
    ]
    hero_names = {r["main_heroid"]: r["main_hero"]["data"]["name"] for r in fetch(STATS_SOURCE, stats_filters)}

    async with async_session() as session:
        await session.execute(delete(Build))
        await session.execute(delete(Item))
        await session.execute(delete(Spell))
        await session.execute(delete(Talent))
        for s in spells:
            session.add(Spell(name=s["skillname"], description=_text(s["skilldesc"]), image_url=s["skillicon"]))
        talent_name = {}
        for t in talents:
            skill = t["emblemskill"]
            talent_name[int(t["giftid"])] = skill["skillname"]
            session.add(Talent(
                name=skill["skillname"], tier=int(t["gifttiers"]),
                description=_text(skill["skilldesc"]), image_url=skill["skillicon"],
            ))
        item_id = {}
        rows = []
        for e in items:
            stats = [s.strip() for s in re.split(r"<br\s*/?>", e["equiptips"]) if s.strip()]
            passive = _text(e["equipskilldesc"])
            item = Item(
                name=e["equipname"],
                category=e["equiptypename"],
                image_url=e["equipicon"],
                stats=stats,
                passive=passive or None,
                description=[_text(e[f"equipskill{i}"]) for i in range(1, 8) if len(_text(e[f"equipskill{i}"])) > 1],
                # "targetequipid" lists what an item is upgraded into.
                tags=item_tags(e["equipname"], e["equiptypename"], stats, passive,
                               finished=not e["targetequipid"].strip(";")),
            )
            session.add(item)
            await session.flush()
            item_id[e["equipid"]] = item.id
            rows.append(item)
        # As ids of this table. The service also names two ids that are not
        # in its item list.
        for e, item in zip(items, rows):
            item.upgrades_to = [item_id[int(t)] for t in e["targetequipid"].split(";") if t and int(t) in item_id]

        heroes = {h.name.lower(): h for h in (await session.execute(select(Hero))).scalars()}
        lane_shares = {m.hero_id: m.lane for m in (await session.execute(select(HeroMeta))).scalars() if m.lane}
        by_hero: dict[int, dict[str, dict]] = {}
        for record in builds:
            hero = heroes.get(hero_names.get(record["heroid"], "").lower())
            if hero is not None and record["real_road"] in LANES:
                by_hero.setdefault(hero.id, {})[LANES[record["real_road"]]] = record

        for hero in heroes.values():
            lanes = by_hero.get(hero.id, {})
            # The lane the hero is played on most: from tournaments where
            # known, otherwise the hero's usual lane.
            shares = lane_shares.get(hero.id) or {}
            usual = [LANE_RECC[lane] for lane in hero.lane_recc or [] if lane in LANE_RECC]
            main = max(shares, key=shares.get) if shares else (usual[0] if usual else None)
            for lane, record in lanes.items():
                options = sorted(record["build"], key=lambda b: -b["build_pick_rate"])
                # A core can hold an id the item list lacks: 10001, which is
                # in every build of Floryn.
                cores = [[item_id[i] for i in b["equipid"] if i in item_id] for b in options]
                best = options[0]
                played = setups(options, talent_name)
                session.add(Build(
                    hero_id=hero.id,
                    name=lane,
                    build_type="standard" if lane == main else "lane",
                    items={"core": cores[0], "alternatives": cores[1:]},
                    emblem={"type": played[0]["emblem"], "talents": played[0]["talents"]},
                    spell=played[0]["spell"],
                    setups=played,
                    notes=(f"picked in {best['build_pick_rate']:.0%} of games, "
                           f"win rate {best['build_win_rate']:.0%} ({RANK_LABEL})"),
                ))
        await session.commit()
        print(f"Spells: {len(spells)}, talents: {len(talents)}")
        print(f"Items: {len(item_id)}, builds: {sum(len(v) for v in by_hero.values())} for {len(by_hero)} heroes ({RANK_LABEL})")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_builds_official())
