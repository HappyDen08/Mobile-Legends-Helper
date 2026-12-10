"""
get_recommendation: what it asks of the recommender and of the model, and
how it reports the answer. Both are replaced by stand-ins — the recommender
reads the database, the model is a paid API.
"""

from types import SimpleNamespace

import pytest

from app.services import recommendation
from app.services.analytics.recommender import (
    DraftRecommendationResult,
    HeroRecommendation,
)
from app.services.draft_model import ModelPick, ModelUnavailable
from app.services.recommendation import get_recommendation


def pick(name: str, score: float) -> HeroRecommendation:
    return HeroRecommendation(
        hero_id=1, hero_name=name, hero_roles=["Assassin"], total_score=score, win_probability=None,
        reasons=[f"{name} fits", "second reason"], scores_breakdown={"meta": score},
    )


def found(*names: str, **more) -> DraftRecommendationResult:
    return DraftRecommendationResult(
        recommendations=[pick(name, 0.9 - 0.1 * i) for i, name in enumerate(names)],
        ally_heroes=[], enemy_heroes=[], **more,
    )


@pytest.fixture
def recommender(monkeypatch):
    """Stands in for the recommender: .calls is what it was asked, in
    order, .answer what it returns."""

    class Stub:
        def __init__(self):
            self.calls = []
            self.answer = found("Lancelot", "Fanny", "Ling")

        async def recommend(self, **asked):
            self.calls.append(asked)
            return self.answer

    stub = Stub()
    monkeypatch.setattr(recommendation, "_recommender", stub)
    monkeypatch.setattr(recommendation, "_recent", {})
    monkeypatch.setattr(recommendation, "player_games", games)
    return stub


async def games(session, user_id):
    """The player's tracked games, as match_history gives them."""
    return [
        {"hero": "Kalea", "lane": "Jungle"}, {"hero": "Kalea", "lane": "Jungle"},
        {"hero": "Kalea", "lane": "Roam"}, {"hero": "Fanny", "lane": None},
    ]


@pytest.fixture
def model(monkeypatch):
    """Stands in for the model: .picks is its answer, .down the reason it
    gives none, .asked how many times it was called."""

    stub = SimpleNamespace(
        picks=[ModelPick("Fanny", ["бере Layla", "слабка проти Selena"]), ModelPick("Lancelot", ["запасний"])],
        down=None,
        asked=0,
    )

    async def choose(session, result, draft, tracked):
        stub.asked += 1
        stub.tracked = tracked
        if stub.down:
            raise ModelUnavailable(stub.down)
        return stub.picks, {}

    monkeypatch.setattr(recommendation, "choose", choose)
    return stub


async def test_candidates_for_the_model_come_from_the_recommender(recommender, model):
    session = object()
    draft = {"allies": ["Fanny"], "enemies": ["Chou"], "bans": ["Ling"], "role_needed": ["Gold", "Mid"]}
    await get_recommendation(draft, user_id=5, session=session)
    assert recommender.calls == [{
        "session": session, "ally_hero_names": ["Fanny"], "enemy_hero_names": ["Chou"], "player_id": 5,
        "banned_hero_names": ["Ling"], "lanes": ["Gold", "Mid"], "tracked": {}, "top_n": 12, "run_simulation": False,
    }]


async def test_tracked_games_on_the_lanes_asked_reach_the_recommender_and_the_model(recommender, model):
    await get_recommendation({"role_needed": ["Jungle", "Mid"]}, user_id=5, session=object())
    assert recommender.calls[0]["tracked"] == {"Kalea": 2}
    assert model.tracked == {"Kalea": 2}


@pytest.mark.parametrize(("role_needed", "lanes"), [("Gold", ["Gold"]), ([], None), (None, None)])
async def test_lanes_reach_the_recommender_as_a_list_or_not_at_all(recommender, model, role_needed, lanes):
    await get_recommendation({"role_needed": role_needed}, user_id=5, session=object())
    assert recommender.calls[0]["lanes"] == lanes


