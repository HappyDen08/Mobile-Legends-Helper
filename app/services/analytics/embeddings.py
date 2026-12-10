"""
Hero Embeddings — Word2Vec trained on match team compositions.

Each team of 5 heroes is treated as a "sentence". Word2Vec learns that heroes
appearing in the same teams frequently are "similar" (synergy vectors).

To capture counter relationships, we also create mixed sentences:
  [winner_hero_1, VERSUS, loser_hero_1, ...] to model adversarial relationships.
"""

import numpy as np
from gensim.models import Word2Vec
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.match import Match
from app.db.models.hero import Hero
from app.db.models.hero_embedding import HeroEmbedding


EMBEDDING_DIM = 64


async def prepare_training_data(session: AsyncSession) -> list[list[str]]:
    """
    Build training sentences from match data.

    Returns list of "sentences" where each sentence is a team composition.
    We create two types:
    1. Same-team sentences (heroes that play together)
    2. Cross-team sentences (winners vs losers, interleaved)
    """
    matches = (await session.execute(select(Match))).scalars().all()

    # Build hero_id -> name map
    heroes = (await session.execute(select(Hero))).scalars().all()
    id_to_name = {h.id: h.name for h in heroes}

    sentences = []

    for match in matches:
        teams: dict[int, list[str]] = {1: [], 2: []}
        for mh in match.heroes:
            name = id_to_name.get(mh.hero_id)
            if name:
                teams[mh.team].append(name)

        # Same-team sentences (for synergy learning)
        if teams[1]:
            sentences.append(teams[1])
        if teams[2]:
            sentences.append(teams[2])

        # Cross-team sentence (for matchup context)
        # Winners first, then losers — Word2Vec window captures proximity
        winning = match.winner
        losing = 2 if winning == 1 else 1
        if teams.get(winning) and teams.get(losing):
            sentences.append(teams[winning] + teams[losing])

    return sentences


def train_embeddings(sentences: list[list[str]]) -> Word2Vec:
    """Train Word2Vec model on hero composition sentences."""
    model = Word2Vec(
        sentences=sentences,
        vector_size=EMBEDDING_DIM,
        window=5,  # full team of 5
        min_count=3,  # hero must appear in at least 3 matches
        sg=1,  # Skip-gram (better for small vocab)
        epochs=50,
        workers=4,
        seed=42,
    )
    return model


async def train_and_save_embeddings(session: AsyncSession) -> Word2Vec:
    """Full pipeline: prepare data, train, save to DB."""
    sentences = await prepare_training_data(session)
    if len(sentences) < 100:
        print(f"Warning: only {len(sentences)} sentences. Need more match data for quality embeddings.")

    print(f"Training Word2Vec on {len(sentences)} sentences...")
    model = train_embeddings(sentences)

    # Save to DB
    heroes = (await session.execute(select(Hero))).scalars().all()
    name_to_id = {h.name: h.id for h in heroes}

    from sqlalchemy import delete
    await session.execute(delete(HeroEmbedding))

    saved = 0
    for hero_name in model.wv.key_to_index:
        hero_id = name_to_id.get(hero_name)
        if hero_id:
            vector = model.wv[hero_name].tolist()
            session.add(HeroEmbedding(
                hero_id=hero_id,
                vector=vector,
            ))
            saved += 1

    await session.commit()
    print(f"Saved {saved} hero embeddings ({EMBEDDING_DIM}d)")
    return model


def get_similar_heroes(model: Word2Vec, hero_name: str, topn: int = 10) -> list[tuple[str, float]]:
    """Find heroes most similar to the given hero."""
    if hero_name not in model.wv:
        return []
    return model.wv.most_similar(hero_name, topn=topn)


def team_synergy_score(model: Word2Vec, team: list[str]) -> float:
    """
    Compute team synergy as average pairwise cosine similarity.
    Higher = team heroes synergize well.
    """
    vectors = [model.wv[h] for h in team if h in model.wv]
    if len(vectors) < 2:
        return 0.0

    from itertools import combinations
    sims = []
    for v1, v2 in combinations(vectors, 2):
        cos_sim = np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-8)
        sims.append(cos_sim)

    return float(np.mean(sims))
