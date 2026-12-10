"""OCR helpers shared by the readers of game screens (statistics, scoreboard)."""

import re

import cv2
import numpy as np
import pytesseract

# Longer side a screenshot is scaled to before OCR. At the 1280 px Telegram
# delivers, tesseract misreads the small digits; twice that reads cleanly.
# Scaling by the longer side also keeps a tall narrow image from blowing up.
_OCR_SIDE = 2560


def load_for_ocr(image_bytes: bytes) -> tuple[np.ndarray, np.ndarray]:
    """(colour image, inverted grey image), both scaled for OCR."""
    colour = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if colour is None:
        raise ValueError("not an image")
    scale = _OCR_SIDE / max(colour.shape[:2])
    colour = cv2.resize(colour, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # The UI text is light on dark; tesseract expects dark on light.
    return colour, 255 - cv2.cvtColor(colour, cv2.COLOR_BGR2GRAY)


def read_number(img: np.ndarray, words: list[dict], x1: float, x2: float, y: float, h: float, chars: str) -> str:
    """Text of one number cell, or "" when the reads of it disagree.
    The cell is read in two OCR modes. A full-page pass alone is not
    enough — it drops a lone digit and now and then a whole value (the "40"
    of two cards on one screenshot) — but where it did see a number in the
    cell (`words`), that has to agree too: on downscaled copies the two cell
    reads once agreed on 430 for 43."""
    cell = img[max(0, int(y - h)) : int(y + h), max(0, int(x1)) : int(x2)]
    reads = {
        pytesseract.image_to_string(cell, config=f"--psm {mode} -c tessedit_char_whitelist={chars}").strip()
        for mode in (6, 7)
    }
    reads |= {
        w["text"] for w in words
        if x1 <= w["x"] and w["right"] <= x2 and abs(w["y"] - y) < h and re.search(r"\d", w["text"])
    }
    return reads.pop() if len(reads) == 1 else ""
