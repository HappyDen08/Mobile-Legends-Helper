"""
POST /api/draft/recommend — Hero recommendation endpoint.
"""

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import async_session
from app.services.analytics.recommender import DraftRecommender


router = APIRouter()


class DraftRequest(BaseModel):
    player_id: int | None = None
    ally_heroes: list[str] = Field(default_factory=list)
    enemy_heroes: list[str] = Field(default_factory=list)
    banned_heroes: list[str] = Field(default_factory=list)
    role_needed: str | list[str] | None = None
    top_n: int = 3
    run_simulation: bool = True


class HeroRecommendationResponse(BaseModel):
    hero_name: str
    roles: list[str]
    total_score: float
    win_probability: float | None
    reasons: list[str]
    scores_breakdown: dict


class DraftResponse(BaseModel):
    recommendations: list[HeroRecommendationResponse]
    ally_heroes: list[str]
    enemy_heroes: list[str]


@router.post("/draft/recommend", response_model=DraftResponse)
async def recommend_draft(request: DraftRequest):
    recommender = DraftRecommender()

    async with async_session() as session:
        result = await recommender.recommend(
            session=session,
            ally_hero_names=request.ally_heroes,
            enemy_hero_names=request.enemy_heroes,
            player_id=request.player_id,
            role_needed=request.role_needed,
            banned_hero_names=request.banned_heroes,
            top_n=request.top_n,
            run_simulation=request.run_simulation,
        )

    return DraftResponse(
        recommendations=[
            HeroRecommendationResponse(
                hero_name=r.hero_name,
                roles=r.hero_roles,
                total_score=r.total_score,
                win_probability=r.win_probability,
                reasons=r.reasons,
                scores_breakdown=r.scores_breakdown,
            )
            for r in result.recommendations
        ],
        ally_heroes=result.ally_heroes,
        enemy_heroes=result.enemy_heroes,
    )
