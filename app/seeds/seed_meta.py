"""
Seed hero meta statistics from mlbb_io_hero_statistics JSON.

Usage:
    python -m app.seeds.seed_meta

Idempotent: updates existing records, creates new ones.
"""

import asyncio
import json
from pathlib import Path

import numpy as np
from sqlalchemy import select

from app.db.base import engine, async_session, Base
from app.db.models.hero import Hero
from app.db.models.hero_meta import HeroMeta

META_FILE = Path(__file__).parents[2] / "data" / "raw" / "mlbb_io_hero_statistics_mythical_glory_30d.json"


def compute_meta_scores(entries: list[dict]) -> list[dict]:
    """Normalize stats and compute meta_score + tier for each hero."""
    win_rates = [e["win_rate"] for e in entries]
    pick_rates = [e["pick_rate"] for e in entries]
    ban_rates = [e["ban_rate"] for e in entries]

    # Min-max normalization to 0-1
    def normalize(values):
        mn, mx = min(values), max(values)
        span = mx - mn if mx != mn else 1.0
        return [(v - mn) / span for v in values]

    norm_wr = normalize(win_rates)
    norm_pr = normalize(pick_rates)
    norm_br = normalize(ban_rates)

    for i, entry in enumerate(entries):
        # Weighted formula: winrate most important, then pick, then ban (ban = contested = strong)
        score = 0.6 * norm_wr[i] + 0.3 * norm_pr[i] + 0.1 * norm_br[i]
        entry["meta_score"] = round(score, 4)

    # Assign tiers based on percentile of meta_score
    scores = sorted([e["meta_score"] for e in entries], reverse=True)
    for entry in entries:
        rank = scores.index(entry["meta_score"])
        pct = rank / len(scores)
        if pct < 0.05:
            entry["tier"] = "S+"
        elif pct < 0.15:
            entry["tier"] = "S"
        elif pct < 0.35:
            entry["tier"] = "A"
        elif pct < 0.65:
            entry["tier"] = "B"
        else:
            entry["tier"] = "C"

    return entries


async def seed_hero_meta():
    data = json.loads(META_FILE.read_text())
    data = compute_meta_scores(data)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        # Build hero name -> id map
        heroes = (await session.execute(select(Hero))).scalars().all()
        name_to_id = {h.name.lower(): h.id for h in heroes}

        created = 0
        updated = 0
        skipped = 0

        for entry in data:
            hero_name = entry["hero_name"]
            hero_id = name_to_id.get(hero_name.lower())
            if hero_id is None:
                print(f"  SKIP: hero '{hero_name}' not found in heroes table")
                skipped += 1
                continue

            # Check if exists
            existing = (await session.execute(
                select(HeroMeta).where(
                    HeroMeta.hero_id == hero_id,
                    HeroMeta.rank_tier == "Mythical Glory"
                )
            )).scalar_one_or_none()

            if existing:
                existing.win_rate = entry["win_rate"]
                existing.pick_rate = entry["pick_rate"]
                existing.ban_rate = entry["ban_rate"]
                existing.meta_score = entry["meta_score"]
                existing.tier = entry["tier"]
                existing.lane = entry.get("lane")
                updated += 1
            else:
                session.add(HeroMeta(
                    hero_id=hero_id,
                    rank_tier="Mythical Glory",
                    win_rate=entry["win_rate"],
                    pick_rate=entry["pick_rate"],
                    ban_rate=entry["ban_rate"],
                    meta_score=entry["meta_score"],
                    tier=entry["tier"],
                    lane=entry.get("lane"),
                ))
                created += 1

        await session.commit()
        print(f"HeroMeta: {created} created, {updated} updated, {skipped} skipped")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_hero_meta())
