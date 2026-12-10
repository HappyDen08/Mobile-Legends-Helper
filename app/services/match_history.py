"""
The player's games, put together from the frames their phone sent: the
draft, the scoreboards during the match and the table at its end. A game is
worked out from the stored observations each time; nothing else is kept.
"""

from collections import Counter
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.observation import Observation
from app.db.repositories.observation import ObservationRepository

# Frames further apart than this are of different games. A game takes
# 10-25 minutes and the phone sends frames through it; a guess, not measured.
GAP = timedelta(minutes=20)
# Fewer finished games on a hero than this say little about the player's build.
MIN_GAMES = 3
# A ban read less surely than this may be an empty slot or a misread one,
# as in screen_recognition.
SURE_BAN = 0.98


def _heroes(o: Observation) -> Counter:
    # Counted, not a set: a board of bots can show one hero several times.
    return Counter(p["hero"] for p in o.data["players"])


def _readable(o: Observation) -> bool:
    """A draft, or a table with most numbers read. Before the screen check
    asked for them, end tables and a loading screen were stored as
    scoreboards with garbage (observations 32, 60, 68)."""
    return o.screen == "draft" or sum(p.get("gold") is not None for p in o.data["players"]) >= 6


def _split(observations: list[Observation]) -> list[list[Observation]]:
    """The frames of each game, oldest first. A draft after the match
    frames, a scoreboard after the end table, or a table with fewer than
    half of the heroes of the one before (a misread hero or two still
    leaves most) starts the next game."""
    games: list[list[Observation]] = []
    for o in filter(_readable, observations):
        game = games[-1] if games else []
        tables = [g for g in game if g.screen != "draft"]
        if (
            not game
            or o.created_at - game[-1].created_at > GAP
            or (o.screen == "draft" and tables)
            or (o.screen == "scoreboard" and any(g.screen == "result" for g in game))
            or (o.screen != "draft" and tables and (_heroes(o) & _heroes(tables[-1])).total() < 5)
        ):
            games.append([o])
        else:
            game.append(o)
    return games


def _final(tables: list[dict]) -> dict:
    """The table the game ended on: the end table when read, else the last
    scoreboard. A row of the end table that the scoreboard before it
    disagrees with is mended from it: on a phone frame of a lost game the
    rows were still coming in, the winners' MVP was read as a second Aurora
    and the row below it not at all (observation 101). A hero no scoreboard
    of that team had, when that team's scoreboard has exactly one hero the
    end table lacks, is that hero; a row whose gold was not read takes the
    scoreboard's numbers and items, a little behind the end."""
    end = next((t for t in reversed(tables) if t.get("result")), None)
    board = next((t for t in reversed(tables) if not t.get("result")), None)
    if end is None or board is None:
        return end or tables[-1]
    players = [dict(p) for p in end["players"]]
    for enemy in (False, True):
        rows = [p for p in players if p["enemy"] == enemy]
        seen = [b for b in board["players"] if b["enemy"] == enemy]
        strange = [p for p in rows if p["hero"] not in {b["hero"] for b in seen}]
        missing = [b for b in seen if b["hero"] not in {p["hero"] for p in rows}]
        if len(strange) == len(missing) == 1:
            strange[0]["hero"] = missing[0]["hero"]
        for p in rows:
            b = next((b for b in seen if b["hero"] == p["hero"]), None)
            if b and p["gold"] is None:
                p.update({k: b[k] for k in ("kills", "deaths", "assists", "gold", "items")})
    return {**end, "players": players}


def _game(frames: list[Observation]) -> dict | None:
    """One game, None when no table showed the player's own row."""
    tables = [o.data for o in frames if o.screen in ("scoreboard", "result") and o.data.get("you") is not None]
    if not tables:
        return None
    last = _final(tables)
    you = last["players"][last["you"]]
    # A hero misread on one frame is outvoted by the others.
    hero = Counter(t["players"][t["you"]]["hero"] for t in tables).most_common(1)[0][0]
    drafts = [o.data for o in frames if o.screen == "draft" and o.data.get("own_slot") is not None]
    lanes = [d["lanes"][d["own_slot"]] for d in drafts if d["lanes"][d["own_slot"]]]
    return {
        # Stays as later frames join the game: they come after the first.
        "id": frames[0].id,
        "started_at": frames[0].created_at,
        "ended_at": frames[-1].created_at,
        "hero": hero,
        "lane": lanes[-1] if lanes else None,
        "result": last.get("result"),
        **{k: you.get(k) for k in ("kills", "deaths", "assists", "gold")},
        # From the end table when there is one, else as last seen.
        "items": you["items"],
        "allies": [p["hero"] for i, p in enumerate(last["players"][:5]) if i != last["you"]],
        "enemies": [p["hero"] for p in last["players"][5:]],
    }


async def _frames(session: AsyncSession, user_id: int) -> list[list[Observation]]:
    observations = await ObservationRepository(session).of_user(user_id, ("draft", "scoreboard", "result"))
    return _split(list(observations))


async def player_games(session: AsyncSession, user_id: int) -> list[dict]:
    """The player's games, the latest first."""
    return [g for g in map(_game, reversed(await _frames(session, user_id))) if g]


async def game_details(session: AsyncSession, user_id: int, game_id: int) -> dict | None:
    """One of the player's games as in player_games, plus all ten players
    of its last table (the end one when read; `you` is the player's row),
    the bans read surely on its last draft and the player's numbers and
    items on each table, oldest first. None when the player has no such game."""
    frames = next((f for f in await _frames(session, user_id) if f[0].id == game_id), None)
    game = frames and _game(frames)
    if not game:
        return None
    tables = [o for o in frames if o.screen in ("scoreboard", "result") and o.data.get("you") is not None]
    last = _final([o.data for o in tables])
    draft = next((o.data for o in reversed(frames) if o.screen == "draft"), None)
    bans = zip(draft["bans"], draft["ban_scores"]) if draft else ()
    numbers = ("kills", "deaths", "assists", "gold", "items")
    return {
        **game,
        "you": last["you"],
        "players": [{k: p.get(k) for k in ("hero", "enemy", *numbers)} for p in last["players"]],
        "bans": list(dict.fromkeys(hero for hero, score in bans if hero and score >= SURE_BAN)),
        "timeline": [
            {"at": o.created_at, **{k: o.data["players"][o.data["you"]].get(k) for k in numbers}} for o in tables
        ],
    }


def hero_summaries(games: list[dict]) -> list[dict]:
    """Per hero played, the most played first: games, wins and losses where
    the end table was read, the lanes it was played on and the items it
    finished games with (only games whose end table was read)."""
    by_hero: dict[str, list[dict]] = {}
    for g in games:
        by_hero.setdefault(g["hero"], []).append(g)
    return [
        {
            "hero": hero,
            "games": len(played),
            "wins": sum(g["result"] == "victory" for g in played),
            "losses": sum(g["result"] == "defeat" for g in played),
            "lanes": dict(Counter(g["lane"] for g in played if g["lane"]).most_common()),
            "items": dict(Counter(i for g in played if g["result"] for i in dict.fromkeys(g["items"])).most_common(8)),
        }
        for hero, played in sorted(by_hero.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    ]
