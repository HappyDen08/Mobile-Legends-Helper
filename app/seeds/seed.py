"""
Seed script — loads heroes and items from JSON into the database.

Usage:
    python -m app.seeds.seed

Idempotent: skips records that already exist (matched by name).
"""

import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.db.base import engine, async_session, Base
from app.db.models.hero import Hero
from app.db.models.item import Item

DATA_DIR = Path(__file__).parents[2] / "data" / "raw"


async def seed_heroes(session):
    data = json.loads((DATA_DIR / "heroes.json").read_text())
    created = 0
    skipped = 0

    for entry in data:
        result = await session.execute(
            select(Hero).where(Hero.name == entry["name"])
        )
        if result.scalar_one_or_none() is not None:
            skipped += 1
            continue

        hero = Hero(
            name=entry["name"],
            role=entry.get("role"),
            lane_recc=entry.get("lane_recc"),
            full_photo=entry.get("full_photo"),
            icon=entry.get("icon"),
            stats=entry.get("stats"),
            skills=entry.get("skills"),
        )
        session.add(hero)
        created += 1

    await session.commit()
    print(f"Heroes: {created} created, {skipped} skipped (already exist)")


async def seed_items(session):
    data = json.loads((DATA_DIR / "items.json").read_text())
    created = 0
    skipped = 0

    for entry in data:
        result = await session.execute(
            select(Item).where(Item.name == entry["name"])
        )
        if result.scalar_one_or_none() is not None:
            skipped += 1
            continue

        item = Item(
            name=entry["name"],
            category=entry["category"],
            price=entry.get("price"),
            stats=entry.get("stats"),
            passive=entry.get("passive"),
            description=entry.get("description"),
            image_url=entry.get("image_url"),
        )
        session.add(item)
        created += 1

    await session.commit()
    print(f"Items: {created} created, {skipped} skipped (already exist)")


async def main():
    print("Creating tables...")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    print("Seeding database...")
    async with async_session() as session:
        await seed_heroes(session)
        await seed_items(session)

    await engine.dispose()
    print("Done!")


if __name__ == "__main__":
    asyncio.run(main())
