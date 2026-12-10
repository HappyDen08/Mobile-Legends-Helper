"""
CLI: Compute counter and synergy matrices from match data.

Usage: python -m app.services.analytics.compute_all
"""

import asyncio

from app.db.base import engine, async_session, Base
from app.services.analytics.counter_matrix import save_counter_matrix
from app.services.analytics.synergy_matrix import save_synergy_matrix


async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        print("Computing counter matrix...")
        await save_counter_matrix(session, min_matches=10)

        print("Computing synergy matrix...")
        await save_synergy_matrix(session, min_matches=10)

    await engine.dispose()
    print("Done!")


if __name__ == "__main__":
    asyncio.run(main())
