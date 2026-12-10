"""
CLI: Train hero embeddings from match data.

Usage: python -m app.services.analytics.train
"""

import asyncio

from app.db.base import engine, async_session, Base
from app.services.analytics.embeddings import train_and_save_embeddings


async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        print("Training hero embeddings...")
        model = await train_and_save_embeddings(session)

        # Print some examples
        print("\nExample similarities:")
        for hero in ["Ling", "Fanny", "Atlas", "Beatrix", "Chou"]:
            if hero in model.wv:
                similar = model.wv.most_similar(hero, topn=3)
                names = [f"{n} ({s:.2f})" for n, s in similar]
                print(f"  {hero} -> {', '.join(names)}")

    await engine.dispose()
    print("\nDone!")


if __name__ == "__main__":
    asyncio.run(main())
