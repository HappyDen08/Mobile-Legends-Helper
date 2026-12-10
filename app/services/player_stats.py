"""Store the hero statistics read from a player's statistics page."""

import difflib

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.hero import HeroRepository
from app.db.repositories.user_hero_stats import UserHeroStatsRepository


async def save_hero_stats(session: AsyncSession, user_id: int, data: dict) -> tuple[list[dict], list[str]]:
    """Save what recognize_stats read for the user. Returns the saved rows
    as {"hero", "matches", "winrate"} and the names that are no hero."""
    by_name = {h.name.lower(): h for h in await HeroRepository(session).get_all_heroes()}
    stats = UserHeroStatsRepository(session)
    saved, unknown = [], []
    for read in data["heroes"]:
        # OCR slips a letter now and then ("Hyios" for Hylos).
        close = difflib.get_close_matches(read["name"].lower(), by_name, n=1, cutoff=0.8)
        if not close:
            unknown.append(read["name"])
            continue
        hero = by_name[close[0]]
        await stats.upsert_stats(
            user_id=user_id, hero_id=hero.id, matches=read["matches"], winrate=read["winrate"], season=data["season"],
        )
        saved.append({"hero": hero.name, "matches": read["matches"], "winrate": read["winrate"]})
    return saved, unknown
