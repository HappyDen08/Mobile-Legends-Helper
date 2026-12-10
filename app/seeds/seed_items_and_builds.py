"""
Seed items (from mlbb_io_items_details.json) and hero builds (from mlbb_gg_hero_builds.json).

Items: full stats, description, image_url, auto-tagged for situational matching.
Builds: 6-item standard build per hero. First item is boots (situational slot),
        items 2-4 are core, items 5-6 are situational by role.

Usage:
    python -m app.seeds.seed_items_and_builds

Idempotent.
"""

import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.db.base import engine, async_session, Base
from app.db.models.hero import Hero
from app.db.models.item import Item
from app.db.models.build import Build

DATA_DIR = Path(__file__).parents[2] / "data" / "raw"
ITEMS_FILE = DATA_DIR / "mlbb_io_items_details.json"
BUILDS_FILE = DATA_DIR / "mlbb_gg_hero_builds.json"

# Item tags based on actual stats/passives from mlbb_io_items_details.json
# Tags used for situational build matching against enemy composition:
#   anti_physical  — reduces/negates physical damage
#   anti_magic     — reduces/negates magic damage
#   anti_heal      — reduces enemy healing/shield
#   anti_burst     — gives invincibility or damage immunity window
#   anti_cc        — reduces crowd control duration
#   anti_tank      — penetrates high armor targets
#   sustain        — lifesteal, spell vamp, HP regen
#   burst          — high burst damage output
#   attack         — physical DPS item
#   magic          — magic DPS item
#   boots          — movement item (boot slot)
#   cooldown       — reduces ability cooldown
#   crit           — critical strike focused
ITEM_TAGS: dict[str, list[str]] = {
    # ── BOOTS ────────────────────────────────────────────────────────────
    "Swift Boots":              ["boots", "attack"],           # +Attack Speed
    "Arcane Boots":             ["boots", "magic"],            # +Magic Pen
    "Magic Shoes":              ["boots", "cooldown"],         # +10% CDR
    "Demon Shoes":              ["boots", "sustain"],          # Mana restore on kill
    "Warrior Boots":            ["boots", "anti_physical"],    # +Phys Def, stacks on hit
    "Tough Boots":              ["boots", "anti_cc"],          # -25% CC duration
    "Rapid Boots":              ["boots"],                     # Fastest MS, loses speed on combat

    # ── ANTI-PHYSICAL (enemy 3+ physical / fighters / assassins) ─────────
    "Antique Cuirass":          ["anti_physical", "defense"],      # -6% Phys Dmg per skill hit (stacks x3)
    "Blade Armor":              ["anti_physical", "defense"],      # Returns 25% of Basic Attack crit dmg
    "Dominance Ice":            ["anti_physical", "anti_heal"],    # Reduces Attack Speed + healing of nearby enemies
    "Chastise Pauldron":        ["anti_physical", "defense"],      # Reduces attacker's Attack Speed & cap
    "Brute Force Breastplate":  ["anti_physical", "defense"],      # +Phys Def stacking, adaptive dmg

    # ── ANTI-MAGIC (enemy 3+ mages / burst mages) ────────────────────────
    "Athena's Shield":          ["anti_magic", "defense"],         # Absorbs magic damage burst (cooldown shield)
    "Radiant Armor":            ["anti_magic", "defense"],         # Stacks +Magic Def per magic damage hit
    "Cursed Helmet":            ["anti_magic", "defense"],         # +1200 HP + magic def; also burns nearby enemies
    "Oracle":                   ["anti_magic", "sustain"],         # +30% Shield and HP Regen received

    # ── ANTI-HEAL (enemy has Estes / Rafaela / Angela / Floryn) ─────────
    # Dominance Ice already listed above (anti_physical + anti_heal)
    "Sea Halberd":              ["anti_heal", "attack"],           # -50% shield/regen on hit (physical)
    # Note: Necklace of Durance is not in the 54 items — Sea Halberd is the physical equivalent

    # ── ANTI-BURST / SURVIVABILITY (enemy has burst assassins/mages) ─────
    "Wind of Nature":           ["anti_burst", "attack"],          # 2s physical immunity active
    "Winter Crown":             ["anti_burst", "attack"],          # 2s full immunity (frozen) active
    "Blood Wings":              ["anti_burst", "magic"],           # +Shield based on Magic Power
    "Immortality":              ["anti_burst", "defense"],         # Revive on death

    # ── ANTI-CC (enemy has heavy stuns/locks: Franco / Atlas / Tigreal) ──
    # Only Tough Boots reduces CC — listed in boots section

    # ── ANTI-TANK / PENETRATION (enemy has 2+ tanks) ─────────────────────
    "Malefic Roar":             ["anti_tank", "attack"],           # +30% Phys Pen + bonus vs high armor
    "Malefic Gun":              ["anti_tank", "attack"],           # +30% Phys Pen + attack speed
    "Divine Glaive":            ["anti_tank", "magic"],            # +40% Magic Pen + scales vs high magic def
    "Genius Wand":              ["anti_tank", "magic"],            # -Magic Def on hit (stacks x3)

    # ── MAGIC DAMAGE ──────────────────────────────────────────────────────
    "Holy Crystal":             ["magic", "burst"],                # +21–35% extra Magic Power (scales with level)
    "Lightning Truncheon":      ["magic", "burst"],                # Echo skill deals AoE magic dmg
    "Glowing Wand":             ["magic", "sustain"],              # Burns target for % HP magic dmg
    "Ice Queen Wand":           ["magic", "sustain"],              # Slow on skill hit + spell vamp
    "Starlium Scythe":          ["magic", "burst"],                # Next basic after skill deals magic dmg
    "Wishing Lantern":          ["magic", "burst"],                # Stacks on magic dmg dealt
    "Feather of Heaven":        ["magic", "attack"],               # Basic attacks deal magic dmg
    "Concentrated Energy":      ["magic", "sustain"],              # +20% Hybrid Lifesteal
    "Enchanted Talisman":       ["magic", "cooldown"],             # +20% CDR, mana regen
    "Clock of Destiny":         ["magic", "sustain"],              # Stacking HP+Magic Power
    "Flask of the Oasis":       ["magic", "sustain"],              # +12% Healing Effect
    "Fleeting Time":            ["magic", "cooldown"],             # Ult CD -30% on kill/assist

    # ── PHYSICAL DAMAGE ───────────────────────────────────────────────────
    "Blade of Despair":         ["attack", "burst"],               # +25% Phys Atk when enemy <50% HP
    "Hunter Strike":            ["attack", "burst"],               # +15 Phys Pen, -6% CDR on hit (stacks)
    "Blade of the Heptaseas":   ["attack", "burst"],               # +15 Phys Pen, burst from stealth/gap
    "Sky Piercer":              ["attack", "burst"],               # Execute enemy <threshold HP
    "Berserker's Fury":         ["attack", "crit"],                # +40% Crit Dmg, +5% Phys on crit
    "Endless Battle":           ["attack", "sustain"],             # True dmg on skill, lifesteal, CDR
    "Queen's Wings":            ["attack", "sustain"],             # -30% dmg taken when <40% HP
    "Haas' Claws":              ["attack", "sustain"],             # +20% Lifesteal, +extra on crit
    "War Axe":                  ["attack", "sustain"],             # Stacking Phys Atk in combat
    "Great Dragon Spear":       ["attack", "burst"],               # +MS after Ult, burst window
    "Corrosion Scythe":         ["attack", "sustain"],             # Slow on basic attack
    "Rose Gold Meteor":         ["attack", "anti_burst"],          # +Hybrid Defense = Lifesteal; shield at low HP

    # ── ATTACK SPEED / MARKSMAN ───────────────────────────────────────────
    "Golden Staff":             ["attack", "crit"],                # Converts Crit → Attack Speed
    "Windtalker":               ["attack", "crit"],                # AoE burst every few basics (crit)
    "Demon Hunter Sword":       ["attack", "anti_tank"],           # 8% current HP dmg — great vs tanks
    "Scarlet Phantom":          ["attack", "crit"],                # +Crit Chance + Attack Speed (not in file but referenced)

    # ── TANK / SUSTAIN ────────────────────────────────────────────────────
    "Guardian Helmet":          ["defense", "sustain"],            # +1820 HP, regen out of combat
    "Thunder Belt":             ["defense", "sustain"],            # AoE slow on basic after skill
    # Immortality already listed above (anti_burst + defense)
    # Oracle already listed above (anti_magic + sustain)
}


