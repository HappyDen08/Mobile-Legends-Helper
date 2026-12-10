"""
Scoreboard recognition: the in-game table of both teams with heroes, K/D/A,
gold, items and battle spells.

Everything is told by icons and digits, so the game language does not
matter; with the game in English or Russian the heroes are read from their
printed names as well, which settles the dead ones. Positions come from the hero
avatars: every other element of a row sits at a fixed offset from its
avatar. The offsets below are in row pitches and were measured on one
2000x900 screenshot (pitch 116 px, the two avatar columns 11.4 pitches
apart); two 1280x591 ones gave the same grid.

The table shown at the end of a match has the same avatar columns but
everything else nearer the avatar and no hero names; its title (VICTORY or
DEFEAT) tells it apart.
"""

import asyncio
import difflib
import json
import re
from functools import cache
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytesseract

from app.services.cv.icon_match import best_match, load_icons
from app.services.cv.ocr import load_for_ocr

_ASSETS = Path(__file__).parents[2] / "assets"
# Size of the middle of an on-screen icon on a 64 px reference. The grid
# gives the icon size exactly, so one size is enough: with 36, 40 and 44 the
# answers were the same and the table took twice as long.
_SCALES = (40,)

_AVATAR_R = 0.42
# Item slots in purchase order, left to right on both sides.
_ALLY_SLOTS = [2.381 + 0.581 * k for k in range(6)]
_ENEMY_SLOTS = [-5.286 + 0.581 * k for k in range(6)]
_SLOT_Y, _SLOT_R = 0.162, 0.215
# The spell is the small icon next to the avatar; the one beyond is the emblem.
_SPELL_X, _SPELL_Y, _SPELL_R = 0.705, 0.213, 0.163
_NUMBERS_Y, _NUMBERS_H = -0.31, 0.16
# The hero's name is printed under the nickname, beside the avatar.
_NAME_X, _NAME_TOP, _NAME_BOTTOM = (0.46, 2.25), -0.17, 0.01
_NUMBER_ORDER = ("kills", "deaths", "assists", "gold")
_ALLY_NUMBERS = {"kills": 3.53, "deaths": 4.08, "assists": 4.62, "gold": 5.19}
_ENEMY_NUMBERS = {"gold": -5.16, "kills": -4.36, "deaths": -3.81, "assists": -3.26}
# Where a table puts its parts: (ally, enemy) item slots and numbers, the
# rows' y offsets, the width of a K/D/A cell, whether spells are shown.
_SCOREBOARD = {
    "slots": (_ALLY_SLOTS, _ENEMY_SLOTS), "slot_y": _SLOT_Y,
    "numbers": (_ALLY_NUMBERS, _ENEMY_NUMBERS), "numbers_y": _NUMBERS_Y, "kda_width": 0.48, "spell": True,
}
# Measured on one 2772x1280 phone frame of the end table (pitch 151 px on
# the OCR canvas, the avatar columns 11.57 pitches apart). Its K/D/A
# columns are 0.34 pitches apart, so the cells are narrower.
_END = {
    "slots": ([0.77 + 0.507 * k for k in range(6)], [-3.30 + 0.507 * k for k in range(6)]), "slot_y": 0.17,
    "numbers": (
        {"kills": 2.72, "deaths": 3.06, "assists": 3.39, "gold": 3.95},
        {"gold": -3.93, "kills": -3.39, "deaths": -3.05, "assists": -2.71},
    ),
    "numbers_y": -0.22, "kda_width": 0.3, "spell": False,
}
_RESULTS = {"VICTORY": "victory", "DEFEAT": "defeat", "ПОБЕДА": "victory", "ПОРАЖЕНИЕ": "defeat"}

# A living hero's avatar scored 0.70-0.94 with a lead of 0.19+ (the low end
# on 1280 px screenshots: Minotaur 0.698). A dead one (greyed, a red respawn
# countdown over it) scored 0.40-0.69; of those, the ones with a lead of
# 0.15+ were all right, the ones below were right or wrong.
_HERO_SCORE, _HERO_LEAD = 0.6, 0.15
# Filled slots scored 0.70-0.97; an empty slot on a bright row up to 0.60.
# Boots with a roam or jungle blessing look like the plain pair, so a pair
# is led by its own variants by 0.04-0.11 and is compared with other pairs.
_ITEM_SURE, _ITEM_SCORE, _ITEM_LEAD = 0.8, 0.65, 0.15
_SPELL_SCORE, _SPELL_LEAD = 0.7, 0.1


