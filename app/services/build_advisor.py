"""
Situational build advisor.

Given a hero's standard build + enemy heroes,
returns the recommended build with situational item swaps explained.
"""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.build import Build
from app.db.models.hero import Hero
from app.db.models.item import Item

# Enemy composition → situational tags to prioritize
# Order matters: first match wins for each slot
_SITUATION_RULES: list[tuple[str, str, str]] = [
    # (tag, tag, reason shown to user)
    ("anti_heal",     "anti_heal",     "Enemy has a healer"),
    ("anti_physical", "anti_physical", "Enemy is physical-heavy (3+ fighters/marksmen)"),
    ("anti_magic",    "anti_magic",    "Enemy is magic-heavy (3+ mages)"),
    ("anti_burst",    "anti_burst",    "Enemy has high burst assassins/mages"),
    ("anti_cc",       "anti_cc",       "Enemy has heavy crowd control"),
    ("anti_tank",     "anti_tank",     "Enemy has 2+ tanks with high armor"),
]

# Role → damage type mapping for enemy analysis
_MAGIC_ROLES = {"Mage", "Support"}
_PHYSICAL_ROLES = {"Marksman", "Fighter", "Assassin", "Tank"}
_HEALER_HEROES = {
    "estes", "rafaela", "angela", "floryn", "mathilda",
    "diggie", "faramis", "carmilla", "minotaur",
}
_HEALER_ITEMS = {"necklace of durance", "sea halberd"}
_CC_HEROES = {
    "franco", "tigreal", "atlas", "khufra", "kaja",
    "johnson", "jawhead", "chou", "lolita", "grock",
}
_TANK_ROLES = {"Tank"}
# Situations answered by staying alive; the others are answered by hitting harder.
_DEFENSIVE = {"anti_physical", "anti_magic", "anti_attack_speed", "anti_crit", "anti_burst", "anti_cc"}
# Item categories that are boots: plain ones and their roam and jungle forms.
_BOOTS = {"Movement", "Roam", "Jungle"}
# Share of the time a magic shield like Athena's is up while the hero is
# being hit. My estimate; the item text gives the 3s it lasts, not this.
_SHIELD_UPTIME = 0.5


def _analyze_enemies(enemy_heroes: list[Hero]) -> list[str]:
    """Return list of tags that describe the enemy composition."""
    tags: list[str] = []

    magic_count = sum(
        1 for h in enemy_heroes
        if h.role and any(r in _MAGIC_ROLES for r in h.role)
    )
    physical_count = sum(
        1 for h in enemy_heroes
        if h.role and any(r in _PHYSICAL_ROLES for r in h.role)
    )
    has_healer = any(h.name.lower() in _HEALER_HEROES for h in enemy_heroes)
    has_heavy_cc = sum(
        1 for h in enemy_heroes if h.name.lower() in _CC_HEROES
    ) >= 2
    tank_count = sum(
        1 for h in enemy_heroes
        if h.role and any(r in _TANK_ROLES for r in h.role)
    )
    # Burst: assassins or 2+ mages
    burst_count = sum(
        1 for h in enemy_heroes
        if h.role and "Assassin" in h.role
    )

    if magic_count >= 3:
        tags.append("anti_magic")
    if physical_count >= 3:
        tags.append("anti_physical")
    if has_healer:
        tags.append("anti_heal")
    if has_heavy_cc:
        tags.append("anti_cc")
    if tank_count >= 2:
        tags.append("anti_tank")
    if burst_count >= 1 or magic_count >= 2:
        tags.append("anti_burst")

    return tags


def _cores(build: Build) -> list[list[int]]:
    """Item ids of the build's core and of its runner-up cores."""
    return [build.items["core"], *build.items.get("alternatives", [])]


def _stat(item: Item, name: str) -> int:
    """The number an item gives of a stat: 40 for "Physical Defense" on
    "+40 Extra Physical Defense"."""
    return sum(int(m[1]) for s in item.stats or [] if name in s and (m := re.match(r"\+(\d+)", s)))


