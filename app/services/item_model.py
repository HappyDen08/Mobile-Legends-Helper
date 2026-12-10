"""
Let a Claude model choose the next item among the ones the formula found.

build_advisor.py keeps doing what it can: the hero's builds on the lane,
what the enemies have bought, the defence numbers. The model gets its
candidates together with what everyone holds and picks the item for this
moment of this match, and with six slots taken what to sell for it. It
cannot name an item outside the candidates or sell one the player lacks.

Every call is paid for from the owner's API credits and sends the
scoreboard as read to Anthropic's API.
"""

import json
import logging
import time
from datetime import UTC, datetime

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.hero import Hero
from app.db.models.item import Item
from app.services.build_advisor import advise_next_item
from app.services.draft_model import ModelUnavailable
from app.services.match_history import MIN_GAMES, hero_summaries, player_games

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
# The app waits 40 s for the whole answer; reading the frame takes up to 5.
TIMEOUT = 15.0
# A stop on the spending if something starts asking in a loop; at about
# $0.001 a call this is a dollar a day.
MAX_CALLS_PER_DAY = 1000

SYSTEM = """You are helping a Mobile Legends: Bang Bang player decide what to buy next during a match. You see the scoreboard as an app read it: every hero with kills, deaths, assists, total gold and the items in their slots.

A formula has already listed the items worth buying next for this hero on this lane, each with its own reason: the rest of the hero's popular build, answers to what the enemies have bought, defence weighed against the enemies' damage. Choose one of them for this moment of the match. Choose only from that list: the app cannot show another item.

Think like a strong player: who on the enemy team is fed and dangerous, what damage they deal and how much of it, how much they heal, what protection they have already bought, and what this hero needs to do its job now — a core item it still lacks usually comes first unless a threat clearly has to be answered.

You may also see what this player finished their past games on the hero with and how those games went. Take it as their style: between close candidates prefer what they are used to, but not over a threat this enemy team poses.

When all six slots are taken, also say which held item to sell for the new one: the one that does least in this match.

Write two or three short reasons in Ukrainian, for the player to read at a glance in the middle of a fight. Name the enemy heroes and items that matter. Keep hero and item names in English exactly as given; every other word in Ukrainian, in Cyrillic."""

_client: anthropic.AsyncAnthropic | None = None
_calls = {"day": None, "count": 0}


def item_prompt(advice: dict, match: dict, heroes: dict[str, Hero], items: dict[str, Item], past: dict | None = None) -> str:
    """The scoreboard and the candidates as the text the model reads;
    `past` is the player's summary on this hero (match_history)."""
    players, own = match["players"], match["players"][match["you"]]

    def describe(name: str) -> str:
        item = items.get(name)
        return f"{name}: {', '.join(item.stats or [])}. {item.passive or ''}".strip() if item else name

    def player(p: dict) -> str:
        hero = heroes.get(p["hero"].lower())
        numbers = "/".join("?" if p[k] is None else str(p[k]) for k in ("kills", "deaths", "assists"))
        gold = "?" if p["gold"] is None else p["gold"]
        return (
            f"- {p['hero']} ({'/'.join(hero.role or []) if hero else '?'}), K/D/A {numbers}, {gold} gold: "
            + (", ".join(p["items"]) or "no items")
        )

    lines = [
        f"You play {advice['hero']} on the {advice['lane']} lane.",
        "",
        "Your items:" if own["items"] else "Your items: none yet",
        *(f"- {describe(name)}" for name in own["items"]),
        "",
        "Allies:",
        *(player(p) for p in players if not p["enemy"] and p is not own),
        "",
        "Enemies:",
        *(player(p) for p in players if p["enemy"]),
    ]
    if advice["toughness"]:
        lines += ["", advice["toughness"]]
    if past:
        held = ", ".join(f"{name} ({n})" for name, n in past["items"].items())
        lines += ["", (
            f"Your finished games on {past['hero']} the app saw: {past['wins'] + past['losses']} "
            f"({past['wins']} won, {past['losses']} lost); items you ended them with: {held}"
        )]
    lines += ["", "Candidates:"]
    lines += [f"- {describe(c['name'])} The formula's reason: {c['reason']}." for c in advice["candidates"]]
    if advice["sell"]:
        lines += ["", "All six slots are taken: say which of your items to sell, and why in one short sentence."]
    return "\n".join(lines)


