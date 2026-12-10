"""
The API of the mobile app.

POST /api/devices — register an installation, no sign-up: returns its token.
POST /api/frames  — one image of the game screen in the request body. The
                    server tells which screen it is, reads it, stores what
                    it read and answers with what it makes of it. With
                    auto=true (frames the phone sends by itself) a draft
                    gets a pick only on the player's own turn.
GET /api/hero-stats — the hero statistics stored for the account.
GET /api/games      — the account's games put together from its frames, ?hero= for one hero,
                      ?sort= by a field, - for descending.
GET /api/games/{id} — one game: all ten players, the bans, the player's
                      numbers frame by frame and its review if made.
POST /api/games/{id}/review — the model's review of the game, made on this
                      request (201) or the one kept (200).
GET /api/hero-games — those games summed up per hero.
"""

import asyncio
import io
import secrets
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from PIL import Image
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import current_user, token_hash
from app.api.limits import Window
from app.db.base import get_session
from app.db.models.observation import Observation
from app.db.models.user import User
from app.db.repositories.user_hero_stats import UserHeroStatsRepository
from app.services.draft_model import ModelUnavailable
from app.services.game_review import is_current, review_game, stored_review
from app.services.item_model import advise_with_model
from app.services.match_history import game_details, hero_summaries, player_games
from app.services.player_stats import save_hero_stats
from app.services.recommendation import get_recommendation
from app.services.screen_recognition import recognize_screen

router = APIRouter()

# A phone screenshot is 0.2-3 MB; the largest screens are about 8 megapixels.
MAX_BYTES = 6 * 1024 * 1024
MAX_PIXELS = 40_000_000
_new_devices = Window(limit=5, seconds=3600)  # per address
_frames = Window(limit=20, seconds=60)  # per account
_reviews = Window(limit=20, seconds=3600)  # per account; each new one is a paid call
# Reading a frame keeps a CPU core busy for seconds, and the bot runs here too.
_reading = asyncio.Semaphore(2)

Lane = Literal["Exp", "Mid", "Roam", "Jungle", "Gold"]
GameSort = Literal[
    "started_at", "-started_at", "kills", "-kills", "deaths", "-deaths", "assists", "-assists", "gold", "-gold",
]


class DeviceResponse(BaseModel):
    token: str


class FrameResponse(BaseModel):
    id: int | None  # of the stored observation; None when the screen is unknown
    screen: Literal["scoreboard", "result", "draft", "stats", "unknown"]
    data: dict | None  # what the screen's reader got
    result: dict | None  # item advice, pick recommendation or the saved statistics


class HeroStat(BaseModel):
    hero: str
    matches: int  # over all seasons
    winrate: float  # 0-100
    season_matches: int
    season_winrate: float


class HeroStatsResponse(BaseModel):
    total: int  # heroes the account has statistics for
    items: list[HeroStat]


class Game(BaseModel):
    id: int
    started_at: datetime  # of the first and the last frame of the game, UTC
    ended_at: datetime
    hero: str
    lane: Lane | None  # read on the draft
    result: Literal["victory", "defeat"] | None  # None when the end table was not read
    kills: int | None  # from the end table, else as last seen
    deaths: int | None
    assists: int | None
    gold: int | None
    items: list[str]
    allies: list[str]
    enemies: list[str]


class GamePlayer(BaseModel):
    hero: str
    enemy: bool
    kills: int | None
    deaths: int | None
    assists: int | None
    gold: int | None
    items: list[str]


class Snapshot(BaseModel):
    at: datetime  # when the frame came, UTC
    kills: int | None
    deaths: int | None
    assists: int | None
    gold: int | None
    items: list[str]


class Review(BaseModel):  # in Ukrainian
    summary: str
    draft: str
    build: str
    play: str
    tips: list[str]


class GameDetails(Game):
    you: int  # the player's row in players
    players: list[GamePlayer]  # of the last table: allies first, then enemies
    bans: list[str]  # read surely on the last draft
    timeline: list[Snapshot]  # the player on each table of the game, oldest first
    review: Review | None  # None until asked for, or when frames came after it


class GamesResponse(BaseModel):
    total: int
    items: list[Game]  # the latest first


class HeroGames(BaseModel):
    hero: str
    games: int
    wins: int
    losses: int  # games without the end table read count in neither
    lanes: dict[str, int]  # lane: games
    items: dict[str, int]  # item: finished games it was held in, the most common first


class HeroGamesResponse(BaseModel):
    total: int
    items: list[HeroGames]  # the most played first