def _effect(item: Item) -> str:
    """What the item does, in the game's own words, cut to a sentence or two."""
    text = item.passive or ", ".join(item.stats or [])
    return text if len(text) <= 220 else text[:220].rsplit(". ", 1)[0] + " …"


def _taste(hero: Hero, build: Build, builds: list[Build], by_id: dict[int, Item]) -> tuple[str | None, set[int], bool]:
    """What suits the hero: the kind of damage this build goes for ("Attack",
    "Magic", or None), the ids of every item the hero's builds use on any
    lane, and whether it fights in front and so buys armour. A tank or a
    support gets no damage kind whatever it buys: Estes builds magic items
    and Tigreal an odd one, but neither is there to deal damage."""
    kinds = [by_id[i].category for core in _cores(build) for i in core if i in by_id]
    attack, magic = kinds.count("Attack"), kinds.count("Magic")
    kind = "Attack" if attack > magic else "Magic" if magic > attack else None
    main = (hero.role or [None])[0]
    if main in ("Tank", "Support"):
        kind = None
    return kind, {i for b in builds for core in _cores(b) for i in core}, main in ("Tank", "Support", "Fighter")


def _fitting_item(
    tag: str, items: list[Item], taken: set[int], kind: str | None, favourites: set[int], armour: bool,
    boots: bool = False,
) -> Item | None:
    """The item to offer the hero for a situation: one of the hero's own
    damage kind — a fighter is not sent for a magic wand — or, for a hero
    that fights in front (`armour`), a defence item; a mage is not sent for
    a cuirass. No second pair of boots. Items the hero's builds already use
    come first; after them defence items when a front-line hero has to
    survive something, the hero's own kind otherwise."""
    fits = [
        i for i in items
        if tag in (i.tags or []) and i.id not in taken
        and (i.category == kind or (i.category == "Defense" and armour) or (i.category == "Movement" and not boots))
    ]
    first = "Defense" if armour and tag in _DEFENSIVE else kind
    return min(fits, key=lambda i: (i.id not in favourites, i.category != first, i.name), default=None)


def _match_situations(
    enemies: list[tuple[str, list[Item]]], enemy_heroes: list[Hero], kind: str | None,
) -> list[tuple[str, str]]:
    """(tag, reason) pairs from what the enemies have bought so far, for a
    hero of the given damage kind. Where their items say too little yet,
    their heroes decide, as in the draft."""
    by_hero = _analyze_enemies(enemy_heroes)
    reasons = {tag: reason for tag, _, reason in _SITUATION_RULES}

    def having(least: int, *stats: str) -> dict[str, int]:
        """Enemies whose items add up to `least` or more of the stats."""
        totals = {name: sum(_stat(i, s) for i in held for s in stats) for name, held in enemies}
        return {name: total for name, total in totals.items() if total >= least}

    specific = []
    healing = [name for name, _ in enemies if name.lower() in _HEALER_HEROES]
    healing += [f"{name} with {n}% lifesteal" for name, n in having(20, "Lifesteal", "Spell Vamp").items()]
    if healing:
        specific.append((len(healing), "anti_heal", "Enemy healing: " + ", ".join(healing)))

    # Defence against the hero's own kind of damage, once two enemies have some.
    faced = "physical" if kind == "Attack" else "magic"
    armoured = having(15, f"{faced.title()} Defense") if kind else {}
    if len(armoured) >= 2 and sum(armoured.values()) >= 60:
        built = ", ".join(f"{name} +{n}" for name, n in armoured.items())
        specific.append((len(armoured), "anti_armor", f"{len(armoured)} enemies have built {faced} defence: {built}"))

    # One marksman is in every game; two heroes living off Basic Attacks are a reason.
    fast = having(50, "Attack Speed")
    if len(fast) >= 2:
        specific.append((len(fast), "anti_attack_speed", f"{' and '.join(fast)} build attack speed"))
    crit = having(40, "Crit Chance")
    if crit:
        specific.append((len(crit), "anti_crit", f"{' and '.join(crit)} build{'s' if len(crit) == 1 else ''} crit"))
    # The more enemies a reason is about, the earlier its item comes.
    found = [(tag, reason) for _, tag, reason in sorted(specific, key=lambda entry: -entry[0])]

    # A kind of damage is worth a defence item when a third or more of the
    # enemies' damage items are of it, so a mixed team gives both: against
    # 12 attack items and 7 magic ones a "twice as many" rule said nothing.
    dealt = {
        faced: {name: n for name, held in enemies if (n := sum(i.category == category for i in held))}
        for faced, category in (("physical", "Attack"), ("magic", "Magic"))
    }
    total = sum(sum(by.values()) for by in dealt.values())
    if total < 4:
        found += [(tag, reasons[tag]) for tag in ("anti_physical", "anti_magic") if tag in by_hero]
    else:
        for faced, by in sorted(dealt.items(), key=lambda entry: -sum(entry[1].values())):
            share = sum(by.values()) / total
            builders = ", ".join(name for name, n in by.items() if n >= 2)
            if share >= 1 / 3:
                reason = f"{share:.0%} of the enemies' damage items are {faced}"
                found.append((f"anti_{faced}", reason + (f": {builders}" if builders else "")))
    return found + [(tag, reasons[tag]) for tag in ("anti_cc",) if tag in by_hero]


