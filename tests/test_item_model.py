"""
item_model: what the model is told about a match, what is accepted of its
answer and what the player gets when there is none. The formula, the API
client and the database are stand-ins; no request leaves the machine.
"""

import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.db.models.hero import Hero
from app.db.models.item import Item
from app.services import item_model
from app.services.item_model import advise_with_model, item_prompt

HEROES = [Hero(id=1, name="Paquito", role=["Fighter"]), Hero(id=2, name="Layla", role=["Marksman"])]
ITEMS = [
    Item(id=1, name="Warrior Boots", stats=["+22 Physical Defense"], passive=None, upgrades_to=[]),
    Item(id=2, name="War Axe", stats=["+35 Extra Physical Attack"], passive="Fighting Spirit.", upgrades_to=[]),
    Item(id=3, name="Malefic Roar", stats=["+60 Extra Physical Attack"], passive="Armor Buster.", upgrades_to=[]),
    Item(id=4, name="Blade Armor", stats=["+90 Physical Defense"], passive="Returns damage.", upgrades_to=[]),
    Item(id=5, name="Dagger", stats=["+15 Physical Attack"], passive=None, upgrades_to=[3]),
]


def player(hero, items, enemy=False):
    return {"hero": hero, "hero_sure": True, "enemy": enemy, "items": items, "spell": None,
            "kills": 3, "deaths": 1, "assists": 2, "gold": 5000}


def candidate(name, reason):
    return {"name": name, "reason": reason, "effect": f"{name} effect"}


def match(own_items):
    return {"you": 0, "players": [player("Paquito", own_items), player("Layla", ["Dagger"], enemy=True)]}


def formula(own_items, sell=None):
    """What build_advisor would say: Malefic Roar next, Blade Armor against."""
    full = [(n, True) for n in own_items if n != "Dagger"] + [("Malefic Roar", False), ("Blade Armor", False)]
    return {
        "hero": "Paquito", "lane": "Jungle", "core": [("Malefic Roar", False)],
        "next": candidate("Malefic Roar", "next in the core of the build"),
        "sell": sell,
        "situational": [candidate("Blade Armor", "Enemy is physical-heavy")],
        "toughness": None, "full": full[:6], "boots": True, "setups": [],
        "candidates": [candidate("Malefic Roar", "next in the core of the build"),
                       candidate("Blade Armor", "Enemy is physical-heavy")],
    }


class Session:
    async def execute(self, statement):
        rows = HEROES if statement.column_descriptions[0]["entity"] is Hero else ITEMS
        return SimpleNamespace(scalars=lambda: rows)


