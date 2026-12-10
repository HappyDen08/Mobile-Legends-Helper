from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.build import Build
from app.db.models.hero import Hero
from app.db.models.hero_counter import HeroCounter
from app.db.models.hero_synergy import HeroSynergy
from app.db.models.item import Item


class HeroRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_name(self, name: str) -> Hero | None:
        stmt = select(Hero).where(Hero.name.ilike(name))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_names(self, names: list[str]) -> Sequence[Hero]:
        stmt = select(Hero).where(Hero.name.in_(names))
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_counters(self, hero_ids: list[int]) -> Sequence[dict]:
        """Get heroes that counter the given hero IDs, sorted by effectiveness."""
        stmt = (
            select(HeroCounter, Hero)
            .join(Hero, HeroCounter.counter_hero_id == Hero.id)
            .where(HeroCounter.hero_id.in_(hero_ids))
            .order_by(HeroCounter.effectiveness.desc())
        )
        result = await self.session.execute(stmt)
        rows = result.all()
        return [
            {
                "counter_hero": row.Hero.name,
                "counters_hero_id": row.HeroCounter.hero_id,
                "effectiveness": row.HeroCounter.effectiveness,
                "notes": row.HeroCounter.notes,
            }
            for row in rows
        ]

    async def get_synergies(self, hero_ids: list[int]) -> Sequence[dict]:
        """Get heroes that synergize with the given hero IDs."""
        stmt = (
            select(HeroSynergy, Hero)
            .join(Hero, HeroSynergy.synergy_hero_id == Hero.id)
            .where(HeroSynergy.hero_id.in_(hero_ids))
            .order_by(HeroSynergy.score.desc())
        )
        result = await self.session.execute(stmt)
        rows = result.all()
        return [
            {
                "synergy_hero": row.Hero.name,
                "with_hero_id": row.HeroSynergy.hero_id,
                "score": row.HeroSynergy.score,
                "notes": row.HeroSynergy.notes,
            }
            for row in rows
        ]

    async def get_builds(self, hero_id: int) -> Sequence[Build]:
        stmt = select(Build).where(Build.hero_id == hero_id)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_all_heroes(self) -> Sequence[Hero]:
        stmt = select(Hero).order_by(Hero.name)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_all_items(self) -> Sequence[Item]:
        stmt = select(Item).order_by(Item.name)
        result = await self.session.execute(stmt)
        return result.scalars().all()