def _base(hero: Hero) -> tuple[float, float, float]:
    """(HP, physical defence, magic defence) of the hero itself in the
    middle of a game: halfway between its level 1 and level 15 numbers.
    The level on the scoreboard is not read."""
    levels = [(hero.stats or {}).get(key) or {} for key in ("1lvl", "15lvl")]
    # "119 (49.8%)" for a defence, "6139" for HP
    numbers = [
        [re.match(r"[\d.]+", str(level.get(field, ""))) for level in levels]
        for field in ("hp", "physical_defense", "magic_defense")
    ]
    # Two heroes have no usable numbers stored (Hirara none, Marcel "(…%)"
    # with nothing before it); an ordinary hero's stand in for them.
    if not all(n for pair in numbers for n in pair):
        return 4000.0, 50.0, 40.0
    hp, physical, magic = (sum(float(n[0]) for n in pair) / 2 for pair in numbers)
    return hp, physical, magic


def _penetration(item: Item, faced: str) -> tuple[float, float]:
    """(share, points) of "Physical" or "Magic" defence the item ignores."""
    text = " ".join(item.stats or []) + " " + (item.passive or "")
    share = re.search(rf"(\d+)% {faced} Penetration|{faced} Penetration by (\d+)%", text)
    points = re.search(rf"\+(\d+) ?{faced} Penetration", text)
    return (int(share[1] or share[2]) / 100 if share else 0.0, float(points[1]) if points else 0.0)