@pytest.fixture
def api(monkeypatch):
    """Stands in for the API client and the formula: .answer is what the
    model returns, .error what the call raises, .requests what it was sent,
    .advice what the formula says."""
    stub = SimpleNamespace(answer={}, error=None, stop_reason="end_turn", requests=[], advice=None)

    async def create(**request):
        stub.requests.append(request)
        if stub.error:
            raise stub.error
        return SimpleNamespace(
            model="claude-haiku-5-5", stop_reason=stub.stop_reason,
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
            content=[SimpleNamespace(type="text", text=json.dumps(stub.answer))],
        )

    async def advise_next_item(session, played):
        return stub.advice

    monkeypatch.setattr(item_model, "_client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(item_model, "_calls", {"day": None, "count": 0})
    monkeypatch.setattr(item_model, "advise_next_item", advise_next_item)
    return stub


def test_prompt_tells_the_items_of_everyone_and_the_candidates():
    own = ["Warrior Boots", "Dagger"]
    prompt = item_prompt(formula(own), match(own), {h.name.lower(): h for h in HEROES}, {i.name: i for i in ITEMS})
    assert prompt.startswith("You play Paquito on the Jungle lane.\n\nYour items:\n- Warrior Boots: +22 Physical Defense.\n")
    assert "Enemies:\n- Layla (Marksman), K/D/A 3/1/2, 5000 gold: Dagger" in prompt
    assert ("- Malefic Roar: +60 Extra Physical Attack. Armor Buster. "
            "The formula's reason: next in the core of the build.") in prompt
    assert "sell" not in prompt


async def test_the_model_s_item_and_reasons_replace_the_formula_s(api):
    own = ["Warrior Boots", "Dagger"]
    api.advice = formula(own)
    api.answer = {"next": "Blade Armor", "reasons": ["Layla б'є фізикою", " "]}
    advice = await advise_with_model(Session(), match(own))
    assert advice["next"] == {**candidate("Blade Armor", "Layla б'є фізикою"), "reasons": ["Layla б'є фізикою"]}
    assert (advice["source"], advice["note"], advice["sell"]) == ("model", None, None)
    assert advice["situational"] == []
    assert advice["full"] == [("Warrior Boots", True), ("Blade Armor", False)]
    (request,) = api.requests
    schema = request["output_config"]["format"]["schema"]
    assert request["model"] == "claude-haiku-5-5"
    assert schema["properties"]["next"]["enum"] == ["Malefic Roar", "Blade Armor"]
    assert "sell" not in schema["properties"]


async def test_with_six_slots_taken_the_model_says_what_to_sell_among_the_held_items(api):
    own = ["Warrior Boots", "War Axe", "Malefic Roar", "Blade Armor", "War Axe", "Dagger"]
    api.advice = formula(own, sell={"name": "War Axe", "reason": "formula"})
    api.answer = {"next": "Malefic Roar", "reasons": ["так"], "sell": "Warrior Boots", "sell_reason": "пізня гра"}
    advice = await advise_with_model(Session(), match(own))
    assert advice["sell"] == {"name": "Warrior Boots", "reason": "пізня гра"}
    assert advice["full"][-1] == ("Malefic Roar", False)
    assert ("Warrior Boots", True) not in advice["full"]
    schema = api.requests[0]["output_config"]["format"]["schema"]
    assert schema["properties"]["sell"]["enum"] == ["Warrior Boots", "War Axe", "Malefic Roar", "Blade Armor", "Dagger"]


@pytest.mark.parametrize("answer, why", [
    ({"next": "Rose Gold Meteor", "reasons": ["так"]}, "предмет зі списку"),
    ({"next": "Malefic Roar", "reasons": [" "]}, "предмет зі списку"),
])
async def test_an_answer_outside_the_list_or_without_reasons_leaves_the_formula_s_advice_marked(api, answer, why):
    own = ["Warrior Boots"]
    api.advice = formula(own)
    api.answer = answer
    advice = await advise_with_model(Session(), match(own))
    assert advice["next"]["name"] == "Malefic Roar"
    assert advice["source"] == "formula"
    assert why in advice["note"] and advice["note"].startswith("Порада без моделі (")


async def test_full_slots_without_a_held_item_to_sell_is_no_answer(api):
    own = ["Warrior Boots", "War Axe", "Malefic Roar", "Blade Armor", "War Axe", "Dagger"]
    api.advice = formula(own, sell={"name": "War Axe", "reason": "formula"})
    api.answer = {"next": "Malefic Roar", "reasons": ["так"], "sell": "Sea Halberd", "sell_reason": "так"}
    advice = await advise_with_model(Session(), match(own))
    assert advice["source"] == "formula" and "що продати" in advice["note"]
    assert advice["sell"] == {"name": "War Axe", "reason": "formula"}


@pytest.mark.parametrize("error, why", [
    (anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com")), "не відповіла"),
    (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")), "немає зв'язку"),
])
async def test_when_the_api_fails_the_formula_answers_and_says_why(api, error, why):
    api.advice, api.error = formula(["Warrior Boots"]), error
    advice = await advise_with_model(Session(), match(["Warrior Boots"]))
    assert advice["source"] == "formula" and why in advice["note"]


async def test_a_refusal_is_no_answer(api):
    api.advice, api.stop_reason = formula(["Warrior Boots"]), "refusal"
    api.answer = {"next": "Malefic Roar", "reasons": ["так"]}
    advice = await advise_with_model(Session(), match(["Warrior Boots"]))
    assert "refusal" in advice["note"]


async def test_nothing_to_buy_or_no_advice_asks_no_model(api):
    api.advice = None
    assert await advise_with_model(Session(), match(["Warrior Boots"])) is None
    api.advice = {**formula(["Warrior Boots"]), "next": None}
    advice = await advise_with_model(Session(), match(["Warrior Boots"]))
    assert (advice["source"], advice["note"]) == ("formula", None)
    assert api.requests == []


async def test_past_the_daily_limit_the_model_is_not_called(api, monkeypatch):
    monkeypatch.setattr(item_model, "MAX_CALLS_PER_DAY", 2)
    api.advice, api.answer = formula(["Warrior Boots"]), {"next": "Malefic Roar", "reasons": ["так"]}
    for _ in range(2):
        assert (await advise_with_model(Session(), match(["Warrior Boots"])))["source"] == "model"
    advice = await advise_with_model(Session(), match(["Warrior Boots"]))
    assert "денний ліміт" in advice["note"]
    assert len(api.requests) == 2


def finished(hero, items, result="victory"):
    return {"hero": hero, "result": result, "lane": "Jungle", "items": items}


@pytest.mark.parametrize(("played", "told"), [
    ([finished("Paquito", ["War Axe", "Blade Armor"])] * 2 + [finished("Paquito", ["War Axe"], "defeat")],
     "Your finished games on Paquito the app saw: 3 (2 won, 1 lost); items you ended them with: War Axe (3), Blade Armor (2)"),
    # Two finished games, or games on other heroes, say nothing yet.
    ([finished("Paquito", ["War Axe"])] * 2 + [finished("Layla", ["Dagger"])] * 3, None),
    ([{**finished("Paquito", ["War Axe"]), "result": None}] * 5, None),
], ids=["three finished", "two finished", "unfinished"])
async def test_the_model_is_told_the_player_s_past_games_on_the_hero(api, monkeypatch, played, told):
    asked = []

    async def player_games(session, user_id):
        asked.append(user_id)
        return played

    monkeypatch.setattr(item_model, "player_games", player_games)
    api.advice = formula(["Warrior Boots"])
    api.answer = {"next": "Malefic Roar", "reasons": ["так"]}
    await advise_with_model(Session(), match(["Warrior Boots"]), user_id=7)
    prompt = api.requests[0]["messages"][0]["content"]
    assert asked == [7]
    assert (told in prompt) if told else ("Your finished games" not in prompt)
