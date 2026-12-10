"""
Counter Matrix — computes hero vs hero winrates from match data.

For every hero pair (A, B) where A is on the winning team and B on the losing team:
  A counters B = wins_against / total_matchups

The effectiveness score (1-10) is derived from the winrate deviation from 50%.
"""

import numpy as np
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.match import Match
from app.db.models.match_hero import MatchHero
from app.db.models.hero import Hero
from app.db.models.hero_counter import HeroCounter


async def compute_counter_matrix(session: AsyncSession, min_matches: int = 30) -> dict:
    """
    Compute counter relationships from match data.

    Returns: {(hero_a_id, hero_b_id): {"wins": int, "total": int, "winrate": float}}
    """
    # Fetch all matches with heroes
    matches = (await session.execute(
        select(Match).options()
    )).scalars().all()

    # matchup_stats[hero_a][hero_b] = {"wins": 0, "total": 0}
    # hero_a and hero_b were on OPPOSING teams
    matchup_stats: dict[int, dict[int, dict]] = {}

    for match in matches:
        heroes_by_team: dict[int, list[int]] = {1: [], 2: []}
        for mh in match.heroes:
            heroes_by_team[mh.team].append(mh.hero_id)

        winning_team = match.winner
        losing_team = 2 if winning_team == 1 else 1

        winners = heroes_by_team.get(winning_team, [])
        losers = heroes_by_team.get(losing_team, [])

        # For each matchup pair across teams
        for w in winners:
            for l in losers:
                # w vs l: w won
                matchup_stats.setdefault(w, {}).setdefault(l, {"wins": 0, "total": 0})
                matchup_stats[w][l]["wins"] += 1
                matchup_stats[w][l]["total"] += 1

                # l vs w: l lost
                matchup_stats.setdefault(l, {}).setdefault(w, {"wins": 0, "total": 0})
                matchup_stats[l][w]["total"] += 1

    # Compute winrates and filter by min_matches
    results = {}
    for hero_a, opponents in matchup_stats.items():
        for hero_b, stats in opponents.items():
            if stats["total"] >= min_matches:
                wr = stats["wins"] / stats["total"] * 100
                results[(hero_a, hero_b)] = {
                    "wins": stats["wins"],
                    "total": stats["total"],
                    "winrate": round(wr, 2),
                }

    return results


def winrate_to_effectiveness(winrate: float) -> float:
    """
    Convert winrate (0-100) to effectiveness score (1-10).
    50% winrate = 5.0 (neutral)
    60%+ = 7-10 (strong counter)
    40%- = 1-3 (gets countered)
    """
    # Linear mapping: 30% -> 1, 50% -> 5, 70% -> 10
    score = 1 + (winrate - 30) * (9 / 40)
    return round(max(1.0, min(10.0, score)), 2)


async def save_counter_matrix(session: AsyncSession, min_matches: int = 30):
    """Compute counter matrix and save to hero_counters table."""
    matrix = await compute_counter_matrix(session, min_matches)

    # Clear existing computed counters
    from sqlalchemy import delete
    await session.execute(delete(HeroCounter))

    count = 0
    for (hero_a, hero_b), stats in matrix.items():
        wr = stats["winrate"]
        # Only save if hero_a has > 52% winrate against hero_b (meaningful counter)
        if wr > 52:
            effectiveness = winrate_to_effectiveness(wr)
            session.add(HeroCounter(
                hero_id=hero_b,  # hero_b gets countered
                counter_hero_id=hero_a,  # by hero_a
                effectiveness=effectiveness,
                notes=f"Winrate: {wr}% over {stats['total']} matches",
            ))
            count += 1

    await session.commit()
    print(f"Counter matrix: {count} counter relationships saved")
    return count
