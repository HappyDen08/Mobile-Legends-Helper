"""
Hero stats recognition for the game's "Favorite Heroes" screen.

Runs locally and reads both of its views:
  * All Seasons — a card per hero with the name, match count and win rate
    as text; the hero icon (a skin there) is not looked at;
  * Current Season — a table with a round avatar instead of the name; the
    avatar is matched against the official ones in assets/hero_avatars.
"""

import asyncio
import re
from pathlib import Path

import numpy as np
import pytesseract

from app.services.cv.icon_match import best_match, load_icons
from app.services.cv.ocr import load_for_ocr, read_number

_MAX_CARDS = 12

_AVATAR_DIR = Path(__file__).parents[2] / "assets" / "hero_avatars"
# Sizes tried for the middle of a table avatar on a 64 px reference: the
# game draws the avatar zoomed in by a factor that is not known exactly.
_AVATAR_SCALES = (30, 36, 42)
# The seven avatars of the first table screenshot scored 0.86-0.95 with the
# best wrong hero at most 0.81 and at least 0.14 behind.
_AVATAR_MIN_SCORE = 0.75
_AVATAR_MIN_MARGIN = 0.08


def _read_words(img: np.ndarray) -> list[dict]:
    data = pytesseract.image_to_data(img, config="--psm 11", output_type=pytesseract.Output.DICT)
    return [
        {"text": text.strip(), "x": x, "right": x + w, "y": y + h / 2, "h": h}
        for text, x, y, w, h in zip(data["text"], data["left"], data["top"], data["width"], data["height"])
        if text.strip()
    ]


def _confirmed(img: np.ndarray, word: dict, chars: str) -> bool:
    """Read the number again from its own box. On a blurry screenshot the
    full-page pass now and then swaps a digit (158 read as 168); on 32
    compressed copies of one screenshot no wrong number passed both reads."""
    pad = word["h"] // 2
    box = img[max(0, int(word["y"] - word["h"])) : int(word["y"] + word["h"]), max(0, word["x"] - pad) : word["right"] + pad]
    again = pytesseract.image_to_string(box, config=f"--psm 7 -c tessedit_char_whitelist={chars}")
    return again.strip() == word["text"]


def _read_cards(img: np.ndarray, words: list[dict]) -> tuple[list[dict], int]:
    """A card reads, top to bottom: name, "Hero Power N", "Matches N",
    "Win Rate N%". Labels start at the card's left edge and values end at
    its right edge. The card's proportions are fixed, so the distance between
    the two label lines gives where its values and its name are."""
    # The screen shows at most nine cards; the cap keeps a crafted image full
    # of "Matches" words from starting hundreds of OCR calls.
    match_labels = [w for w in words if w["text"].lower().endswith("matches")][:_MAX_CARDS]
    win_labels = [w for w in words if w["text"].lower() == "win"]
    heroes = []
    for label in match_labels:
        below = [w for w in win_labels if abs(w["x"] - label["x"]) < label["h"] and 0 < w["y"] - label["y"] < 3 * label["h"]]
        if not below:
            continue
        win = min(below, key=lambda w: w["y"])
        gap = win["y"] - label["y"]
        # Values end 8.5 line gaps right of the labels' left edge and the
        # card's border follows closely. "Win Rate" itself is 3.3 gaps wide.
        right = label["x"] + 8.8 * gap
        # Less than half a gap up and down, or the cell catches a digit of
        # the next line (46 was read as 467).
        half = 0.45 * gap
        matches = read_number(img, words, label["right"] + 0.2 * gap, right, label["y"], half, "0123456789")
        winrate = read_number(img, words, win["x"] + 3.6 * gap, right, win["y"], half, "0123456789.%")
        # 548% is 54.8% with the dot lost.
        if not re.fullmatch(r"\d{1,6}", matches) or not re.fullmatch(r"\d{1,3}(\.\d)?%", winrate) or float(winrate[:-1]) > 100:
            continue
        # The name sits two text lines above "Matches" ("Hero Power" is the
        # line in between). It is read from its own strip: in the full-page
        # pass tesseract sometimes glues it to the hero icon right above.
        top = int(label["y"] - 2.9 * gap)
        if top < 0:
            continue
        strip = img[top : int(label["y"] - 1.8 * gap), max(0, label["x"] - label["h"]) : int(right)]
        # The strip can catch the card border as "|", ":" or a stray letter.
        name = re.sub(r"^[^A-Za-z]+|[^A-Za-z]+$", "", pytesseract.image_to_string(strip, config="--psm 7"))
        name = re.sub(r"^[A-Za-z] | [A-Za-z]$", "", name)
        if not name:
            continue
        heroes.append({
            "name": name,
            "matches": int(matches),
            "winrate": float(winrate.rstrip("%")),
        })
    return heroes, len(match_labels)


