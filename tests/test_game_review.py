"""
game_review: what the model is told about a game, when it is asked and what
is kept. The API client, the player's games and the database are
stand-ins; no request leaves the machine.
"""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.db.models.game_review import GameReview
from app.db.models.hero import Hero
from app.db.models.item import Item
from app.services import game_review
from app.services.draft_model import ModelUnavailable
from app.services.game_review import review_game, review_prompt

START = datetime(2026, 12, 8, 21, 0)  # noqa: DTZ001
HEROES = [Hero(id=1, name="Obsidia", role=["Marksman"]), Hero(id=2, name="Saber", role=["Assassin"])]
ITEMS = [Item(id=1, name="Windtalker", stats=["+20% Attack Speed"], passive="Typhoon.", upgrades_to=[])]
REVIEW = {"summary": "Гра", "draft": "Драфт", "build": "Збірка", "play": "Гра", "tips": ["Порада"]}


def player(hero, enemy, items=(), gold=7000):
    return {"hero": hero, "enemy": enemy, "kills": 3, "deaths": 1, "assists": 4, "gold": gold, "items": list(items)}


def details(ended_minute=28, result="victory"):
    return {
        "id": 61, "started_at": START, "ended_at": START + timedelta(minutes=ended_minute),
        "hero": "Obsidia", "lane": "Gold", "result": result, "kills": 3, "deaths": 1, "assists": 4, "gold": 7000,
        "items": ["Windtalker"], "allies": ["Ally"], "enemies": ["Saber"],
        "you": 0,
        "players": [player("Obsidia", False, ["Windtalker"]), player("Ally", False), player("Saber", True, gold=None)],
        "bans": ["Nana"],
        "timeline": [
            {"at": START + timedelta(minutes=5, seconds=7), "kills": 0, "deaths": 0, "assists": 1, "gold": 900,
             "items": []},
            {"at": START + timedelta(minutes=28), "kills": 3, "deaths": 1, "assists": 4, "gold": 7000,
             "items": ["Windtalker"]},
        ],
    }


class Session:
    """Heroes and items to read, one kept review of the player's game to
    find, and what was added and committed."""

    def __init__(self, stored=None):
        self.stored, self.added, self.commits = stored, [], 0

    async def execute(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        rows = {Hero: HEROES, Item: ITEMS, GameReview: [self.stored] if self.stored else []}[entity]
        return SimpleNamespace(scalars=lambda: rows, scalar_one_or_none=lambda: rows[0] if rows else None)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1


@pytest.fixture
def api(monkeypatch):
    """.answer is what the model returns, .error what the call raises,
    .requests what it was sent, .game what game_details finds."""
    stub = SimpleNamespace(answer=REVIEW, error=None, stop_reason="end_turn", requests=[], game=details())

    async def create(**request):
        stub.requests.append(request)
        if stub.error:
            raise stub.error
        return SimpleNamespace(
            model="claude-sonnet-5-5", stop_reason=stub.stop_reason,
            usage=SimpleNamespace(input_tokens=1000, output_tokens=300),
            content=[SimpleNamespace(type="text", text=json.dumps(stub.answer))],
        )

    async def game_details(session, user_id, game_id):
        return stub.game if (user_id, game_id) == (7, 61) else None

    async def player_games(session, user_id):
        return []

    monkeypatch.setattr(game_review, "_client", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    monkeypatch.setattr(game_review, "_calls", {"day": None, "count": 0})
    monkeypatch.setattr(game_review, "game_details", game_details)
    monkeypatch.setattr(game_review, "player_games", player_games)
    return stub


def test_prompt_tells_the_teams_the_player_s_snapshots_and_items():
    prompt = review_prompt(details(), {h.name.lower(): h for h in HEROES}, {i.name: i for i in ITEMS}, None)
    assert prompt.startswith("You played Obsidia on the Gold lane. Result: victory.\nBans read: Nana.\n")
    assert "- Obsidia (Marksman) — you, K/D/A 3/1/4, 7000 gold: Windtalker" in prompt
    assert "Enemies on the last table:\n- Saber (Assassin), K/D/A 3/1/4, ? gold: no items" in prompt
    assert "- 5:07 K/D/A 0/0/1, 900 gold: no items\n- 28:00 K/D/A 3/1/4, 7000 gold: Windtalker" in prompt
    assert "Your last items:\n- Windtalker: +20% Attack Speed. Typhoon." in prompt
    assert "finished games" not in prompt


def test_prompt_says_when_the_result_was_not_read_and_tells_past_games():
    past = {"hero": "Obsidia", "wins": 2, "losses": 1, "items": {"Windtalker": 3}}
    prompt = review_prompt(details(result=None), {}, {}, past)
    assert "Result: not read (the end table was not seen)." in prompt
    assert prompt.endswith(
        "Your finished games on Obsidia the app saw: 3 (2 won, 1 lost); items you ended them with: Windtalker (3)"
    )


async def test_a_new_review_is_asked_once_and_kept(api):
    session = Session()
    assert await review_game(session, 7, 61) == (REVIEW, True)
    (request,) = api.requests
    assert request["model"] == "claude-sonnet-5-5"
    assert request["output_config"]["format"]["schema"]["required"] == ["summary", "draft", "build", "play", "tips"]
    (kept,) = session.added
    assert (kept.user_id, kept.game_id, kept.game_ended_at, kept.review, kept.model) == (
        7, 61, START + timedelta(minutes=28), REVIEW, "claude-sonnet-5-5",
    )
    assert session.commits == 1


async def test_a_kept_review_is_given_without_asking(api):
    kept = GameReview(user_id=7, game_id=61, game_ended_at=START + timedelta(minutes=28), review={"summary": "старий"})
    assert await review_game(Session(kept), 7, 61) == ({"summary": "старий"}, False)
    assert api.requests == []


async def test_a_review_older_than_the_game_s_last_frame_is_asked_again(api):
    kept = GameReview(user_id=7, game_id=61, game_ended_at=START + timedelta(minutes=20), review={"summary": "старий"})
    session = Session(kept)
    assert await review_game(session, 7, 61) == (REVIEW, True)
    assert (kept.review, kept.game_ended_at) == (REVIEW, START + timedelta(minutes=28))
    assert session.added == []
    assert session.commits == 1


async def test_no_game_no_call(api):
    assert await review_game(Session(), 7, 99) is None
    assert await review_game(Session(), 8, 61) is None  # someone else's
    assert api.requests == []


@pytest.mark.parametrize(("error", "stop_reason", "answer", "why"), [
    (anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com")),
     "end_turn", REVIEW, "модель не відповіла за 120 с"),
    (None, "refusal", REVIEW, "модель зупинилась з причиною refusal"),
    (None, "end_turn", {**REVIEW, "tips": [" "]}, "модель не дала розбору"),
])
async def test_no_review_is_kept_when_the_model_gives_none(api, error, stop_reason, answer, why):
    api.error, api.stop_reason, api.answer = error, stop_reason, answer
    session = Session()
    with pytest.raises(ModelUnavailable, match=why):
        await review_game(session, 7, 61)
    assert (session.added, session.commits) == ([], 0)


async def test_the_daily_cap_stops_calls(api, monkeypatch):
    monkeypatch.setattr(game_review, "MAX_CALLS_PER_DAY", 1)
    await review_game(Session(), 7, 61)
    with pytest.raises(ModelUnavailable, match="денний ліміт"):
        await review_game(Session(), 7, 61)
    assert len(api.requests) == 1
