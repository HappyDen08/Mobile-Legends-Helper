"""
Tell a small on-screen icon — a hero avatar, an item, a battle spell — by
comparing it with the game's own icons in assets/ (downloaded by
app/scripts/download_game_icons.py).

The icons are fixed drawings, so a direct comparison is enough and, unlike
a trained classifier, covers every hero and item the moment its file is
there.
"""

from collections.abc import Callable
from functools import cache
from pathlib import Path

import cv2
import numpy as np

_SIDE = 64


@cache
def load_icons(folder: Path) -> dict[str, np.ndarray]:
    icons = {}
    for path in sorted(folder.glob("*.png")):
        rgba = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        # Outside the round icon the files are transparent; a flat grey
        # there keeps it from matching anything.
        alpha = rgba[..., 3:4] / 255.0 if rgba.shape[2] == 4 else 1.0
        bgr = (rgba[..., :3] * alpha + 40 * (1 - alpha)).astype(np.uint8)
        icons[path.stem] = cv2.resize(bgr, (_SIDE, _SIDE), interpolation=cv2.INTER_AREA)
    if not icons:
        raise FileNotFoundError(f"no icons in {folder}; run python -m app.scripts.download_game_icons")
    return icons


def best_match(
    patch: np.ndarray, icons: dict[str, np.ndarray], scales: tuple[int, ...],
    family: Callable[[str], str] | None = None,
) -> tuple[str, float, float]:
    """(name, score, lead over the runner-up) of the icon that `patch` fits
    best. `patch` is the middle of an on-screen icon, without the corners
    that show what is behind it; `scales` are the sizes to try for it on a
    64 px reference, since how far the game zooms an icon is not exact.
    With `family`, icons of the winner's family are not its rivals: the
    lead is over the best icon of another family."""
    scaled = [cv2.resize(patch, (s, s), interpolation=cv2.INTER_AREA) for s in scales]
    scores = sorted(
        (max(float(cv2.matchTemplate(icon, s, cv2.TM_CCOEFF_NORMED).max()) for s in scaled), name)
        for name, icon in icons.items()
    )
    best, name = scores[-1]
    rivals = [score for score, other in scores[:-1] if family is None or family(other) != family(name)]
    return name, best, best - max(rivals)
