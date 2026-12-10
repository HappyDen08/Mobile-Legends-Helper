"""
How match_history puts the player's games together from stored frames.
"""

from datetime import datetime, timedelta

from app.db.models.observation import Observation
from app.services import match_history
from app.services.match_history import _game, _split, game_details, hero_summaries

# Observations store naive UTC times.
START = datetime(2026, 12, 8, 21, 0)  # noqa: DTZ001


def frame(minute, screen, **data):
    return Observation(id=minute, user_id=7, screen=screen, data=data, created_at=START + timedelta(minutes=minute))


def table(minute, hero, items, result=None, you=0, screen=None, others="", gold=7833):
    players = [{"hero": hero, "enemy": False, "items": items, "kills": 8, "deaths": 2, "assists": 9, "gold": gold}]
    players += [{"hero": f"{others}Ally {i}", "enemy": False, "items": [], "gold": gold} for i in range(1, 5)]
    players += [{"hero": f"{others}Enemy {i}", "enemy": True, "items": [], "gold": gold} for i in range(5)]
    return frame(minute, screen or ("result" if result else "scoreboard"), players=players, you=you, result=result)


def draft(minute, lane):
    return frame(minute, "draft", own_slot=3, choosing=[3], lanes=[None, None, None, lane, None])


def test_frames_split_into_games_by_draft_end_table_and_time():
    frames = [
        draft(0, "Jungle"), table(5, "Obsidia", []), table(20, "Obsidia", ["Windtalker"]),
        table(28, "Obsidia", ["Windtalker", "Haas' Claws"], result="victory"),
        table(28, "Obsidia", ["Windtalker", "Haas' Claws"], result="victory"),
        table(31, "Kalea", []),  # a scoreboard after the end table: the next game
        draft(40, "Roam"),  # a draft after match frames: the next one
        table(100, "Kalea", []),  # an hour later: the next one
        table(103, "Kalea", [], others="new "),  # other heroes at the table: the next one
        table(104, "Kalea", ["Boots"], others="new ", gold=None),  # numbers unread: left out
        table(106, "Kalea", ["Boots"], others="new "),
        # A board of bots: the same hero in several rows is still the same table.
        frame(110, "scoreboard", you=0, players=[{"hero": "Layla", "items": [], "gold": 1}] * 10),
        frame(112, "scoreboard", you=0, players=[{"hero": "Layla", "items": [], "gold": 1}] * 10),
    ]
    minutes = [[(f.created_at - START) // timedelta(minutes=1) for f in game] for game in _split(frames)]
    assert minutes == [[0, 5, 20, 28, 28], [31], [40], [100], [103, 106], [110, 112]]


def test_a_game_is_read_from_its_end_table_and_draft():
    game = _game([
        draft(0, "Jungle"), table(5, "Obsidia", []), table(12, "Saber", ["Windtalker"]),
        table(20, "Obsidia", ["Windtalker"]),
        table(28, "Obsidia", ["Windtalker", "Haas' Claws"], result="victory", you=0),
    ])
    assert game == {
        "id": 0, "started_at": START, "ended_at": START + timedelta(minutes=28),
        "hero": "Obsidia", "lane": "Jungle", "result": "victory",
        "kills": 8, "deaths": 2, "assists": 9, "gold": 7833,
        "items": ["Windtalker", "Haas' Claws"],
        "allies": ["Ally 1", "Ally 2", "Ally 3", "Ally 4"], "enemies": [f"Enemy {i}" for i in range(5)],
    }


def test_a_game_without_the_end_table_keeps_the_last_items_seen():
    game = _game([table(5, "Kalea", ["Boots"]), table(9, "Kalea", ["Boots", "Bloodlust Axe"])])
    assert (game["result"], game["lane"], game["items"]) == (None, None, ["Boots", "Bloodlust Axe"])


def test_frames_without_the_player_s_row_make_no_game():
    assert _game([draft(0, "Gold"), table(5, "Kalea", [], you=None)]) is None


def test_hero_summaries_count_items_of_finished_games_only():
    games = [
        {"hero": "Obsidia", "result": "victory", "lane": "Jungle", "items": ["Windtalker", "Windtalker"]},
        {"hero": "Obsidia", "result": "defeat", "lane": "Gold", "items": ["Windtalker"]},
        {"hero": "Obsidia", "result": None, "lane": None, "items": ["Blade of Despair"]},
        {"hero": "Kalea", "result": "victory", "lane": "Jungle", "items": []},
    ]
    assert hero_summaries(games) == [
        {"hero": "Obsidia", "games": 3, "wins": 1, "losses": 1, "lanes": {"Jungle": 1, "Gold": 1}, "items": {"Windtalker": 2}},
        {"hero": "Kalea", "games": 1, "wins": 1, "losses": 0, "lanes": {"Jungle": 1}, "items": {}},
    ]


async def test_a_game_s_details_have_its_last_table_sure_bans_and_the_player_frame_by_frame(monkeypatch):
    frames = [
        frame(0, "draft", own_slot=3, choosing=[3], lanes=[None, None, None, "Jungle", None],
              bans=["Nana", "Ling", "Nana", None], ban_scores=[0.99, 0.95, 0.99, 1.0]),
        table(5, "Obsidia", []), table(20, "Obsidia", ["Windtalker"]),
        table(28, "Obsidia", ["Windtalker", "Haas' Claws"], result="victory", you=0),
        table(40, "Kalea", []),  # the next game
    ]

    class Repository:
        def __init__(self, session):
            pass

        async def of_user(self, user_id, screens):
            assert user_id == 7
            return frames

    monkeypatch.setattr(match_history, "ObservationRepository", Repository)
    game = await game_details(None, 7, 0)
    assert (game["id"], game["hero"], game["lane"], game["result"]) == (0, "Obsidia", "Jungle", "victory")
    assert game["you"] == 0
    assert game["bans"] == ["Nana"]
    assert len(game["players"]) == 10
    assert game["players"][0] == {
        "hero": "Obsidia", "enemy": False, "kills": 8, "deaths": 2, "assists": 9, "gold": 7833,
        "items": ["Windtalker", "Haas' Claws"],
    }
    assert [(t["at"] - START, t["items"]) for t in game["timeline"]] == [
        (timedelta(minutes=5), []), (timedelta(minutes=20), ["Windtalker"]),
        (timedelta(minutes=28), ["Windtalker", "Haas' Claws"]),
    ]
    assert (await game_details(None, 7, 40))["hero"] == "Kalea"
    assert await game_details(None, 7, 5) is None  # not the first frame of a game