def _situation(hero: Hero, held: list[Item], enemies: list[tuple[str, Hero | None, list[Item]]], team_cut: bool) -> dict:
    """The match as a vector, for weighing defence items: the hero's own HP
    and defences with the items held, the share of the enemies' damage
    items that is physical and magic, how much of each defence they
    pierce, how much of the physical damage comes by Basic Attacks, by
    skills and by crits, and how much they heal. Names are kept for the
    reasons shown to the player."""
    hp, physical_defence, magic_defence = _base(hero)
    s: dict = {
        "hp": hp + sum(_stat(i, "Max HP") for i in held),
        "physical_defence": physical_defence + sum(_stat(i, "Physical Defense") for i in held),
        "magic_defence": magic_defence + sum(_stat(i, "Magic Defense") for i in held),
    }
    dealt = {
        faced: {name: n for name, _, items in enemies if (n := sum(i.category == category for i in items))}
        for faced, category in (("physical", "Attack"), ("magic", "Magic"))
    }
    total = sum(sum(by.values()) for by in dealt.values())
    for faced, by in dealt.items():
        weight = sum(by.values()) or 1
        pierce = {name: [_penetration(i, faced.title()) for i in items] for name, _, items in enemies if name in by}
        s[faced] = sum(by.values()) / total
        s[f"{faced}_dealers"] = [name for name, n in by.items() if n >= 2]
        s[f"{faced}_pen_share"] = sum(by[name] * max(p[0] for p in pierce[name]) for name in by) / weight
        s[f"{faced}_pen_points"] = sum(by[name] * sum(p[1] for p in pierce[name]) for name in by) / weight
        s[f"{faced}_piercers"] = [name for name in by if any(share or points for share, points in pierce[name])]

    physical = dealt["physical"]
    weight = sum(physical.values()) or 1
    s["basic_names"] = [
        name for name, enemy, items in enemies if name in physical
        and ((enemy and (enemy.role or [None])[0] == "Marksman") or sum(_stat(i, "Attack Speed") for i in items) >= 50)
    ]
    s["skill_names"] = [name for name in s["physical_dealers"] if name not in s["basic_names"]]
    s["crit_names"] = [
        name for name, _, items in enemies if name in physical and sum(_stat(i, "Crit Chance") for i in items) >= 40
    ]
    s["basics"] = sum(physical[name] for name in s["basic_names"]) / weight
    s["skills"] = 1 - s["basics"] if physical else 0.0
    # About half the hits of a crit build are crits.
    s["crits"] = sum(physical[name] for name in s["crit_names"]) / weight / 2
    healers = [name for name, _, _ in enemies if name.lower() in _HEALER_HEROES]
    vamps = [
        name for name, _, items in enemies
        if sum(_stat(i, "Lifesteal") + _stat(i, "Spell Vamp") for i in items) >= 20
    ]
    s["healers"] = healers + vamps
    # A healer counts for more than a carry's lifesteal, and half as much
    # when an ally already cuts healing. The weights are my estimate.
    s["healing"] = min(0.75, 0.5 * len(healers) + 0.25 * len(vamps)) * (0.5 if team_cut else 1)
    return s


def _item_vector(item: Item) -> dict[str, float]:
    """A defence item as a vector: what its stats give and what its passive
    takes off the enemies, read from the item's own text."""
    text = item.passive or ""

    def number(pattern: str) -> re.Match | None:
        return re.search(pattern, text)

    deter = number(r"attacker's Physical Damage by (\d+)%.*?up to (\d+) times")
    shield = number(r"reduces Magic Damage taken by (\d+)%")
    chastise = number(r"Attack Speed cap of the attacker to (\d+)%")
    lifebane = number(r"HP Regen of nearby enemies.*?to (\d+)%")
    return {
        "hp": _stat(item, "Max HP"),
        "physical": _stat(item, "Physical Defense"),
        "magic": _stat(item, "Magic Defense"),
        "crit_cut": _stat(item, "Crit Damage Reduction") / 100,
        "skill_cut": int(deter[1]) * int(deter[2]) / 100 if deter else 0.0,
        "magic_cut": int(shield[1]) / 100 if shield else 0.0,
        "basic_cut": 1 - int(chastise[1]) / 100 if chastise else 0.0,
        "heal_cut": 1 - int(lifebane[1]) / 100 if lifebane else 0.0,
    }


