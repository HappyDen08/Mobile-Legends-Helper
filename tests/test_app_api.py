"""
Sign-in and limits of the mobile app's API (app/api/frames.py, auth.py,
limits.py).

The requests go through the real FastAPI routing, straight over ASGI. The
database is replaced by a stand-in that remembers what was added and finds
users by token hash, and the screen reader by a stub: these tests are about
who gets in and what is refused, not about recognition.
"""

import hashlib
import io
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import ANY

import pytest
from fastapi import FastAPI
from PIL import Image

from app.api import frames
from app.api.limits import Window
from app.db.base import get_session
from app.db.models.game_review import GameReview
from app.db.models.observation import Observation
from app.db.models.user import User
from app.db.models.user_hero_stats import UserHeroStats
from app.services.draft_model import ModelUnavailable


class FakeSession:
    def __init__(self, users=()):
        self.users = list(users)
        self.added = []

    def add(self, row):
        self.added.append(row)
        if isinstance(row, User):
            self.users.append(row)

    async def commit(self):
        for number, row in enumerate(self.added, start=1):
            if row.id is None:
                row.id = number

    async def execute(self, statement):
        # The only query of the code under test: a user by token hash.
        (wanted,) = statement.compile().params.values()
        found = next((user for user in self.users if user.api_token_hash == wanted), None)

        class Result:
            def scalar_one_or_none(self):
                return found

        return Result()


def png(width=64, height=36, kind="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("L", (width, height)).save(out, kind)
    return out.getvalue()


def user_with_token(token: str, user_id: int = 7, banned: bool = False) -> User:
    return User(id=user_id, api_token_hash=hashlib.sha256(token.encode()).hexdigest(), is_banned=banned)


@pytest.fixture
def api(monkeypatch):
    """Call the app's API: api(method, path, ...) -> (status, headers, json).
    api.session is the stand-in database, api.read the images that reached
    the screen reader, api.seen what the reader answers."""
    session = FakeSession()
    app = FastAPI()
    app.include_router(frames.router, prefix="/api")
    app.dependency_overrides[get_session] = lambda: session
    # The limits are module-wide; every test starts with fresh ones.
    monkeypatch.setattr(frames, "_new_devices", Window(limit=5, seconds=3600))
    monkeypatch.setattr(frames, "_frames", Window(limit=20, seconds=60))
    monkeypatch.setattr(frames, "_reviews", Window(limit=20, seconds=3600))

    async def call(method, path, token=None, body=b"", query="", headers=None, address="10.0.0.1", chunks=None):
        sent = dict(headers or {})
        if token is not None:
            sent["authorization"] = f"Bearer {token}"
        parts = list(chunks) if chunks is not None else [body]
        messages = [{"type": "http.request", "body": part, "more_body": i < len(parts) - 1} for i, part in enumerate(parts)]

        async def receive():
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        answer = []

        async def send(message):
            answer.append(message)

        await app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
            "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
            "headers": [(name.lower().encode(), value.encode()) for name, value in sent.items()],
            "client": (address, 50000), "server": ("testserver", 80),
        }, receive, send)
        payload = b"".join(message.get("body", b"") for message in answer[1:])
        return answer[0]["status"], dict(answer[0]["headers"]), json.loads(payload) if payload else None

    async def read(image):
        call.read.append(image)
        return call.seen

    monkeypatch.setattr(frames, "recognize_screen", read)
    call.session, call.read, call.seen = session, [], {"screen": "unknown", "data": None}
    return call


# ---- the limit counter

def test_window_allows_its_limit_and_no_more():
    window = Window(limit=3, seconds=60)
    assert [window.allow("a") for _ in range(4)] == [True, True, True, False]


def test_window_counts_each_key_apart():
    window = Window(limit=1, seconds=60)
    assert window.allow("a") and window.allow("b")
    assert not window.allow("a")


