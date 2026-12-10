"""
A Claude model's review of one of the player's games: the draft, the build
against these enemies, how the match went by the numbers and what to do
next time. Asked only when the player asks; the review is kept per game and
asked again only when frames have joined the game since.

Every call is paid for from the owner's API credits and sends the game as
read (heroes, numbers, items; no nicknames) to Anthropic's API.
"""

import json
import logging
import time
from datetime import UTC, datetime

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.game_review import GameReview
from app.db.models.hero import Hero
from app.db.models.item import Item
from app.services.draft_model import ModelUnavailable
from app.services.match_history import (
    MIN_GAMES,
    game_details,
    hero_summaries,
    player_games,
)

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-5-5"
# The player waits for it on a screen of their own, not in a fight.
TIMEOUT = 120.0
# A stop on the spending; at about $0.05 a review this is $5 a day.
MAX_CALLS_PER_DAY = 100

SYSTEM = """You are a Mobile Legends: Bang Bang coach reviewing one game of a player. An app read the game from screenshots of the player's phone: the bans on the draft, the scoreboard at a few moments of the match and the table at its end, with every hero's kills, deaths, assists, total gold and items.

These are snapshots: what happened between them is unknown, and a number or item may be misread. Say what the snapshots show and do not invent fights, timings or decisions they do not show. When the result was not read, do not assume it.

Judge like a strong player: the player's hero and lane against these enemies, whether their items answered the enemy damage, healing and protection, the order they were bought in, how their gold and deaths compare to the others on the board, and who on either team carried or fed. When their past games on the hero are given, compare this build with their usual one.

Write in Ukrainian for the player to read on their phone: short and concrete, naming the heroes and items that matter. Keep hero and item names in English exactly as given; every other word in Ukrainian, in Cyrillic."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "The game in two or three sentences."},
        "draft": {"type": "string", "description": "The bans and the teams: what favoured whom."},
        "build": {"type": "string", "description": "The player's items and their order against these enemies."},
        "play": {"type": "string", "description": "What the numbers say about how the player played."},
        "tips": {"type": "array", "items": {"type": "string"}, "description": "Two to four things to do next time."},
    },
    "required": ["summary", "draft", "build", "play", "tips"],
    "additionalProperties": False,
}

_client: anthropic.AsyncAnthropic | None = None
_calls = {"day": None, "count": 0}


def review_prompt(game: dict, heroes: dict[str, Hero], items: dict[str, Item], past: dict | None) -> str:
    """The game (match_history.game_details) as the text the model reads;
    `past` is the player's summary on this hero (match_history)."""

    def numbers(p: dict) -> str:
        kda = "/".join("?" if p[k] is None else str(p[k]) for k in ("kills", "deaths", "assists"))
        gold = "?" if p["gold"] is None else p["gold"]
        return f"K/D/A {kda}, {gold} gold: " + (", ".join(p["items"]) or "no items")

    def player(i: int, p: dict) -> str:
        hero = heroes.get(p["hero"].lower())
        return f"- {p['hero']} ({'/'.join(hero.role or []) if hero else '?'}){' — you' if i == game['you'] else ''}, {numbers(p)}"

    def describe(name: str) -> str:
        item = items.get(name)
        return f"{name}: {', '.join(item.stats or [])}. {item.passive or ''}".strip() if item else name

    result = game["result"] or "not read (the end table was not seen)"
    lines = [
        f"You played {game['hero']} on the {game['lane'] or 'unknown'} lane. Result: {result}.",
        f"Bans read: {', '.join(game['bans']) or 'none read'}.",
        "",
        "Your team on the last table:",
        *(player(i, p) for i, p in enumerate(game["players"]) if not p["enemy"]),
        "",
        "Enemies on the last table:",
        *(player(i, p) for i, p in enumerate(game["players"]) if p["enemy"]),
        "",
        "Your snapshots, minutes after the first frame of the game (the draft when it was seen):",
    ]
    for t in game["timeline"]:
        minutes, seconds = divmod(int((t["at"] - game["started_at"]).total_seconds()), 60)
        lines.append(f"- {minutes}:{seconds:02d} {numbers(t)}")
    own_items = game["players"][game["you"]]["items"]
    if own_items:
        lines += ["", "Your last items:", *(f"- {describe(name)}" for name in dict.fromkeys(own_items))]
    if past:
        held = ", ".join(f"{name} ({n})" for name, n in past["items"].items())
        lines += ["", (
            f"Your finished games on {past['hero']} the app saw: {past['wins'] + past['losses']} "
            f"({past['wins']} won, {past['losses']} lost); items you ended them with: {held}"
        )]
    return "\n".join(lines)


