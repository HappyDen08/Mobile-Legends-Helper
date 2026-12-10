"""
draft_model: what the model is told about a draft and what is accepted of
its answer. The API client and the database are stand-ins; no request
leaves the machine.
"""

import json
from types import SimpleNamespace

import pytest

from app.db.models.hero import Hero
from app.services import draft_model
from app.services.analytics.recommender import (
    DraftRecommendationResult,
    HeroRecommendation,
)
from app.services.draft_model import ModelUnavailable, choose, draft_prompt

HEROES = [
    Hero(id=1, name="Fanny", role=["Assassin"], skills=[
        {"mw_headline": "Skill 2", "skill_name": "Steel Cable", "text_between_hr_and_skill_terms": "Fanny shoots a cable."},
        {"mw_headline": "Skill 3", "skill_name": "No Text", "text_between_hr_and_skill_terms": ""},
    ]),
    Hero(id=2, name="Gusion", role=["Assassin", "Mage"], skills=[]),
    Hero(id=3, name="Belerick", role=["Tank"], skills=None),
    Hero(id=4, name="Layla", role=["Marksman"], skills=[
        {"mw_headline": "Passive", "skill_name": "Malefic Gun", "text_between_hr_and_skill_terms": "Damage grows with distance."},
    ]),
]
DRAFT = {"allies": ["Belerick"], "enemies": ["Layla"], "bans": ["Ling"]}
FOUND = DraftRecommendationResult(
    recommendations=[
        HeroRecommendation(
            hero_id=1, hero_name="Fanny", hero_roles=["Assassin"], total_score=0.5, win_probability=None, reasons=[],
            scores_breakdown={}, tier="S", player_matches=41, player_winrate=65.9, matchups=[("Layla", 2.0)], pairings=[],
        ),
        HeroRecommendation(
            hero_id=2, hero_name="Gusion", hero_roles=["Assassin", "Mage"], total_score=0.4, win_probability=None,
            reasons=[], scores_breakdown={}, pairings=[("Belerick", -1.5)],
        ),
    ],
    ally_heroes=[], enemy_heroes=[], lanes=["Jungle"], ally_lanes={"Roam": "Belerick"},
)


class Session:
    async def execute(self, statement):
        return SimpleNamespace(scalars=lambda: HEROES)


@pytest.fixture
def api(monkeypatch):
    """Stands in for the API client: .answer is the picks it returns,
    .stop_reason how the response ended, .requests what it was sent."""
    stub = SimpleNamespace(answer=[], stop_reason="end_turn", requests=[])

    async def create(**request):
        stub.requests.append(request)
        return SimpleNamespace(
            model="claude-opus-5-5", stop_reason=stub.stop_reason,
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
            content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text=json.dumps({"picks": stub.answer})),
            ],
        )

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(draft_model, "_client", client)
    monkeypatch.setattr(draft_model, "_calls", {"day": None, "count": 0})
    return stub


def test_prompt_tells_the_draft_the_candidates_and_the_skills():
    prompt = draft_prompt(FOUND, DRAFT, {hero.name.lower(): hero for hero in HEROES}, {"Fanny": 3})
    assert prompt.split("\n")[:4] == [
        "Lane to fill: Jungle",
        "Allies: Belerick (Roam, Tank)",
        "Enemies: Layla (Marksman)",
        "Banned: Ling",
    ]
    assert (
        "- Fanny (Assassin): tournament tier S; player's record: 41 matches, 65.9% win rate; "
        "games on this lane the app saw: 3; against enemies: Layla +2.0; with allies: nothing known"
    ) in prompt
    assert (
        "- Gusion (Assassin/Mage): tournament tier none; player's record: none; "
        "games on this lane the app saw: 0; against enemies: nothing known; with allies: Belerick -1.5"
    ) in prompt
    assert "## Fanny\nSkill 2 — Steel Cable: Fanny shoots a cable." in prompt
    assert "## Layla\nPassive — Malefic Gun: Damage grows with distance." in prompt
    # Heroes without stored skills, and skills without a text, are left out.
    assert "## Gusion" not in prompt and "## Belerick" not in prompt and "No Text" not in prompt


async def test_picks_come_back_in_the_model_s_order_with_what_the_call_took(api):
    api.answer = [{"hero": "Gusion", "reasons": ["перша", " "]}, {"hero": "Fanny", "reasons": ["друга"]}]
    picks, usage = await choose(Session(), FOUND, DRAFT, {})
    assert [(p.hero, p.reasons) for p in picks] == [("Gusion", ["перша"]), ("Fanny", ["друга"])]
    assert (usage["model"], usage["input_tokens"], usage["output_tokens"]) == ("claude-opus-5-5", 100, 20)


async def test_the_model_is_held_to_the_candidates(api):
    await choose_or_none(api, [{"hero": "Fanny", "reasons": ["так"]}])
    (request,) = api.requests
    hero = request["output_config"]["format"]["schema"]["properties"]["picks"]["items"]["properties"]["hero"]
    assert hero["enum"] == ["Fanny", "Gusion"]
    assert request["model"] == "claude-opus-5-5"


async def choose_or_none(api, answer):
    api.answer = answer
    try:
        return (await choose(Session(), FOUND, DRAFT, {}))[0]
    except ModelUnavailable:
        return None


async def test_a_hero_outside_the_list_or_named_twice_or_without_reasons_is_dropped(api):
    picks = await choose_or_none(api, [
        {"hero": "Layla", "reasons": ["ворог"]},
        {"hero": "Fanny", "reasons": ["так"]},
        {"hero": "Fanny", "reasons": ["ще раз"]},
        {"hero": "Gusion", "reasons": []},
    ])
    assert [(p.hero, p.reasons) for p in picks] == [("Fanny", ["так"])]


@pytest.mark.parametrize("answer", [[], [{"hero": "Layla", "reasons": ["ворог"]}]])
async def test_an_answer_with_no_usable_pick_is_no_answer(api, answer):
    assert await choose_or_none(api, answer) is None


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
async def test_a_response_that_did_not_end_normally_is_no_answer(api, stop_reason):
    api.stop_reason = stop_reason
    with pytest.raises(ModelUnavailable, match=stop_reason):
        await choose(Session(), FOUND, DRAFT, {})


async def test_past_the_daily_limit_the_model_is_not_called(api, monkeypatch):
    monkeypatch.setattr(draft_model, "MAX_CALLS_PER_DAY", 2)
    for _ in range(2):
        await choose_or_none(api, [{"hero": "Fanny", "reasons": ["так"]}])
    with pytest.raises(ModelUnavailable, match="денний ліміт"):
        await choose(Session(), FOUND, DRAFT, {})
    assert len(api.requests) == 2