def test_window_lets_in_again_once_the_time_has_passed(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.api.limits.time.monotonic", lambda: now[0])
    window = Window(limit=1, seconds=60)
    assert window.allow("a") and not window.allow("a")
    now[0] += 59
    assert not window.allow("a")
    now[0] += 1
    assert window.allow("a")


# ---- registration

async def test_registration_gives_a_token_and_stores_only_its_hash(api):
    status, _, body = await api("POST", "/api/devices")
    assert status == 201
    token = body["token"]
    assert len(token) >= 40
    (user,) = api.session.users
    assert user.api_token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert user.telegram_id is None
    assert token not in vars(user).values()


async def test_every_registration_gets_its_own_token(api):
    tokens = {(await api("POST", "/api/devices", address=f"10.0.0.{n}"))[2]["token"] for n in range(1, 4)}
    assert len(tokens) == 3


async def test_sixth_registration_from_one_address_in_an_hour_is_refused(api):
    statuses = [(await api("POST", "/api/devices"))[0] for _ in range(6)]
    assert statuses == [201] * 5 + [429]
    assert len(api.session.users) == 5
    assert (await api("POST", "/api/devices", address="10.0.0.2"))[0] == 201


# ---- sign-in

@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Bearer wrong-token", "Basic good-token", "good-token"])
async def test_frame_without_a_valid_token_is_refused(api, header):
    api.session.users.append(user_with_token("good-token"))
    headers = {} if header is None else {"authorization": header}
    status, answered, _ = await api("POST", "/api/frames", body=png(), headers=headers)
    assert status == 401
    assert answered[b"www-authenticate"] == b"Bearer"
    assert api.read == []


async def test_token_is_compared_by_hash_not_as_stored_text(api):
    # A row that holds the token itself, as a leaked table would show it.
    api.session.users.append(User(id=1, api_token_hash="good-token", is_banned=False))
    assert (await api("POST", "/api/frames", token="good-token", body=png()))[0] == 401


async def test_blocked_account_is_refused(api):
    api.session.users.append(user_with_token("good-token", banned=True))
    assert (await api("POST", "/api/frames", token="good-token", body=png()))[0] == 403
    assert api.read == []


async def test_valid_token_gets_the_frame_read(api):
    api.session.users.append(user_with_token("good-token"))
    image = png()
    status, _, body = await api("POST", "/api/frames", token="good-token", body=image)
    assert status == 200
    assert body == {"id": None, "screen": "unknown", "data": None, "result": None}
    assert api.read == [image]
    assert api.session.added == []


async def test_recognised_frame_is_stored_under_the_account_that_sent_it(api, monkeypatch):
    api.session.users += [user_with_token("token-a", user_id=7), user_with_token("token-b", user_id=8)]
    api.seen = {"screen": "scoreboard", "data": {"players": [], "you": None}}

    async def no_advice(session, match, user_id):
        return None

    monkeypatch.setattr(frames, "advise_with_model", no_advice)
    status, _, body = await api("POST", "/api/frames", token="token-b", body=png())
    assert status == 201
    (stored,) = api.session.added
    assert isinstance(stored, Observation)
    assert (stored.user_id, stored.screen, stored.data) == (8, "scoreboard", {"players": [], "you": None})
    assert body["id"] == stored.id


# ---- limits on frames

async def test_twenty_first_frame_in_a_minute_is_refused_before_it_is_read(api):
    api.session.users += [user_with_token("token-a", user_id=7), user_with_token("token-b", user_id=8)]
    statuses = [(await api("POST", "/api/frames", token="token-a", body=png()))[0] for _ in range(21)]
    assert statuses == [200] * 20 + [429]
    assert len(api.read) == 20
    assert (await api("POST", "/api/frames", token="token-b", body=png()))[0] == 200


async def test_body_declared_larger_than_the_limit_is_refused(api):
    api.session.users.append(user_with_token("good-token"))
    status, _, _ = await api(
        "POST", "/api/frames", token="good-token", body=png(), headers={"content-length": str(frames.MAX_BYTES + 1)},
    )
    assert status == 413
    assert api.read == []


async def test_body_that_grows_past_the_limit_is_refused(api):
    api.session.users.append(user_with_token("good-token"))
    chunk = b"\0" * (1024 * 1024)
    status, _, _ = await api("POST", "/api/frames", token="good-token", chunks=[chunk] * 7)
    assert status == 413
    assert api.read == []


@pytest.mark.parametrize("body", [
    b"",
    b"this is not an image",
    png(kind="GIF"),
    # 49 megapixels in a file of a few kilobytes
    png(7000, 7000),
], ids=["empty", "text", "gif", "49 megapixels"])
async def test_body_that_is_not_an_allowed_image_is_refused(api, body):
    api.session.users.append(user_with_token("good-token"))
    assert (await api("POST", "/api/frames", token="good-token", body=body))[0] == 422
    assert api.read == []


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
async def test_allowed_image_formats_are_read(api, kind):
    api.session.users.append(user_with_token("good-token"))
    assert (await api("POST", "/api/frames", token="good-token", body=png(kind=kind)))[0] == 200
    assert len(api.read) == 1


async def test_unknown_lane_is_refused(api):
    api.session.users.append(user_with_token("good-token"))
    assert (await api("POST", "/api/frames", token="good-token", body=png(), query="lanes=Top"))[0] == 422
    assert (await api("POST", "/api/frames", token="good-token", body=png(), query="lanes=Gold&lanes=Mid"))[0] == 200



# ---- drafts sent by the phone on its own

def draft(own_slot=3, choosing=(3,), lanes=(None, None, None, "Jungle", None)):
    return {"screen": "draft", "data": {
        "allies": [], "enemies": [], "bans": [],
        "own_slot": own_slot, "choosing": list(choosing), "lanes": list(lanes),
    }}


@pytest.fixture
def picks(api, monkeypatch):
    """The drafts that reached the pick recommendation."""
    api.session.users.append(user_with_token("good-token"))
    asked = []

    async def recommend(asked_draft, user_id, session):
        asked.append(asked_draft)
        return {"recommended_hero": "Fanny"}

    monkeypatch.setattr(frames, "get_recommendation", recommend)
    return asked


@pytest.mark.parametrize("seen", [draft(choosing=(4,)), draft(choosing=()), draft(own_slot=None)], ids=["other", "nobody", "own unknown"])
async def test_auto_draft_off_the_players_turn_gets_no_pick(api, picks, seen):
    api.seen = seen
    status, _, body = await api("POST", "/api/frames", token="good-token", body=png(), query="auto=true&lanes=Gold")
    assert status == 201
    assert picks == []
    own = seen["data"]["own_slot"]
    assert body["result"] == {"your_turn": None if own is None else False, "your_lane": None if own is None else "Jungle"}


async def test_auto_draft_on_the_players_turn_gets_a_pick_for_the_lane_on_screen(api, picks):
    api.seen = draft(choosing=(2, 3))
    status, _, body = await api("POST", "/api/frames", token="good-token", body=png(), query="auto=true&lanes=Gold&lanes=Exp")
    assert status == 201
    assert [asked["role_needed"] for asked in picks] == [["Jungle"]]
    assert body["result"] == {"your_turn": True, "your_lane": "Jungle", "recommended_hero": "Fanny"}


async def test_lanes_asked_count_when_no_lane_shows_on_screen(api, picks):
    api.seen = draft(lanes=(None,) * 5)
    await api("POST", "/api/frames", token="good-token", body=png(), query="auto=true&lanes=Gold&lanes=Exp")
    assert [asked["role_needed"] for asked in picks] == [["Gold", "Exp"]]


async def test_draft_sent_by_hand_gets_a_pick_on_any_turn(api, picks):
    api.seen = draft(choosing=(0,))
    _, _, body = await api("POST", "/api/frames", token="good-token", body=png())
    assert len(picks) == 1
    assert body["result"]["your_turn"] is False
    assert body["result"]["recommended_hero"] == "Fanny"


async def test_end_of_match_table_is_stored_and_asks_for_no_advice(api, monkeypatch):
    api.session.users.append(user_with_token("good-token"))
    api.seen = {"screen": "result", "data": {"players": [], "you": 2, "result": "victory"}}

    async def advise(*args):
        raise AssertionError("no advice after the match")

    monkeypatch.setattr(frames, "advise_with_model", advise)
    status, _, body = await api("POST", "/api/frames", token="good-token", body=png())
    assert (status, body["screen"], body["result"]) == (201, "result", None)
    (stored,) = api.session.added
    assert stored.screen == "result"


# ---- the player's games

def game(hero, result="victory", lane="Jungle", items=("War Axe",)):
    return {
        "id": 1, "started_at": "2026-12-08T21:20:00", "ended_at": "2026-12-08T21:48:00", "hero": hero, "lane": lane,
        "result": result, "kills": 8, "deaths": 2, "assists": 9, "gold": 7833, "items": list(items),
        "allies": ["Saber"], "enemies": ["Selena"],
    }


@pytest.fixture
def games(api, monkeypatch):
    """The games match_history finds; .asked the accounts it was asked about."""
    api.session.users += [user_with_token("token-a", user_id=7), user_with_token("token-b", user_id=8)]
    found = {7: [game("Obsidia"), game("Kalea", "defeat"), game("Obsidia", None, None)], 8: [game("Layla")]}
    asked = []

    async def player_games(session, user_id):
        asked.append(user_id)
        return found[user_id]

    monkeypatch.setattr(frames, "player_games", player_games)
    return asked


async def test_games_are_those_of_the_account_that_asks_a_page_at_a_time(api, games):
    status, _, body = await api("GET", "/api/games", token="token-a", query="limit=2&offset=1")
    assert status == 200
    assert games == [7]
    assert body["total"] == 3
    assert [(g["hero"], g["result"], g["lane"]) for g in body["items"]] == [("Kalea", "defeat", "Jungle"), ("Obsidia", None, None)]
    assert set(body["items"][0]) == {
        "id", "started_at", "ended_at", "hero", "lane", "result", "kills", "deaths", "assists", "gold", "items", "allies", "enemies",
    }


async def test_games_of_one_hero_are_counted_and_paged_after_the_filter(api, games):
    status, _, body = await api("GET", "/api/games", token="token-a", query="hero=Obsidia&limit=1&offset=1")
    assert status == 200
    assert body["total"] == 2
    assert [(g["hero"], g["result"]) for g in body["items"]] == [("Obsidia", None)]


@pytest.mark.parametrize(("sort", "order"), [("-gold", ["b", "a", "c", "d"]), ("gold", ["a", "b", "c", "d"])])
async def test_games_sort_by_a_field_with_unread_values_last(api, monkeypatch, sort, order):
    api.session.users.append(user_with_token("token-a", user_id=7))
    found = [game(hero) | {"gold": gold} for hero, gold in [("a", 5000), ("c", None), ("b", 9000), ("d", None)]]

    async def player_games(session, user_id):
        return found

    monkeypatch.setattr(frames, "player_games", player_games)
    status, _, body = await api("GET", "/api/games", token="token-a", query=f"sort={sort}")
    assert status == 200
    assert [g["hero"] for g in body["items"]] == order


async def test_games_refuse_an_unknown_sort(api, games):
    assert (await api("GET", "/api/games", token="token-a", query="sort=hero"))[0] == 422


async def test_hero_games_sum_up_the_account_s_games(api, games):
    status, _, body = await api("GET", "/api/hero-games", token="token-a")
    assert status == 200
    assert body["items"][0] == {
        "hero": "Obsidia", "games": 2, "wins": 1, "losses": 0, "lanes": {"Jungle": 1}, "items": {"War Axe": 1},
    }
    assert body["total"] == 2


REVIEW = {"summary": "Гра", "draft": "Драфт", "build": "Збірка", "play": "Гра", "tips": ["Порада"]}


def details():
    player = {"hero": "Obsidia", "enemy": False, "kills": 8, "deaths": 2, "assists": 9, "gold": 7833, "items": []}
    return {
        # A datetime, as match_history gives it: the kept review is compared with it.
        **game("Obsidia"), "ended_at": datetime(2026, 12, 8, 21, 48),  # noqa: DTZ001
        "you": 0, "players": [player] * 10, "bans": ["Nana"],
        "timeline": [{"at": "2026-12-08T21:48:00", "kills": 8, "deaths": 2, "assists": 9, "gold": 7833, "items": []}],
    }


@pytest.fixture
def one_game(api, monkeypatch):
    """Account 7 has game 1; .kept is its kept review, .made what
    review_game answers (or raises), .asked the (account, game) it was asked for."""
    api.session.users += [user_with_token("token-a", user_id=7), user_with_token("token-b", user_id=8)]
    stub = SimpleNamespace(kept=None, made=(REVIEW, True), asked=[])

    async def game_details(session, user_id, game_id):
        return details() if (user_id, game_id) == (7, 1) else None

    async def stored_review(session, user_id, found):
        return stub.kept

    async def review_game(session, user_id, game_id):
        stub.asked.append((user_id, game_id))
        if isinstance(stub.made, Exception):
            raise stub.made
        return stub.made if (user_id, game_id) == (7, 1) else None

    monkeypatch.setattr(frames, "game_details", game_details)
    monkeypatch.setattr(frames, "stored_review", stored_review)
    monkeypatch.setattr(frames, "review_game", review_game)
    return stub


async def test_a_game_shows_its_players_bans_timeline_and_current_review(api, one_game):
    one_game.kept = GameReview(game_ended_at=datetime(2026, 12, 8, 21, 48), review=REVIEW)  # noqa: DTZ001
    status, _, body = await api("GET", "/api/games/1", token="token-a")
    assert status == 200
    assert (body["id"], body["you"], len(body["players"]), body["bans"], body["review"]) == (1, 0, 10, ["Nana"], REVIEW)
    assert set(body["players"][0]) == {"hero", "enemy", "kills", "deaths", "assists", "gold", "items"}
    assert body["timeline"][0]["gold"] == 7833


async def test_a_review_older_than_the_game_is_not_shown(api, one_game):
    one_game.kept = GameReview(game_ended_at=datetime(2026, 12, 8, 21, 40), review=REVIEW)  # noqa: DTZ001
    assert (await api("GET", "/api/games/1", token="token-a"))[2]["review"] is None


async def test_someone_else_s_game_is_not_found(api, one_game):
    assert (await api("GET", "/api/games/1", token="token-b"))[0] == 404
    assert (await api("POST", "/api/games/1/review", token="token-b"))[0] == 404


@pytest.mark.parametrize(("made", "status"), [((REVIEW, True), 201), ((REVIEW, False), 200)])
async def test_a_review_is_created_or_the_kept_one_given(api, one_game, made, status):
    one_game.made = made
    assert await api("POST", "/api/games/1/review", token="token-a") == (status, ANY, REVIEW)
    assert one_game.asked == [(7, 1)]


async def test_a_review_the_model_did_not_give_is_a_503_with_the_reason(api, one_game):
    one_game.made = ModelUnavailable("немає зв'язку з API")
    status, _, body = await api("POST", "/api/games/1/review", token="token-a")
    assert (status, body) == (503, {"detail": "розбір не вдався: немає зв'язку з API"})


async def test_reviews_are_limited_per_account(api, one_game, monkeypatch):
    monkeypatch.setattr(frames, "_reviews", Window(limit=1, seconds=3600))
    assert (await api("POST", "/api/games/1/review", token="token-a"))[0] == 201
    assert (await api("POST", "/api/games/1/review", token="token-a"))[0] == 429
    assert one_game.asked == [(7, 1)]


@pytest.mark.parametrize("path", ["/api/games", "/api/hero-games"])
async def test_games_need_a_valid_token(api, games, path):
    assert (await api("GET", path, token="wrong"))[0] == 401
    assert games == []

# ---- the stored hero statistics

@pytest.fixture
def stats(monkeypatch):
    """Stands in for the statistics table: the list holds what it was asked
    for, as (user id, limit, offset)."""
    asked = []

    class Repository:
        def __init__(self, session):
            pass

        async def page(self, user_id, limit, offset):
            asked.append((user_id, limit, offset))
            return 70, [("Alice", UserHeroStats(matches=1409, winrate=65.9, season_matches=3, season_winrate=100.0))]

    monkeypatch.setattr(frames, "UserHeroStatsRepository", Repository)
    return asked


async def test_hero_stats_are_those_of_the_account_that_asks(api, stats):
    api.session.users += [user_with_token("token-a", user_id=7), user_with_token("token-b", user_id=8)]
    status, _, body = await api("GET", "/api/hero-stats", token="token-b")
    assert status == 200
    assert stats == [(8, 200, 0)]
    assert body == {"total": 70, "items": [
        {"hero": "Alice", "matches": 1409, "winrate": 65.9, "season_matches": 3, "season_winrate": 100.0},
    ]}


async def test_hero_stats_page_is_the_one_asked_for(api, stats):
    api.session.users.append(user_with_token("good-token"))
    assert (await api("GET", "/api/hero-stats", token="good-token", query="limit=50&offset=100"))[0] == 200
    assert stats == [(7, 50, 100)]


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=many", "offset=-1"])
async def test_hero_stats_page_out_of_bounds_is_refused(api, stats, query):
    api.session.users.append(user_with_token("good-token"))
    assert (await api("GET", "/api/hero-stats", token="good-token", query=query))[0] == 422
    assert stats == []


async def test_hero_stats_need_a_valid_token(api, stats):
    api.session.users.append(user_with_token("blocked-token", banned=True))
    assert (await api("GET", "/api/hero-stats"))[0] == 401
    assert (await api("GET", "/api/hero-stats", token="wrong-token"))[0] == 401
    assert (await api("GET", "/api/hero-stats", token="blocked-token"))[0] == 403
    assert stats == []