def infer_category(item_name: str, stats_raw: list[str]) -> str:
    """Infer item category from name and stats text."""
    name_lower = item_name.lower()
    stats_text = " ".join(stats_raw).lower()

    if "boots" in name_lower or "shoes" in name_lower:
        return "Movement"
    if any(k in stats_text for k in ["magic power", "magic damage", "spell vamp"]):
        return "Magic"
    if any(k in stats_text for k in ["physical attack", "crit", "attack speed", "physical pen", "lifesteal"]):
        return "Attack"
    if any(k in stats_text for k in ["physical defense", "magic defense", "hp", "shield"]):
        return "Defense"
    if "roam" in name_lower or "awe mask" in name_lower or "courage mask" in name_lower:
        return "Roaming"
    if "retribution" in stats_text or "jungle" in name_lower:
        return "Jungling"
    return "Other"


async def seed_items(session) -> dict[str, int]:
    """Seed items, return name→id map."""
    raw: dict = json.loads(ITEMS_FILE.read_text())

    created = 0
    updated = 0
    name_to_id: dict[str, int] = {}

    for name, data in raw.items():
        stats_list: list[str] = data.get("stats", [])
        description_list: list[str] = data.get("description", [])
        image_url: str | None = data.get("img_url")

        category = infer_category(name, stats_list)
        tags = ITEM_TAGS.get(name)

        # passive: extract from description if contains "Unique Passive"
        passive = None
        for line in description_list:
            if "Unique Passive" in line or "Unique Active" in line:
                passive = line
                break

        existing = (await session.execute(
            select(Item).where(Item.name == name)
        )).scalar_one_or_none()

        if existing:
            existing.image_url = image_url
            existing.stats = stats_list
            existing.description = description_list
            existing.passive = passive
            existing.category = category
            existing.tags = tags
            name_to_id[name] = existing.id
            updated += 1
        else:
            item = Item(
                name=name,
                category=category,
                image_url=image_url,
                stats=stats_list,
                description=description_list,
                passive=passive,
                tags=tags,
            )
            session.add(item)
            await session.flush()
            name_to_id[name] = item.id
            created += 1

    await session.commit()
    print(f"Items: {created} created, {updated} updated")
    return name_to_id