def _family(item: str) -> str:
    """ "Rapid Boots" for the pair itself, "Rapid Boots - Favor" and
    "Ice Hunter's Rapid Boots"; any other item is a family of its own."""
    pair = re.search(r"\w+ Boots", item)
    return pair[0] if pair else item


def _middle(img: np.ndarray, x: float, y: float, r: float, share: float = 0.62) -> np.ndarray:
    """The square inside a round icon; its corners would show the background."""
    half = share * r
    return img[max(0, int(y - half)) : int(y + half), max(0, int(x - half)) : int(x + half)]


def _grid(colour: np.ndarray) -> tuple[float, float, float, list[float]] | None:
    """(x of the ally avatars, x of the enemy avatars, row pitch, row ys).
    The avatars are the largest circles of the table, a column at each side."""
    h, w = colour.shape[:2]
    gray = cv2.medianBlur(cv2.cvtColor(colour, cv2.COLOR_BGR2GRAY), 5)
    columns = []
    for x1, x2 in ((0, w // 3), (2 * w // 3, w)):
        found = cv2.HoughCircles(
            gray[:, x1:x2], cv2.HOUGH_GRADIENT, dp=1.2, minDist=int(h * 0.09),
            param1=100, param2=30, minRadius=int(h * 0.04), maxRadius=int(h * 0.065),
        )
        circles = [(x + x1, y) for x, y, _ in (found[0].tolist() if found is not None else [])]
        # The avatars share one x; stray circles elsewhere (a median over
        # all of them was pulled 30 px off on two compressed copies) do not.
        column = max(([c for c in circles if abs(c[0] - cx) < h * 0.015] for cx, _ in circles), key=len, default=[])
        if len(column) < 3:
            return None
        columns.append((float(np.mean([c[0] for c in column])), sorted(c[1] for c in column)))
    (xl, left), (xr, right) = columns
    rough = float(np.median(np.diff(left + right)[np.diff(left + right) > h * 0.05]))
    ys = np.array(sorted(left + right))
    # A stray circle in an avatar column (the close button, the Equipment
    # tab; found on JPEG copies of a phone frame, 1.75-2.3 pitches above the
    # table) would become row 0. Keep the circles that lie on one row lattice.
    ys = max((ys[np.abs((ys - ref) / rough - np.round((ys - ref) / rough)) < 0.15] for ref in ys), key=len)
    # Every avatar found takes part in a straight-line fit of row number to
    # y: a single circle centre is off by a few px, the fit is not.
    pitch, top = np.polyfit(np.round((ys - ys[0]) / rough), ys, 1)
    # On the scoreboard the two columns are 11.5 pitches apart (11.48-11.55
    # on four screenshots). Circles of another screen that happen to line up
    # are not: 5.5, 6.2 and 10.5 on three draft screens, one of them with
    # rows running off the image.
    if abs((xr - xl) / pitch - 11.5) > 0.5:
        return None
    return xl, xr, float(pitch), [float(top + i * pitch) for i in range(5)]


@cache
def _greyed_avatars() -> dict[str, np.ndarray]:
    clahe = cv2.createCLAHE(2.0, (4, 4))
    return {
        name: clahe.apply(cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY))
        for name, icon in load_icons(_ASSETS / "hero_avatars").items()
    }


def _dead_hero(colour: np.ndarray, x: float, y: float, r: float) -> str:
    """Best guess for a greyed avatar: compared in grey with the contrast
    evened out and the red countdown digits left out. It ranked all three
    dead heroes of the first screenshot first, but with a lead of only
    0.03-0.06, so the caller marks the answer as unsure."""
    patch = _middle(colour, x, y, r, share=0.7)
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    red = ((hsv[..., 0] < 12) | (hsv[..., 0] > 168)) & (hsv[..., 1] > 120) & (hsv[..., 2] > 90)
    keep = (cv2.dilate(red.astype(np.uint8), np.ones((3, 3), np.uint8)) == 0).astype(np.uint8) * 255
    grey = cv2.createCLAHE(2.0, (4, 4)).apply(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY))
    best, best_score = "", -1.0
    for name, avatar in _greyed_avatars().items():
        for size in (42, 45, 48):
            scores = cv2.matchTemplate(
                avatar, cv2.resize(grey, (size, size), interpolation=cv2.INTER_AREA), cv2.TM_CCORR_NORMED,
                mask=cv2.resize(keep, (size, size), interpolation=cv2.INTER_NEAREST),
            )
            score = float(np.nan_to_num(scores).max())
            if score > best_score:
                best, best_score = name, score
    return best