async def test_empty_draft_is_asked_about_with_empty_lists(recommender, model):
    await get_recommendation({}, user_id=5, session=object())
    asked = recommender.calls[0]
    assert (asked["ally_hero_names"], asked["enemy_hero_names"], asked["banned_hero_names"], asked["lanes"]) == ([], [], [], None)


async def test_the_model_s_picks_and_reasons_are_the_answer(recommender, model):
    recommender.answer = found("Lancelot", "Fanny", "Ling", personalized=True, outside_pool=True, hidden_pool=[("Freya", 0.38)])
    result = await get_recommendation({}, user_id=5, session=object())
    assert result == {
        "recommended_hero": "Fanny",
        "reason": "бере Layla",
        "reasons": ["бере Layla", "слабка проти Selena"],
        "roles": ["Assassin"],
        "total_score": 0.8,
        "win_probability": None,
        "scores_breakdown": {"meta": 0.8},
        "personalized": True,
        "outside_pool": True,
        "hidden_pool": [("Freya", 0.38)],
        "lanes": None,
        "ally_lanes": {},
        "source": "model",
        "alternatives": [
            {"hero_name": "Lancelot", "total_score": 0.9, "win_probability": None, "reasons": ["запасний"]},
        ],
    }
    assert len(recommender.calls) == 1


@pytest.mark.parametrize(("taken", "first_reason"), [
    (False, "For Jungle or Gold: allies picked for Roam (Belerick), Mid (Eudora)"),
    (True, "Your lanes look taken, so this is for Jungle or Gold: allies picked for Roam (Belerick), Mid (Eudora)"),
])
async def test_lane_the_pick_is_for_is_the_first_reason(recommender, model, taken, first_reason):
    recommender.answer = found(
        "Fanny", "Lancelot", lanes=["Jungle", "Gold"], ally_lanes={"Roam": "Belerick", "Mid": "Eudora"}, lanes_taken=taken,
    )
    result = await get_recommendation({}, user_id=5, session=object())
    assert result["reasons"] == [first_reason, "бере Layla", "слабка проти Selena"]
    assert (result["lanes"], result["ally_lanes"]) == (["Jungle", "Gold"], {"Roam": "Belerick", "Mid": "Eudora"})


async def test_without_the_model_the_formula_answers_and_says_so(recommender, model):
    model.down = "модель не відповіла за 20 с"
    result = await get_recommendation({"allies": ["Chou"]}, user_id=5, session=object())
    assert [(call["top_n"], call["run_simulation"]) for call in recommender.calls] == [(12, False), (3, True)]
    assert result["source"] == "formula"
    assert result["recommended_hero"] == "Lancelot"
    assert result["reasons"] == [
        "Порада без моделі (модель не відповіла за 20 с): героя обрано лише за формулою",
        "Lancelot fits", "second reason",
    ]
    assert [a["hero_name"] for a in result["alternatives"]] == ["Fanny", "Ling"]


async def test_the_same_draft_is_not_paid_for_twice(recommender, model):
    draft = {"allies": ["Chou"], "enemies": ["Layla"], "role_needed": ["Gold"]}
    first = await get_recommendation(draft, user_id=5, session=object())
    assert await get_recommendation(dict(draft), user_id=5, session=object()) == first
    assert model.asked == 1
    await get_recommendation({**draft, "enemies": ["Layla", "Selena"]}, user_id=5, session=object())
    await get_recommendation(draft, user_id=6, session=object())
    assert model.asked == 3


async def test_an_answer_without_the_model_is_not_remembered(recommender, model):
    model.down = "немає зв'язку з API"
    await get_recommendation({}, user_id=5, session=object())
    model.down = None
    assert (await get_recommendation({}, user_id=5, session=object()))["source"] == "model"
    assert model.asked == 2


async def test_no_candidates_are_reported_as_unknown_without_asking_the_model(recommender, model):
    recommender.answer = found()
    result = await get_recommendation({"allies": ["Fanny"]}, user_id=5, session=object())
    assert result == {
        "recommended_hero": "Unknown",
        "reason": "Not enough data to make a recommendation",
        "alternatives": [],
        "reasons": [],
    }
    assert model.asked == 0