def _taken(s: dict, hp: float, physical: float, magic: float, cut_physical: float = 0.0, cut_magic: float = 0.0) -> float:
    """How much of the enemies' damage gets through per point of the hero's
    HP, in relative units. A defence of D lets 120 / (120 + D) through —
    the game's own formula, which the hero stats in the database confirm
    (119 defence is shown there as 49.8%) — after penetration is taken off."""
    through = 0.0
    for faced, defence, cut in (("physical", physical, cut_physical), ("magic", magic, cut_magic)):
        left = max(0.0, defence * (1 - s[f"{faced}_pen_share"]) - s[f"{faced}_pen_points"])
        through += s[faced] * (1 - cut) * 120 / (120 + left)
    return through / hp


def _armour_picks(items: list[Item], taken: set[int], s: dict, planned: list[Item]) -> list[tuple[Item, str]]:
    """Up to three defence items worth buying in this match, in the order
    to buy them, each with the reason. An item is weighed by how much less
    of the enemies' damage gets through per point of HP with it than
    without; cutting the enemies' healing is added on top in the same
    units. Each is weighed on top of what the hero has, of the rest of its
    core (`planned`) and of the items picked before it, so that after a
    cuirass the next one answers what is left — on a mixed team, the magic
    damage. The player is told how much longer the hero lasts."""
    def cuts(v: dict, physical: float, magic: float) -> tuple[float, float]:
        mine = v["skill_cut"] * s["skills"] + v["basic_cut"] * s["basics"] + v["crit_cut"] * s["crits"]
        return 1 - (1 - physical) * (1 - mine), 1 - (1 - magic) * (1 - v["magic_cut"] * _SHIELD_UPTIME)

    hp, physical, magic, healing = s["hp"], s["physical_defence"], s["magic_defence"], s["healing"]
    cut = (0.0, 0.0)
    for v in map(_item_vector, planned):
        hp, physical, magic, cut = hp + v["hp"], physical + v["physical"], magic + v["magic"], cuts(v, *cut)
    pool = {i: _item_vector(i) for i in items if i.category == "Defense" and not i.upgrades_to and i.id not in taken}
    picks = []
    while pool and len(picks) < 3:
        now = _taken(s, hp, physical, magic, *cut)
        weighed = []
        for candidate, v in pool.items():
            after = _taken(s, hp + v["hp"], physical + v["physical"], magic + v["magic"], *cuts(v, *cut))
            weighed.append((1 - after / now + v["heal_cut"] * healing, candidate.name, candidate, after))
        worth, _, item, after = max(weighed, key=lambda entry: entry[:2])
        if worth < 0.05:
            break
        v = pool.pop(item)
        gives = [f"+{v[key]:.0f} {label}" for key, label in (("physical", "physical defence"), ("magic", "magic defence"), ("hp", "HP")) if v[key]]
        why = [f"you outlast their damage about {now / after - 1:.0%} longer ({', '.join(gives)})"]
        if v["heal_cut"] and healing:
            why.append(f"cuts the healing of {', '.join(s['healers'])}")
            healing = 0.0
        if v["skill_cut"] and s["skill_names"]:
            why.append(f"takes up to {v['skill_cut']:.0%} off the physical skill damage of {', '.join(s['skill_names'])}")
        if v["basic_cut"] and s["basic_names"]:
            why.append(f"slows the attacks of {', '.join(s['basic_names'])}")
        if v["crit_cut"] and s["crit_names"]:
            why.append(f"softens the crits of {', '.join(s['crit_names'])}")
        if v["magic_cut"] and s["magic_dealers"]:
            why.append(f"its shield takes {v['magic_cut']:.0%} off the magic damage of {', '.join(s['magic_dealers'])}")
        picks.append((item, "; ".join(why)))
        hp, physical, magic, cut = hp + v["hp"], physical + v["physical"], magic + v["magic"], cuts(v, *cut)
    return picks


