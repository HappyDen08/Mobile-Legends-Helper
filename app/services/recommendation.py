"""
Hero recommendation service.

The local analytics engine (scoring, Monte Carlo, explainer) finds the
candidates; a Claude model chooses among them (draft_model.py). When the
model gives no answer the engine answers alone and the reply says so.
"""

import time
from collections import Counter

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.analytics.recommender import (
    DraftRecommendationResult,
    DraftRecommender,
    HeroRecommendation,
)
from app.services.draft_model import ModelUnavailable, choose
from app.services.match_history import player_games

_recommender = DraftRecommender()
# How many of the formula's best candidates the model chooses among.
_CANDIDATES = 12
# The model's answers of the last minutes by draft, so that a second tap on
# the same draft is not paid for again: {key: (when, answer)}.
_recent: dict[tuple, tuple[float, dict]] = {}
_REMEMBER = 600.0


def _answer(result: DraftRecommendationResult, ranked: list[tuple[HeroRecommendation, list[str]]], note: str | None) -> dict:
    """The reply for the clients: `ranked` is the picks, best first, each
    with its reasons; `note` goes first when the formula answered alone."""
    top, reasons = ranked[0]
    reasons = list(reasons)
    # Which lane the pick is for comes before the reasons: it is why this
    # hero and not one for another lane the player chose.
    if result.lanes and result.ally_lanes:
        allies = ", ".join(f"{lane} ({hero})" for lane, hero in result.ally_lanes.items())
        lane = " or ".join(result.lanes)
        reasons.insert(0, (
            f"Your lanes look taken, so this is for {lane}: allies picked for {allies}" if result.lanes_taken
            else f"For {lane}: allies picked for {allies}"
        ))
    if note:
        reasons.insert(0, note)
    return {
        "recommended_hero": top.hero_name,
        "reason": ranked[0][1][0] if ranked[0][1] else "Best pick for this draft",
        "reasons": reasons,
        "roles": top.hero_roles,
        "total_score": top.total_score,
        "win_probability": top.win_probability,
        "scores_breakdown": top.scores_breakdown,
        "personalized": result.personalized,
        "outside_pool": result.outside_pool,
        "hidden_pool": result.hidden_pool,
        "lanes": result.lanes,
        "ally_lanes": result.ally_lanes,
        # Who chose among the candidates: "model" or, without it, "formula".
        "source": "formula" if note else "model",
        "alternatives": [
            {
                "hero_name": r.hero_name,
                "total_score": r.total_score,
                "win_probability": r.win_probability,
                "reasons": why,
            }
            for r, why in ranked[1:]
        ],
    }


async def get_recommendation(
    draft: dict,
    user_id: int,
    session: AsyncSession,
) -> dict:
    """
    Get hero recommendation for the current draft state.
    Returns a dict compatible with the bot handler format.
    """
    lanes = draft.get("role_needed")
    if isinstance(lanes, str):
        lanes = [lanes]
    asked = {
        "session": session,
        "ally_hero_names": draft.get("allies", []),
        "enemy_hero_names": draft.get("enemies", []),
        "player_id": user_id,
        "banned_hero_names": draft.get("bans", []),
        "lanes": list(lanes) if lanes else None,
        "tracked": dict(Counter(g["hero"] for g in await player_games(session, user_id) if g["lane"] in (lanes or ()))),
    }
    now = time.monotonic()
    key = (user_id, *(tuple(asked[name] or ()) for name in ("ally_hero_names", "enemy_hero_names", "banned_hero_names", "lanes")))
    if key in _recent and now - _recent[key][0] < _REMEMBER:
        return _recent[key][1]

    wide = await _recommender.recommend(**asked, top_n=_CANDIDATES, run_simulation=False)
    if not wide.recommendations:
        return {
            "recommended_hero": "Unknown",
            "reason": "Not enough data to make a recommendation",
            "alternatives": [],
            "reasons": [],
        }
    try:
        picks, _ = await choose(session, wide, draft, asked["tracked"])
    except ModelUnavailable as why:
        result = await _recommender.recommend(**asked, top_n=3, run_simulation=True)
        return _answer(
            result, [(r, r.reasons) for r in result.recommendations],
            note=f"Порада без моделі ({why}): героя обрано лише за формулою",
        )

    candidate = {r.hero_name: r for r in wide.recommendations}
    answer = _answer(wide, [(candidate[pick.hero], pick.reasons) for pick in picks], note=None)
    for old in [k for k, (when, _) in _recent.items() if now - when >= _REMEMBER]:
        del _recent[old]
    _recent[key] = (now, answer)
    return answer
