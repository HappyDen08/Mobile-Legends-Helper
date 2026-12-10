"""
Seed hero meta statistics from pro-scene 2025/2026 CSV data.

Source: test_parse_match/data/2025_2026_hero_bpw_table.csv
Fields used: hero_name, full_ban_rate, full_pick_rate, full_win_rate

Usage:
    python -m app.seeds.seed_meta_pro

Idempotent: updates existing records, creates new ones.
"""

import asyncio
import csv
from pathlib import Path

from sqlalchemy import select

from app.db.base import engine, async_session, Base
from app.db.models.hero import Hero
from app.db.models.hero_meta import HeroMeta

ROOT = Path(__file__).parents[2]
CSV_FILE = ROOT / "data" / "pro_scene" / "2025_2026_hero_bpw_table.csv"
RANK_TIER = "Pro Scene 2025/2026"


def load_csv() -> list[dict]:
    rows = []
    with open(CSV_FILE, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append({
                "hero_name": row["hero_name"].strip(),
                "ban_rate": float(row["full_ban_rate"]),
                "pick_rate": float(row["full_pick_rate"]),
                "win_rate": float(row["full_win_rate"]),
            })
    return rows


def compute_meta_scores(entries: list[dict]) -> list[dict]:
    win_rates = [e["win_rate"] for e in entries]
    pick_rates = [e["pick_rate"] for e in entries]
    ban_rates = [e["ban_rate"] for e in entries]

    def normalize(values):
        mn, mx = min(values), max(values)
        span = mx - mn if mx != mn else 1.0
        return [(v - mn) / span for v in values]

    norm_wr = normalize(win_rates)
    norm_pr = normalize(pick_rates)
    norm_br = normalize(ban_rates)

    for i, entry in enumerate(entries):
        score = 0.6 * norm_wr[i] + 0.3 * norm_pr[i] + 0.1 * norm_br[i]
        entry["meta_score"] = round(score, 4)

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


async def seed_hero_meta_pro():
    data = load_csv()
    data = compute_meta_scores(data)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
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

            existing = (await session.execute(
                select(HeroMeta).where(
                    HeroMeta.hero_id == hero_id,
                    HeroMeta.rank_tier == RANK_TIER,
                )
            )).scalar_one_or_none()

            if existing:
                existing.win_rate = entry["win_rate"]
                existing.pick_rate = entry["pick_rate"]
                existing.ban_rate = entry["ban_rate"]
                existing.meta_score = entry["meta_score"]
                existing.tier = entry["tier"]
                updated += 1
            else:
                session.add(HeroMeta(
                    hero_id=hero_id,
                    rank_tier=RANK_TIER,
                    win_rate=entry["win_rate"],
                    pick_rate=entry["pick_rate"],
                    ban_rate=entry["ban_rate"],
                    meta_score=entry["meta_score"],
                    tier=entry["tier"],
                ))
                created += 1

        await session.commit()
        print(f"HeroMeta (Pro Scene): {created} created, {updated} updated, {skipped} skipped")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_hero_meta_pro())