async def seed_builds(session, name_to_id: dict[str, int]):
    """Seed hero builds using item name→id map."""
    raw: dict = json.loads(BUILDS_FILE.read_text())

    heroes = (await session.execute(select(Hero))).scalars().all()
    hero_name_to_id = {h.name.lower(): h.id for h in heroes}

    created = 0
    skipped_heroes = []
    missing_items: set[str] = set()

    for hero_name, build_items in raw.items():
        hero_id = hero_name_to_id.get(hero_name.lower())
        if hero_id is None:
            skipped_heroes.append(hero_name)
            continue

        # Skip if already has a standard build
        existing = (await session.execute(
            select(Build).where(Build.hero_id == hero_id, Build.build_type == "standard")
        )).scalar_one_or_none()
        if existing:
            continue

        # Resolve item names to IDs
        item_ids: list[int] = []
        for bi in build_items:
            item_name = bi["name"]
            item_id = name_to_id.get(item_name)
            if item_id is None:
                missing_items.add(item_name)
            else:
                item_ids.append(item_id)

        # Split: items 0 = boots (or first), 1-3 = core, 4-5 = flex
        # All 6 stored as "core" — situational logic handled at query time by tags
        build = Build(
            hero_id=hero_id,
            name="Standard Build",
            build_type="standard",
            items={"core": item_ids},
        )
        session.add(build)
        created += 1

    await session.commit()
    print(f"Builds: {created} created")
    if skipped_heroes:
        print(f"  Heroes not found ({len(skipped_heroes)}): {skipped_heroes}")
    if missing_items:
        print(f"  Items not found in DB ({len(missing_items)}): {sorted(missing_items)}")


async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        name_to_id = await seed_items(session)
        await seed_builds(session, name_to_id)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