def _read_numbers(img: np.ndarray, xl: float, xr: float, pitch: float, rows: list[float], layout: dict) -> list[dict]:
    """Kills, deaths, assists and gold of the ten players, None where unread.
    The forty cells are cut out, made black on white and laid out as one
    clean table that tesseract reads in a single pass. Read in place, a row
    of numbers picked up noise from what is around it (1 became 21), and a
    call per cell took seven seconds. The table is read at two sizes and a
    row counts only when both reads agree. On 19 copies of three screenshots
    sizes 1.0 and 1.2 agreed on 185 of 190 rows and never on a wrong one;
    1.0 and 1.4 agreed on 175, and two reads out of three (1.0, 1.4, 1.8)
    outvoted the right one three times: enlarged, a 5 turns into a 6."""
    unread = dict.fromkeys(_NUMBER_ORDER)
    height = int(2 * _NUMBERS_H * pitch)
    gap = np.full((height, 60), 255, np.uint8)
    lines = []
    for x, columns in zip((xl, xr), layout["numbers"]):
        for y in rows:
            cells = []
            for column in _NUMBER_ORDER:
                width = int((0.76 if column == "gold" else layout["kda_width"]) * pitch)
                x1, y1 = int(x + columns[column] * pitch - width / 2), int(y + layout["numbers_y"] * pitch - height / 2)
                cell = img[max(0, y1) : y1 + height, max(0, x1) : x1 + width]
                if cell.shape != (height, width):
                    return [unread] * 10
                cells += [cv2.threshold(cell, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1], gap]
            lines += [np.hstack(cells), np.full((30, sum(c.shape[1] for c in cells)), 255, np.uint8)]
    table = cv2.copyMakeBorder(np.vstack(lines), 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    reads = []
    for scale in (1.0, 1.2):
        sized = cv2.resize(table, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        text = pytesseract.image_to_string(sized, config="--psm 6 -c tessedit_char_whitelist='0123456789 '")
        reads.append([line.split() for line in text.splitlines() if line.strip()])
    if len(reads[0]) != 10 or len(reads[1]) != 10:
        return [unread] * 10
    return [
        dict(zip(_NUMBER_ORDER, map(int, a))) if a == b and len(a) == 4 and all(t.isdigit() for t in a) else unread
        for a, b in zip(*reads)
    ]


@cache
def _printed_names() -> dict[str, dict[str, str]]:
    """{OCR language: {a hero's name as the game prints it: the hero}}."""
    heroes = load_icons(_ASSETS / "hero_avatars")
    return {
        "eng": {hero: hero for hero in heroes},
        "rus": json.loads((_ASSETS / "hero_names_ru.json").read_text(encoding="utf-8")),
    }


def _read_names(img: np.ndarray, xl: float, xr: float, pitch: float, rows: list[float]) -> list[str | None]:
    """The ten heroes by the name printed under each nickname, None where it
    is not a hero's name. Unlike the avatar, the name does not change when
    the hero is dead. The ten strips are read as one table, like the
    numbers, in each language in turn. A language counts only when most of
    the ten lines are heroes in it: read as Latin letters, the Russian
    "Нана" came out as "Hana" and passed for Hanabi. In a language that is
    not here nothing is returned."""
    strips = []
    for side, x in ((1, xl), (-1, xr)):
        for y in rows:
            x1, x2 = sorted((int(x + side * _NAME_X[0] * pitch), int(x + side * _NAME_X[1] * pitch)))
            strip = img[max(0, int(y + _NAME_TOP * pitch)) : int(y + _NAME_BOTTOM * pitch), max(0, x1) : x2]
            strips.append(cv2.threshold(strip, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    width = max(s.shape[1] for s in strips)
    lines = []
    for strip in strips:
        lines += [
            cv2.copyMakeBorder(strip, 0, 0, 0, width - strip.shape[1], cv2.BORDER_CONSTANT, value=255),
            np.full((30, width), 255, np.uint8),
        ]
    table = cv2.copyMakeBorder(np.vstack(lines), 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    for language, printed in _printed_names().items():
        text = pytesseract.image_to_string(table, lang=language, config="--psm 6")
        read = [re.sub(r"[^\w.' -]", "", line).strip() for line in text.splitlines() if line.strip()]
        if len(read) != 10:
            continue
        names = [
            printed.get(next(iter(difflib.get_close_matches(line, printed, n=1, cutoff=0.85)), None))
            for line in read
        ]
        if sum(name is not None for name in names) >= 7:
            return names
    return [None] * 10


def _read_player(colour: np.ndarray, x: float, y: float, pitch: float, enemy: bool, hero: str | None, layout: dict) -> dict:
    """One row of the table; `hero` is the name already read from its text,
    None when the avatar has to tell."""
    side = -1 if enemy else 1
    sure = hero is not None
    if not sure:
        hero, score, lead = best_match(
            _middle(colour, x, y, _AVATAR_R * pitch), load_icons(_ASSETS / "hero_avatars"), _SCALES,
        )
        sure = score >= _HERO_SCORE and lead >= _HERO_LEAD
    player = {
        "hero": hero if sure else _dead_hero(colour, x, y, _AVATAR_R * pitch),
        "hero_sure": sure,
        "enemy": enemy,
        "items": [],
        "spell": None,
    }

    icons = load_icons(_ASSETS / "item_icons")
    for offset in layout["slots"][enemy]:
        patch = _middle(colour, x + offset * pitch, y + layout["slot_y"] * pitch, _SLOT_R * pitch)
        name, score, lead = best_match(patch, icons, _SCALES, _family)
        if score >= _ITEM_SURE or (score >= _ITEM_SCORE and lead >= _ITEM_LEAD):
            player["items"].append(name)

    if not layout["spell"]:
        return player
    patch = _middle(colour, x + side * _SPELL_X * pitch, y + _SPELL_Y * pitch, _SPELL_R * pitch)
    name, score, lead = best_match(patch, load_icons(_ASSETS / "spell_icons"), _SCALES)
    if score >= _SPELL_SCORE and lead >= _SPELL_LEAD:
        player["spell"] = name
    return player


def _own_row(colour: np.ndarray, xl: float, pitch: float, rows: list[float], layout: dict) -> int | None:
    """The player's own row has a brighter blue band behind it. Measured in
    the gaps between item slots, blue minus red was 86 there and 40-50 on
    the four other rows; on the end table 110-121 and 56-73."""
    blueness = []
    for y in rows:
        cy = int(y + layout["slot_y"] * pitch)
        gaps = [int(xl + (a + b) / 2 * pitch) for a, b in pairwise(layout["slots"][0])]
        pixels = np.concatenate([colour[cy - 4 : cy + 4, cx - 4 : cx + 4].reshape(-1, 3) for cx in gaps]).astype(float)
        blueness.append(pixels[:, 0].mean() - pixels[:, 2].mean())
    best = int(np.argmax(blueness))
    return best if blueness[best] - float(np.median(blueness)) >= 20 else None


def _result(img: np.ndarray, xl: float, xr: float, pitch: float, rows: list[float]) -> str | None:
    """"victory" or "defeat" from the title over the end table, None over a
    scoreboard (none there). On the one victory frame the English read was
    "iY VICTORY Y"; DEFEAT and the Russian titles have not been seen."""
    middle = (xl + xr) / 2
    title = img[max(0, int(rows[0] - 2.1 * pitch)) : int(rows[0] - 0.9 * pitch), int(middle - 2.5 * pitch) : int(middle + 2.5 * pitch)]
    title = cv2.threshold(title, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    for language in ("eng", "rus"):
        text = pytesseract.image_to_string(title, lang=language, config="--psm 7").upper()
        for word, result in _RESULTS.items():
            if word in text:
                return result
    return None


def _read(image_bytes: bytes) -> dict | None:
    colour, img = load_for_ocr(image_bytes)
    grid = _grid(colour)
    if grid is None:
        return None
    xl, xr, pitch, rows = grid
    result = _result(img, xl, xr, pitch, rows)
    layout = _SCOREBOARD if result is None else _END
    names = _read_names(img, xl, xr, pitch, rows) if result is None else [None] * 10
    players = [_read_player(colour, xl, y, pitch, False, hero, layout) for y, hero in zip(rows, names[:5])]
    players += [_read_player(colour, xr, y, pitch, True, hero, layout) for y, hero in zip(rows, names[5:])]
    for player, numbers in zip(players, _read_numbers(img, xl, xr, pitch, rows, layout)):
        player.update(numbers)
    return {"players": players, "you": _own_row(colour, xl, pitch, rows, layout), "result": result}


async def recognize_match(image_bytes: bytes) -> dict | None:
    """Read a scoreboard screenshot or the table at the end of a match.
    Returns None when neither is found, otherwise {"players": [5 allies,
    then 5 enemies], "you": index of the player's own row or None,
    "result": "victory" or "defeat" for the end table, None for a
    scoreboard}. A player is {"hero", "hero_sure",
    "enemy", "kills", "deaths", "assists", "gold", "items", "spell"};
    numbers and the spell are None where they could not be read."""
    # OCR and icon matching are CPU-bound; keep the bot's event loop free.
    return await asyncio.to_thread(_read, image_bytes)