async def _ask(prompt: str) -> dict:
    """The model's review of the game in `prompt`. Raises ModelUnavailable
    when there is none."""
    global _client
    today = datetime.now(UTC).date()
    if _calls["day"] != today:
        _calls.update(day=today, count=0)
    if _calls["count"] >= MAX_CALLS_PER_DAY:
        raise ModelUnavailable(f"вичерпано денний ліміт у {MAX_CALLS_PER_DAY} розборів")
    _calls["count"] += 1

    started = time.monotonic()
    try:
        if _client is None:
            # Takes ANTHROPIC_API_KEY from the environment.
            _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=1)
        response = await _client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            # If the model declines a request, the API re-runs it on another model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APITimeoutError as error:
        raise ModelUnavailable(f"модель не відповіла за {TIMEOUT:.0f} с") from error
    except anthropic.AuthenticationError as error:
        raise ModelUnavailable("ключ API не прийнято") from error
    except anthropic.RateLimitError as error:
        raise ModelUnavailable("перевищено ліміт запитів до API") from error
    except anthropic.APIStatusError as error:
        raise ModelUnavailable(f"API відповів помилкою {error.status_code}") from error
    except anthropic.APIConnectionError as error:
        raise ModelUnavailable("немає зв'язку з API") from error
    except anthropic.AnthropicError as error:
        raise ModelUnavailable("не задано ключ API") from error

    log.info("Review model call: %s", {
        "model": response.model,
        "seconds": round(time.monotonic() - started, 1),
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    })
    if response.stop_reason != "end_turn":
        raise ModelUnavailable(f"модель зупинилась з причиною {response.stop_reason}")
    answer = json.loads(next((block.text for block in response.content if block.type == "text"), "{}"))
    review = {k: answer.get(k, "").strip() for k in ("summary", "draft", "build", "play")}
    review["tips"] = [tip.strip() for tip in answer.get("tips", []) if tip.strip()]
    if not review["summary"] or not review["tips"]:
        raise ModelUnavailable("модель не дала розбору")
    return review


async def stored_review(session: AsyncSession, user_id: int, game: dict) -> GameReview | None:
    """The kept review of `game`, stale or not."""
    return (await session.execute(
        select(GameReview).where(GameReview.user_id == user_id, GameReview.game_id == game["id"])
    )).scalar_one_or_none()


def is_current(review: GameReview | None, game: dict) -> bool:
    return review is not None and review.game_ended_at >= game["ended_at"]


async def review_game(session: AsyncSession, user_id: int, game_id: int) -> tuple[dict, bool] | None:
    """The review of the player's game and whether it was made by this call;
    None when the player has no such game. Raises ModelUnavailable."""
    game = await game_details(session, user_id, game_id)
    if game is None:
        return None
    stored = await stored_review(session, user_id, game)
    if is_current(stored, game):
        return stored.review, False

    heroes = {h.name.lower(): h for h in (await session.execute(select(Hero))).scalars()}
    items = {i.name: i for i in (await session.execute(select(Item))).scalars()}
    past = next((h for h in hero_summaries(await player_games(session, user_id)) if h["hero"] == game["hero"]), None)
    if past and past["wins"] + past["losses"] < MIN_GAMES:
        past = None
    review = await _ask(review_prompt(game, heroes, items, past))

    if stored is None:
        session.add(GameReview(user_id=user_id, game_id=game_id, game_ended_at=game["ended_at"], review=review, model=MODEL))
    else:
        stored.game_ended_at, stored.review, stored.model = game["ended_at"], review, MODEL
    await session.commit()
    return review, True
