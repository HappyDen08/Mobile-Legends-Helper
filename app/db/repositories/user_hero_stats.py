from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.hero import Hero
from app.db.models.user_hero_stats import UserHeroStats


class UserHeroStatsRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_user_stats(self, user_id: int) -> Sequence[dict]:
        stmt = (
            select(UserHeroStats, Hero)
            .join(Hero, UserHeroStats.hero_id == Hero.id)
            .where(UserHeroStats.user_id == user_id)
            .order_by(UserHeroStats.winrate.desc())
        )
        result = await self.session.execute(stmt)
        rows = result.all()
        return [
            {
                "hero_name": row.Hero.name,
                "hero_role": row.Hero.role,
                "matches": row.UserHeroStats.matches,
                "winrate": row.UserHeroStats.winrate,
                "grade": row.UserHeroStats.grade,
            }
            for row in rows
        ]

    async def page(self, user_id: int, limit: int, offset: int) -> tuple[int, list[tuple[str, UserHeroStats]]]:
        """(how many heroes the user has statistics for, one page of them as
        (hero name, row)), the most played first, as the game lists them."""
        mine = UserHeroStats.user_id == user_id
        total = (await self.session.execute(select(func.count()).select_from(UserHeroStats).where(mine))).scalar_one()
        rows = (await self.session.execute(
            select(Hero.name, UserHeroStats)
            .join(Hero, UserHeroStats.hero_id == Hero.id)
            .where(mine)
            .order_by(UserHeroStats.matches.desc(), Hero.name)
            .limit(limit)
            .offset(offset)
        )).all()
        return total, [(name, stats) for name, stats in rows]

    async def upsert_stats(
        self,
        user_id: int,
        hero_id: int,
        matches: int,
        winrate: float,
        grade: str | None = None,
        season: bool = False,
    ) -> UserHeroStats:
        """Store all-time numbers, or the current season's when `season` is
        set; the other pair is left as it is."""
        stmt = select(UserHeroStats).where(
            UserHeroStats.user_id == user_id,
            UserHeroStats.hero_id == hero_id,
        )
        result = await self.session.execute(stmt)
        stats = result.scalar_one_or_none()

        if stats is None:
            stats = UserHeroStats(user_id=user_id, hero_id=hero_id, matches=0, winrate=0.0)
            self.session.add(stats)
        if season:
            stats.season_matches = matches
            stats.season_winrate = winrate
        else:
            stats.matches = matches
            stats.winrate = winrate
            stats.grade = grade

        await self.session.commit()
        await self.session.refresh(stats)
        return stats