async def _ask(prompt: str, schema: dict) -> tuple[dict, dict]:
    """The model's answer to `prompt` in the shape of `schema`, and what the
    call took. Raises ModelUnavailable when there is no answer."""
    global _client
    today = datetime.now(UTC).date()
    if _calls["day"] != today:
        _calls.update(day=today, count=0)
    if _calls["count"] >= MAX_CALLS_PER_DAY:
        raise ModelUnavailable(f"вичерпано денний ліміт у {MAX_CALLS_PER_DAY} запитів до моделі")
    _calls["count"] += 1

    started = time.monotonic()
    try:
        if _client is None:
            # Takes ANTHROPIC_API_KEY from the environment. No second try:
            # the player is in a fight.
            _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=0)
        response = await _client.messages.create(
            model=MODEL,
            max_tokens=2000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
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

    usage = {
        "model": response.model,
        "seconds": round(time.monotonic() - started, 1),
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    log.info("Item model call: %s", usage)
    if response.stop_reason != "end_turn":
        raise ModelUnavailable(f"модель зупинилась з причиною {response.stop_reason}")
    return json.loads(next((block.text for block in response.content if block.type == "text"), "{}")), usage


async def advise_with_model(session: AsyncSession, match: dict, user_id: int | None = None) -> dict | None:
    """advise_next_item with the next item, and the one to sell, chosen by
    the model, plus "source": "model" or "formula" and "note": why the
    formula answered alone, or None. The model is not asked when the
    formula has nothing to buy. With `user_id` it is also told the
    player's past games on the hero, once there are MIN_GAMES finished."""
    advice = await advise_next_item(session, match)
    if advice is None or advice["next"] is None:
        return advice and {**advice, "source": "formula", "note": None}

    own = match["players"][match["you"]]
    # The formula has worked out whether a slot must be freed: six taken
    # and the item not finished from a held component.
    full_slots = advice["sell"] is not None
    names = [c["name"] for c in advice["candidates"]]
    properties = {
        "next": {"type": "string", "enum": names},
        "reasons": {"type": "array", "items": {"type": "string"}},
    }
    if full_slots:
        properties["sell"] = {"type": "string", "enum": list(dict.fromkeys(own["items"]))}
        properties["sell_reason"] = {"type": "string"}
    schema = {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    heroes = {h.name.lower(): h for h in (await session.execute(select(Hero))).scalars()}
    items = {i.name: i for i in (await session.execute(select(Item))).scalars()}
    past = None
    if user_id is not None:
        past = next((h for h in hero_summaries(await player_games(session, user_id)) if h["hero"] == advice["hero"]), None)
        if past and past["wins"] + past["losses"] < MIN_GAMES:
            past = None
    try:
        answer, _ = await _ask(item_prompt(advice, match, heroes, items, past), schema)
        reasons = [r.strip() for r in answer.get("reasons", []) if r.strip()]
        if answer.get("next") not in names or not reasons:
            raise ModelUnavailable("модель не назвала предмет зі списку з причинами")
        if full_slots and (answer.get("sell") not in own["items"] or not answer.get("sell_reason", "").strip()):
            raise ModelUnavailable("модель не сказала, що продати")
    except ModelUnavailable as why:
        return {**advice, "source": "formula", "note": f"Порада без моделі ({why}): предмет обрано лише за формулою"}

    chosen = next(c for c in advice["candidates"] if c["name"] == answer["next"])
    sell = None
    if full_slots:
        sell = {"name": answer["sell"], "reason": answer["sell_reason"].strip()}
        finished = [n for n in own["items"] if n in items and not items[n].upgrades_to]
        full = [(n, True) for n in finished if n != answer["sell"]] + [(chosen["name"], False)]
    else:
        swapped = [(chosen["name"], False) if (n, h) == (advice["next"]["name"], False) else (n, h) for n, h in advice["full"]]
        full = list(dict.fromkeys(swapped))
    return {
        **advice,
        "next": {**chosen, "reason": reasons[0], "reasons": reasons},
        "sell": sell,
        "situational": [s for s in advice["situational"] if s["name"] != chosen["name"]],
        "full": full,
        "source": "model",
        "note": None,
    }