def _toughness_line(s: dict) -> str:
    """The numbers the defence items were weighed with, for the player."""
    line = (
        f"You: {s['physical_defence']:.0f} physical and {s['magic_defence']:.0f} magic defence, {s['hp']:.0f} HP "
        f"(the hero at mid level plus your items). Their damage items: {s['physical']:.0%} physical, {s['magic']:.0%} magic."
    )
    for faced in ("physical", "magic"):
        if s[f"{faced}_piercers"]:
            pierced = " and ".join(
                text for text in (
                    f"{s[f'{faced}_pen_share']:.0%}" if s[f"{faced}_pen_share"] else "",
                    f"{s[f'{faced}_pen_points']:.0f} points" if s[f"{faced}_pen_points"] else "",
                ) if text
            )
            line += f" {faced.title()} penetration, averaged over their {faced} damage: {pierced} ({', '.join(s[f'{faced}_piercers'])})."
    return line


def _started(
    parts: list[Item], options: list[tuple[int, str]], held: set[int], by_id: dict[int, Item],
) -> tuple[int, str] | None:
    """The item a bought component says to finish first: (item id, reason),
    or None. The most telling component decides — Dreadnaught Armor builds
    only into Antique Cuirass, a Vitality Crystal into nineteen items. It
    points at the first of `options` it is a part of or, when it builds into
    one item only, at that item even if the build does not have it."""
    def goals(part: Item) -> set[int]:
        seen, queue = set(), list(part.upgrades_to)
        while queue:
            i = queue.pop()
            if i not in seen:
                seen.add(i)
                queue += by_id[i].upgrades_to or []
        return {i for i in seen if not by_id[i].upgrades_to} - held

    for goal, part in sorted(((goals(p), p) for p in parts), key=lambda pair: len(pair[0])):
        option = next((o for o in options if o[0] in goal), None)
        if option:
            return option[0], f"{option[1]}; you already hold {part.name}, a part of it"
        if len(goal) == 1:
            return goal.pop(), f"you already hold {part.name}, which builds only into it"
    return None


def setup_lines(setups: list[dict]) -> list[str]:
    """One plain-text line per spell + emblem + talents set of a build."""
    return [
        f"{s['spell']}, {s['emblem']} emblem: {', '.join(s['talents'])} — {s['pick']:.0%} pick, {s['win']:.0%} win"
        for s in setups
    ]


async def get_hero_build(
    session: AsyncSession,
    hero_id: int,
    enemy_hero_names: list[str],
    lane: str | None = None,
) -> dict | None:
    """
    Returns recommended build for hero_id given enemy composition: the build
    of `lane` when there is one, otherwise the hero's usual build.

    Result dict:
    {
        "lane": ..., "spell": ..., "emblem": ..., "talents": [...], "notes": ...,
        "setups": [every spell + emblem + talents set, the most picked first],
        "core_items": [{"name": ..., "image_url": ..., "stats": [...]}],
        "situational_items": [{"name": ..., "image_url": ..., "reason": ...}],
    }
    """
    builds = (await session.execute(select(Build).where(Build.hero_id == hero_id))).scalars().all()
    build = next((b for b in builds if b.name == lane), None) or next(
        (b for b in builds if b.build_type == "standard"), None
    )

    if build is None:
        return None

    core_ids: list[int] = build.items.get("core", [])
    if not core_ids:
        return None

    # Load core items
    core_items_rows = (await session.execute(
        select(Item).where(Item.id.in_(core_ids))
    )).scalars().all()

    # Preserve order
    id_to_item = {item.id: item for item in core_items_rows}
    core_items = [id_to_item[i] for i in core_ids if i in id_to_item]

    # Load enemy heroes for composition analysis
    enemy_heroes: list[Hero] = []
    if enemy_hero_names:
        enemy_heroes = (await session.execute(
            select(Hero).where(
                Hero.name.in_([n.title() for n in enemy_hero_names] + enemy_hero_names)
            )
        )).scalars().all()

    situation_tags = _analyze_enemies(enemy_heroes)

    # One item per situation, not already in core and fitting the hero
    situational: list[dict] = []
    used_item_ids = set(core_ids)
    items = (await session.execute(select(Item))).scalars().all()
    kind, favourites, armour = _taste(await session.get(Hero, hero_id), build, builds, {i.id: i for i in items})

    for tag in situation_tags:
        # Find rule description
        reason = next((r for t, _, r in _SITUATION_RULES if t == tag), tag)
        item = _fitting_item(tag, items, used_item_ids, kind, favourites, armour)
        if item is not None:
            situational.append({
                "name": item.name,
                "image_url": item.image_url,
                "stats": item.stats or [],
                "reason": reason,
            })
            used_item_ids.add(item.id)

    return {
        "lane": build.name,
        "spell": build.spell,
        "emblem": (build.emblem or {}).get("type"),
        "talents": (build.emblem or {}).get("talents") or [],
        "setups": build.setups or [],
        "notes": build.notes,
        "core_items": [
            {
                "name": item.name,
                "image_url": item.image_url,
                "stats": item.stats or [],
            }
            for item in core_items
        ],
        "situational_items": situational,
    }