def _match_avatar(patch: np.ndarray) -> str | None:
    name, score, lead = best_match(patch, load_icons(_AVATAR_DIR), _AVATAR_SCALES)
    return name if score >= _AVATAR_MIN_SCORE and lead >= _AVATAR_MIN_MARGIN else None


def _table_header(words: list[dict]) -> tuple[dict, dict] | None:
    """The "Heroes" and "Matches" column titles of the season table. The
    screen title also says HEROES, so the pair must share a text line."""
    for hero in (w for w in words if w["text"].lower() == "heroes"):
        for matches in (w for w in words if w["text"].lower() == "matches"):
            if abs(matches["y"] - hero["y"]) < hero["h"] and matches["x"] > hero["right"]:
                return hero, matches
    return None


def _read_table(colour: np.ndarray, img: np.ndarray, words: list[dict], header: tuple[dict, dict]) -> tuple[list[dict], int]:
    hero_title, matches_title = header
    # A row is found by its win rate, the only percentage in the table. The
    # full-page pass cannot be trusted for the match count next to it: a
    # lone digit ("4") is often not reported as a word at all.
    rates = sorted(
        (w for w in words
         if re.fullmatch(r"\d{1,3}(\.\d)?%", w["text"]) and w["y"] > matches_title["y"] + matches_title["h"]
         and w["x"] > matches_title["right"]),
        key=lambda w: w["y"],
    )[:_MAX_CARDS]
    if not rates:
        return [], 0
    gaps = np.diff([w["y"] for w in rates])
    pitch = float(np.median(gaps)) if len(gaps) else 5.0 * rates[0]["h"]
    # The avatar is centred under "Heroes" and about three quarters of a
    # row high. Only its middle is compared: the corners of the square are
    # the row background.
    centre_x = (hero_title["x"] + hero_title["right"]) / 2
    half = 0.23 * pitch
    heroes = []
    for rate in rates:
        # The count sits centred under "Matches".
        count = read_number(img, words, matches_title["x"], matches_title["right"], rate["y"], rate["h"], "0123456789")
        if not re.fullmatch(r"\d{1,6}", count) or float(rate["text"][:-1]) > 100 or not _confirmed(img, rate, "0123456789.%"):
            continue
        x1, y1, x2, y2 = (int(centre_x - half), int(rate["y"] - half), int(centre_x + half), int(rate["y"] + half))
        if x1 < 0 or y1 < 0 or y2 > colour.shape[0]:
            continue  # the row is cut off by the edge of the screenshot
        name = _match_avatar(colour[y1:y2, x1:x2])
        if name is None:
            continue
        heroes.append({
            "name": name,
            "matches": int(count),
            "winrate": float(rate["text"].rstrip("%")),
        })
    return heroes, len(rates)


def _read(image_bytes: bytes) -> dict:
    colour, img = load_for_ocr(image_bytes)
    words = _read_words(img)
    header = _table_header(words)
    if header:
        heroes, seen = _read_table(colour, img, words, header)
    else:
        heroes, seen = _read_cards(img, words)
    return {"heroes": heroes, "unread": seen - len(heroes), "season": header is not None}


async def recognize_stats(image_bytes: bytes) -> dict:
    """Read a Favorite Heroes screenshot.
    Returns {"heroes": [{"name", "matches", "winrate"}, ...], "unread": N,
    "season": bool}. Names from cards are as read by OCR and still have to
    be matched against the hero list; "unread" counts heroes that were seen
    but not read reliably; "season" is True for the Current Season table,
    False for the All Seasons cards."""
    # OCR is CPU-bound; keep the bot's event loop free meanwhile.
    return await asyncio.to_thread(_read, image_bytes)
