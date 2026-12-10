"""
Let a Claude model choose the pick among the candidates the formula found.

The formula (analytics/recommender.py) keeps doing what it is good at: it
works out the free lane, keeps to the heroes the player plays and gathers
what is known about each. The model gets that list together with the skills
of every hero in the draft and returns the best three with reasons. It
cannot name a hero outside the list.

Every call is paid for from the owner's API credits and sends the draft and
the player's record on the candidate heroes to Anthropic's API.
"""

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.hero import Hero
from app.services.analytics.recommender import DraftRecommendationResult

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
# What is left of the draft timer and of the app's 30 s read timeout once
# the screenshot has been read.
TIMEOUT = 20.0
# A stop on the spending if something starts asking in a loop: the API
# accepts registrations from the whole home network.
MAX_CALLS_PER_DAY = 300

SYSTEM = """You are helping a Mobile Legends: Bang Bang player choose a hero during the draft of a ranked match.

A scoring formula has already narrowed the choice: it worked out which lane is still free from the allies' picks and kept only heroes this player actually plays on that lane. You get those candidates and choose the three best for this particular draft, best first. Pick only from the candidates: the player does not play the others, and the app cannot show a hero outside the list.

What you are given for each candidate:
- Tournament tier (S+ down to D): how much professional teams pick or ban the hero right now. It says the hero is strong in coordinated play; it does not say this player wins on it.
- The player's own record on the hero. A hero they win on over many matches is worth more to them than a tier label; a handful of matches says little.
- Win-rate shifts from ranked statistics, in percentage points, against the enemy heroes and together with the allied ones. They cover only some pairs: a missing pair means unknown, not neutral.
- The skills of every hero in the draft, as the game describes them. Use them for what the statistics do not cover: who can reach or lock down whom, what crowd control, burst, sustain and mobility each side has, and what this team still lacks (a front line, the other type of damage, crowd control, damage to towers).

Judge the pick the way a strong player would in the last seconds of the draft: does it survive and do its job into these enemies, and does it give the team what it is missing? When two candidates are close, prefer the one the player is proven on.

Give each pick two or three short reasons in Ukrainian, written for the player to read at a glance during the draft. Name the enemy or allied heroes and the skills that matter, and say plainly when the pick has a weak spot here. Keep hero, skill and item names in English, as the game shows them."""


class ModelUnavailable(Exception):
    """The model gave no usable answer. The message says why, in words for
    the player: the advice then comes from the formula and says so."""


@dataclass
class ModelPick:
    hero: str
    reasons: list[str]


_client: anthropic.AsyncAnthropic | None = None
_calls = {"day": None, "count": 0}


def _skills(hero: Hero) -> str:
    return "\n".join(
        f"{skill.get('mw_headline') or 'Skill'} — {skill.get('skill_name')}: {skill['text_between_hr_and_skill_terms']}"
        for skill in hero.skills or []
        if skill.get("text_between_hr_and_skill_terms")
    )


def draft_prompt(result: DraftRecommendationResult, draft: dict, heroes: dict[str, Hero], tracked: dict[str, int]) -> str:
    """The draft and the candidates as the text the model reads; `tracked`
    is the player's games on this lane by hero, as the app saw them."""
    lane_of = {hero: lane for lane, hero in result.ally_lanes.items()}

    def roles(name: str) -> str:
        hero = heroes.get(name.lower())
        return "/".join(hero.role or []) if hero else "?"

    def shifts(known: list[tuple[str, float]]) -> str:
        return ", ".join(f"{name} {points:+.1f}" for name, points in known) or "nothing known"

    allies, enemies = draft.get("allies", []), draft.get("enemies", [])
    lines = [
        f"Lane to fill: {' or '.join(result.lanes) if result.lanes else 'the player chose none'}",
        "Allies: " + (", ".join(f"{n} ({lane_of.get(n, 'lane unknown')}, {roles(n)})" for n in allies) or "none yet"),
        "Enemies: " + (", ".join(f"{n} ({roles(n)})" for n in enemies) or "none yet"),
        "Banned: " + (", ".join(draft.get("bans", [])) or "none"),
        "",
        "Candidates:",
    ]
    for c in result.recommendations:
        record = f"{c.player_matches} matches, {c.player_winrate:.1f}% win rate" if c.player_matches else "none"
        lines.append(
            f"- {c.hero_name} ({'/'.join(c.hero_roles)}): tournament tier {c.tier or 'none'}; "
            f"player's record: {record}; games on this lane the app saw: {tracked.get(c.hero_name, 0)}; against enemies: {shifts(c.matchups)}; with allies: {shifts(c.pairings)}"
        )
    lines += ["", "Skills of the heroes in this draft:"]
    for name in dict.fromkeys([*allies, *enemies, *(c.hero_name for c in result.recommendations)]):
        hero = heroes.get(name.lower())
        if hero and _skills(hero):
            lines += ["", f"## {name}", _skills(hero)]
    return "\n".join(lines)


async def choose(
    session: AsyncSession, result: DraftRecommendationResult, draft: dict, tracked: dict[str, int],
) -> tuple[list[ModelPick], dict]:
    """The model's picks among `result.recommendations`, best first, and what
    the call took: {"model", "seconds", "input_tokens", "output_tokens"}.
    Raises ModelUnavailable when there is no answer to use."""
    global _client
    today = datetime.now(UTC).date()
    if _calls["day"] != today:
        _calls.update(day=today, count=0)
    if _calls["count"] >= MAX_CALLS_PER_DAY:
        raise ModelUnavailable(f"вичерпано денний ліміт у {MAX_CALLS_PER_DAY} запитів до моделі")
    _calls["count"] += 1

    heroes = {h.name.lower(): h for h in (await session.execute(select(Hero))).scalars()}
    candidates = [c.hero_name for c in result.recommendations]
    schema = {
        "type": "object",
        "properties": {
            "picks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "hero": {"type": "string", "enum": candidates},
                        "reasons": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["hero", "reasons"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["picks"],
        "additionalProperties": False,
    }
    started = time.monotonic()
    try:
        if _client is None:
            # Takes ANTHROPIC_API_KEY from the environment. No second try
            # on a failure: the draft timer would not wait for it.
            _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=0)
        response = await _client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            # Thinking cannot be switched off on this model; low effort
            # keeps the answer within the draft timer.
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            # If the model declines a request, the API re-runs it on
            # another model instead of leaving the player without advice.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": draft_prompt(result, draft, heroes, tracked)}],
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
    log.info("Draft model call: %s", usage)
    if response.stop_reason != "end_turn":
        raise ModelUnavailable(f"модель зупинилась з причиною {response.stop_reason}")
    text = next((block.text for block in response.content if block.type == "text"), "")
    picks: dict[str, ModelPick] = {}
    for pick in json.loads(text)["picks"]:
        reasons = [reason.strip() for reason in pick["reasons"] if reason.strip()]
        if pick["hero"] in candidates and reasons:
            picks.setdefault(pick["hero"], ModelPick(pick["hero"], reasons))
    if not picks:
        raise ModelUnavailable("модель не назвала жодного героя зі списку")
    return list(picks.values())[:3], usage
