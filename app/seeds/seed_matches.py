"""
Seed pro-scene match data from consolidated_game_data.csv into matches + match_heroes tables.

Source: test_parse_match/data/consolidated_game_data.csv
Columns used:
    tournament_code, date, t1_picks, t1_bans, t1_result,
    t2_picks, t2_bans, t2_result, game_time_sec, tournament_stage

Usage:
    python -m app.seeds.seed_matches

Idempotent: skips already-seeded matches (matched by tournament_code + game_no + t1_name).
"""

import ast
import asyncio
import csv
from pathlib import Path

from sqlalchemy import select, text

from app.db.base import engine, async_session, Base
from app.db.models.hero import Hero
from app.db.models.match import Match
from app.db.models.match_hero import MatchHero

ROOT = Path(__file__).parents[2]
CSV_FILE = ROOT / "data" / "pro_scene" / "consolidated_game_data.csv"


def parse_tuple(raw: str) -> list[str]:
    """Parse Python tuple string like \"('Hero1', 'Hero2')\" into a list."""
    try:
        result = ast.literal_eval(raw.strip())
        if isinstance(result, tuple):
            return list(result)
        if isinstance(result, str):
            return [result]
        return list(result)
    except Exception:
        return []


def load_csv() -> list[dict]:
    rows = []
    with open(CSV_FILE, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    return rows


async def seed_matches():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        # Build hero name -> id map (lowercase)
        heroes = (await session.execute(select(Hero))).scalars().all()
        name_to_id: dict[str, int] = {h.name.lower(): h.id for h in heroes}

        rows = load_csv()

        created = 0
        skipped = 0
        hero_not_found: set[str] = set()

        for row in rows:
            tournament_code = int(row["tournament_code"])
            game_no = int(row["game_no"]) if row.get("game_no") else 0
            t1_name = row["t1_name"].strip()
            date_str = row.get("date", "")
            patch = row.get("patch_code", "").strip() or None
            game_time_sec = row.get("game_time_sec", "").strip()
            game_time_sec = int(float(game_time_sec)) if game_time_sec else None

            t1_result = row.get("t1_result", "").strip()
            winner = 1 if t1_result == "1.0" else 2  # t2 wins if t1_result is 0

            t1_picks = parse_tuple(row["t1_picks"])
            t2_picks = parse_tuple(row["t2_picks"])

            # Skip if already seeded (check by external_ref)
            existing = (await session.execute(
                select(Match).where(Match.external_ref == f"{tournament_code}_{game_no}_{t1_name}")
            )).scalar_one_or_none()

            if existing:
                skipped += 1
                continue

            match = Match(
                patch=patch,
                rank="Pro Scene",
                winner=winner,
                external_ref=f"{tournament_code}_{game_no}_{t1_name}",
            )
            session.add(match)
            await session.flush()  # get match.id

            # Add heroes for both teams
            for team_num, picks in [(1, t1_picks), (2, t2_picks)]:
                for hero_name in picks:
                    hero_id = name_to_id.get(hero_name.lower())
                    if hero_id is None:
                        hero_not_found.add(hero_name)
                        continue
                    session.add(MatchHero(
                        match_id=match.id,
                        hero_id=hero_id,
                        team=team_num,
                        role=None,  # no role data in CSV
                    ))

            created += 1

        await session.commit()

    print(f"Matches: {created} created, {skipped} skipped")
    if hero_not_found:
        print(f"Heroes not found in DB ({len(hero_not_found)}): {sorted(hero_not_found)}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_matches())