@router.post("/devices", status_code=201, response_model=DeviceResponse)
async def create_device(request: Request, session: Annotated[AsyncSession, Depends(get_session)]):
    if not _new_devices.allow(request.client.host if request.client else "unknown"):
        raise HTTPException(429, "too many new installations from this address, try later")
    token = secrets.token_urlsafe(32)
    session.add(User(api_token_hash=token_hash(token)))
    await session.commit()
    return DeviceResponse(token=token)


async def _image(request: Request) -> bytes:
    """The request body, refused before it is decoded when it is too large
    or not a plain image: a small file can unpack into gigabytes."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(413, "the image is larger than 6 MB")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "the image is larger than 6 MB")
    try:
        with Image.open(io.BytesIO(body)) as picture:
            fine = picture.format in ("PNG", "JPEG", "WEBP") and picture.width * picture.height <= MAX_PIXELS
    except (OSError, Image.DecompressionBombError):
        fine = False
    if not fine:
        raise HTTPException(422, "send one PNG, JPEG or WebP image of at most 40 megapixels")
    return bytes(body)


@router.post("/frames", status_code=201, response_model=FrameResponse)
async def create_frame(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    lanes: Annotated[list[Lane] | None, Query()] = None,
    auto: bool = False,
):
    if not _frames.allow(str(user.id)):
        raise HTTPException(429, "too many frames, wait a minute")
    image = await _image(request)
    async with _reading:
        seen = await recognize_screen(image)
    screen, data = seen["screen"], seen["data"]
    if screen == "unknown":
        response.status_code = 200
        return FrameResponse(id=None, screen=screen, data=None, result=None)

    if screen == "scoreboard":
        result = await advise_with_model(session, data, user.id)
    elif screen == "result":
        # The match is over: the table is stored for the player's history.
        result = None
    elif screen == "draft":
        own = data["own_slot"]
        # The lane glyph shows in the own row until the player picks; it is
        # this match's lane, `lanes` only the player's usual ones.
        result = {
            "your_turn": None if own is None else own in data["choosing"],
            "your_lane": None if own is None else data["lanes"][own],
        }
        if result["your_turn"] or not auto:
            needed = [result["your_lane"]] if result["your_lane"] else lanes
            result |= await get_recommendation({**data, **({"role_needed": needed} if needed else {})}, user.id, session)
    else:
        saved, unknown = await save_hero_stats(session, user.id, data)
        result = {"saved": saved, "not_recognized": unknown}
    observation = Observation(user_id=user.id, screen=screen, data=data)
    session.add(observation)
    await session.commit()
    return FrameResponse(id=observation.id, screen=screen, data=data, result=result)


@router.get("/hero-stats", response_model=HeroStatsResponse)
async def list_hero_stats(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    total, rows = await UserHeroStatsRepository(session).page(user.id, limit, offset)
    return HeroStatsResponse(total=total, items=[
        HeroStat(
            hero=hero, matches=stats.matches, winrate=stats.winrate,
            season_matches=stats.season_matches, season_winrate=stats.season_winrate,
        )
        for hero, stats in rows
    ])


@router.get("/games", response_model=GamesResponse)
async def list_games(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    hero: Annotated[str | None, Query(max_length=50)] = None,
    sort: GameSort = "-started_at",
):
    games = [g for g in await player_games(session, user.id) if hero is None or g["hero"] == hero]
    field = sort.removeprefix("-")
    # Unread numbers go last whichever way the rest is ordered.
    games = sorted((g for g in games if g[field] is not None), key=lambda g: g[field], reverse=sort.startswith("-")) + [
        g for g in games if g[field] is None
    ]
    return GamesResponse(total=len(games), items=[Game(**g) for g in games[offset : offset + limit]])


@router.get("/hero-games", response_model=HeroGamesResponse)
async def list_hero_games(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    heroes = hero_summaries(await player_games(session, user.id))
    return HeroGamesResponse(total=len(heroes), items=[HeroGames(**h) for h in heroes[offset : offset + limit]])


@router.get("/games/{game_id}", response_model=GameDetails)
async def get_game(
    game_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    game = await game_details(session, user.id, game_id)
    if game is None:
        raise HTTPException(404, "no such game")
    stored = await stored_review(session, user.id, game)
    return GameDetails(**game, review=stored.review if is_current(stored, game) else None)


@router.post("/games/{game_id}/review", response_model=Review, status_code=201)
async def create_review(
    game_id: int,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    if not _reviews.allow(str(user.id)):
        raise HTTPException(429, "too many reviews asked for, try later")
    try:
        made = await review_game(session, user.id, game_id)
    except ModelUnavailable as why:
        raise HTTPException(503, f"розбір не вдався: {why}") from why
    if made is None:
        raise HTTPException(404, "no such game")
    review, new = made
    if not new:
        response.status_code = 200
    return Review(**review)
