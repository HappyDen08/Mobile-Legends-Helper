"""
Synergy Matrix — computes hero pair winrates within the SAME team.

For every hero pair (A, B) on the same team:
  synergy = pair_winrate / avg(solo_winrate_A, solo_winrate_B)

A synergy score > 1.0 means the pair performs better together than alone.
"""

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.match import Match
from app.db.models.match_hero import MatchHero
from app.db.models.hero_synergy import HeroSynergy


async def compute_synergy_matrix(session: AsyncSession, min_matches: int = 30) -> dict:
    """
    Compute synergy stats from match data.

    Returns: {(hero_a, hero_b): {"wins": int, "total": int, "winrate": float}}
    where hero_a < hero_b (canonical ordering to avoid duplicates).
    """
    matches = (await session.execute(select(Match))).scalars().all()

    # pair_stats[(hero_a, hero_b)] = {"wins": 0, "total": 0}
    pair_stats: dict[tuple[int, int], dict] = {}
    # solo stats for normalization
    hero_stats: dict[int, dict] = {}

    for match in matches:
        heroes_by_team: dict[int, list[int]] = {1: [], 2: []}
        for mh in match.heroes:
            heroes_by_team[mh.team].append(mh.hero_id)

        for team_num, team_heroes in heroes_by_team.items():
            won = (match.winner == team_num)

            # Track solo stats
            for h in team_heroes:
                hero_stats.setdefault(h, {"wins": 0, "total": 0})
                hero_stats[h]["total"] += 1
                if won:
                    hero_stats[h]["wins"] += 1

            # Track pair stats
            for i in range(len(team_heroes)):
                for j in range(i + 1, len(team_heroes)):
                    pair = tuple(sorted([team_heroes[i], team_heroes[j]]))
                    pair_stats.setdefault(pair, {"wins": 0, "total": 0})
                    pair_stats[pair]["total"] += 1
                    if won:
                        pair_stats[pair]["wins"] += 1

    results = {}
    for pair, stats in pair_stats.items():
        if stats["total"] >= min_matches:
            pair_wr = stats["wins"] / stats["total"] * 100
            results[pair] = {
                "wins": stats["wins"],
                "total": stats["total"],
                "winrate": round(pair_wr, 2),
            }

    return results


def winrate_to_synergy_score(pair_winrate: float) -> float:
    """
    Convert pair winrate to synergy score (1-10).
    45% = 3 (negative synergy)
    50% = 5 (neutral)
    55% = 7 (good synergy)
    60%+ = 9-10 (amazing synergy)
    """
    score = 1 + (pair_winrate - 30) * (9 / 40)
    return round(max(1.0, min(10.0, score)), 2)


async def save_synergy_matrix(session: AsyncSession, min_matches: int = 30):
    """Compute synergy matrix and save to hero_synergies table."""
    matrix = await compute_synergy_matrix(session, min_matches)

    await session.execute(delete(HeroSynergy))

    count = 0
    for (hero_a, hero_b), stats in matrix.items():
        wr = stats["winrate"]
        # Only save meaningful synergies (> 52%)
        if wr > 52:
            score = winrate_to_synergy_score(wr)
            # Save both directions for easy querying
            session.add(HeroSynergy(
                hero_id=hero_a,
                synergy_hero_id=hero_b,
                score=score,
                notes=f"Pair winrate: {wr}% over {stats['total']} matches",
            ))
            session.add(HeroSynergy(
                hero_id=hero_b,
                synergy_hero_id=hero_a,
                score=score,
                notes=f"Pair winrate: {wr}% over {stats['total']} matches",
            ))
            count += 2

    await session.commit()
    print(f"Synergy matrix: {count} synergy relationships saved")
    return count