async def advise_next_item(session: AsyncSession, match: dict) -> dict | None:
    """
    What to buy next on the player's hero, from a scoreboard read by
    recognize_match. None when the player's row is unknown or the hero has
    no builds.

    Result: {"hero", "lane", "core": [(item name, already bought)],
    "next": {"name", "reason", "effect"} or None, "sell": {"name", "reason"}
    of the held item "next" should replace when six slots are taken, else
    None, "situational": the same
    dicts without the one given as "next", "toughness": for a front-line
    hero the numbers its defence items were weighed with, as a sentence,
    else None, "full": [(item name, already
    bought)] — the finished items held plus what to add, six slots in all —,
    "boots": whether a finished pair is held (one slot is left for it when
    not), "setups": as in get_hero_build, "candidates": up to eight items
    worth buying next, "next" first, as {"name", "reason", "effect"}}.
    An item the player already holds a component of comes first.
    """
    if match["you"] is None:
        return None
    players = match["players"]
    own = players[match["you"]]
    heroes = {h.name.lower(): h for h in (await session.execute(select(Hero))).scalars()}
    hero = heroes.get(own["hero"].lower())
    builds = (await session.execute(select(Build).where(Build.hero_id == hero.id))).scalars().all() if hero else []
    if not builds:
        return None
    items = (await session.execute(select(Item))).scalars().all()
    by_id, by_name = {i.id: i for i in items}, {i.name: i for i in items}

    def held_by(player: dict) -> list[Item]:
        return [by_name[name] for name in player["items"] if name in by_name]

    held = {i.id for i in held_by(own)}
    kinds = {i.category for i in held_by(own)}
    # Jungle or roam boots and Retribution give the lane away; without them
    # it is the lane whose build the player's items follow most.
    lane = "Jungle" if "Jungle" in kinds or own["spell"] == "Retribution" else "Roam" if "Roam" in kinds else None
    build = next((b for b in builds if b.name == lane), None) or max(
        builds, key=lambda b: (max(len(held & set(core)) for core in _cores(b)), b.build_type == "standard")
    )
    # Of the build's three cores, the one the player has started; the most
    # popular one when none is.
    core = max(_cores(build), key=lambda ids: len(held & set(ids)))
    kind, favourites, armour = _taste(hero, build, builds, by_id)

    enemies = [(p["hero"], heroes.get(p["hero"].lower()), held_by(p)) for p in players if p["enemy"]]
    situations = _match_situations(
        [(name, bought) for name, _, bought in enemies], [enemy for _, enemy, _ in enemies if enemy], kind,
    )
    team_cut = [
        f"{p['hero']} has {i.name}" for p in players if not p["enemy"] and p is not own
        for i in held_by(p) if "anti_heal" in (i.tags or [])
    ]
    # A hero that fights in front gets its defence items weighed against
    # this match instead of picked by tag; the tags keep what is answered by
    # hitting harder. Under four damage items the enemies say too little.
    weighed = None
    threats = {tag for tag, _ in situations}
    if armour and sum(i.category in ("Attack", "Magic") for _, _, bought in enemies for i in bought) >= 4:
        weighed = _situation(hero, held_by(own), enemies, bool(team_cut))
        situations = [(tag, why) for tag, why in situations if tag not in _DEFENSIVE and (kind or tag != "anti_heal")]
    taken = held | set(core)
    against: list[tuple[int, str]] = []
    for tag, reason in situations:
        item = _fitting_item(tag, items, taken, kind, favourites, armour, boots=bool(kinds & _BOOTS))
        if item is None:
            continue
        if tag == "anti_heal":
            reason += f". On your team: {', '.join(team_cut) or 'no anti-heal yet'}"
        against.append((item.id, reason))
        taken.add(item.id)
    planned = [by_id[i] for i in core if i not in held]
    for item, reason in _armour_picks(items, taken, weighed, planned) if weighed else []:
        against.append((item.id, reason))
        taken.add(item.id)

    # In the order the advice names them: the rest of the core, the items
    # against the enemies, then what the build's other cores add.
    options = [(i, "next in the core of the build") for i in core if i not in held] + against
    options += [
        (i, f"a common pick on {hero.name} on this lane") for ids in _cores(build) for i in ids if i not in taken
    ]
    parts = [i for i in held_by(own) if i.upgrades_to]
    started = _started(parts, options, held, by_id)
    pick = started or (options[0] if options else None)

    def named(option: tuple[int, str]) -> dict:
        return {"name": by_id[option[0]].name, "reason": option[1], "effect": _effect(by_id[option[0]])}

    # The finished items stay; the rest of the six slots goes to the advice
    # in its order, one of them to boots when there is no finished pair yet.
    kept = [i for i in held_by(own) if not i.upgrades_to]
    boots = any(i.category in _BOOTS for i in kept)
    plan = list(dict.fromkeys(([pick[0]] if pick else []) + [i for i, _ in options]))
    full = [(i.name, True) for i in kept] + [(by_id[i].name, False) for i in plan[: max(0, 6 - len(kept) - (not boots))]]

    # With six slots taken the next item replaces the held one that matters
    # least here: the earliest bought (slots are in purchase order; no item
    # prices are stored) in none of the lane's cores that answers nothing
    # the enemies do, else the boots. Finishing a held component frees its
    # own slot. With every item needed there is nothing to buy.
    sell = None
    if pick and not started and len(held_by(own)) >= 6:
        needed = {i for ids in _cores(build) for i in ids}
        spare = [
            i for i in held_by(own)
            if i.id not in needed and i.category not in _BOOTS and not set(i.tags or []) & threats
        ]
        if spare:
            item = spare[0]
            sell = {"name": item.name, "reason": f"not in the {build.name} builds of {hero.name} and answers nothing on this enemy team"}
        elif item := next((i for i in kept if i.category in _BOOTS), None):
            sell = {"name": item.name, "reason": "every other item is in the build or answers the enemies; with six items boots matter least"}
        if sell:
            full = [(i.name, True) for i in kept if i is not item] + [(by_id[pick[0]].name, False)]
            boots = True
        else:
            pick = None
    first: dict[int, tuple[int, str]] = {}
    for option in ([pick] if pick else []) + options:
        first.setdefault(option[0], option)
    candidates = list(first.values())

    return {
        "hero": hero.name,
        "lane": build.name,
        "core": [(by_id[i].name, i in held) for i in core],
        "next": named(pick) if pick else None,
        "sell": sell,
        "situational": [named(o) for o in against if not pick or o[0] != pick[0]],
        "toughness": _toughness_line(weighed) if weighed else None,
        "full": full,
        "boots": boots,
        "setups": build.setups or [],
        "candidates": [named(o) for o in candidates[:8]],
    }
