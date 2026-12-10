"""
Resolution-independent UI anchor detection for MLBB draft screens.

The draft_parser used to rely on hard-coded pixel regions, which broke on
any aspect ratio other than the reference screenshot. This module finds
real UI elements (flags, panels, ban bar) and derives slot positions
from them, so the parser works on any source resolution.

Pipeline:
    bytes -> trim_black_borders -> normalize_canvas
         -> find_ally_rows (flags on the left)
         -> find_enemy_rows (mirror of ally Ys)
         -> find_ban_bar (top strip morphology)
         -> slice rows/bar into hero/ban slots
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

CANVAS_W = 1280
CANVAS_H = 720

# Top of ally row 1 and bottom of row 5, in px of the game's 1280x720
# design canvas, measured from its vertical centre (median of 41 screenshots).
_ROWS_TOP = -276
_ROWS_BOTTOM = 296


@dataclass
class Bbox:
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.x2, self.y2)


# ── 1. Pre-normalization ─────────────────────────────────────────────────────

def trim_black_borders(img: np.ndarray, threshold: int = 12) -> np.ndarray:
    """
    Crop dead borders from all 4 sides.

    Phase 1 — solid black bars (letterbox added by capture tooling).
    A row/column counts as 'black' if mean AND max intensity are below
    `threshold` (so dim-but-not-black UI doesn't get eaten).

    Phase 2 — dark textured frames (iPad-style decorative borders that
    wrap a 16:9 game area inside a 4:3 screenshot). Those rows are dim
    but textured; the only reliable signal is *colour saturation* — the
    game UI has saturated portraits/icons, the decorative frame doesn't.
    """
    if img.size == 0:
        return img
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img

    # Phase 1: solid-black bars
    row_mean = gray.mean(axis=1)
    row_max = gray.max(axis=1)
    col_mean = gray.mean(axis=0)
    col_max = gray.max(axis=0)
    row_black = (row_mean < threshold) & (row_max < threshold * 3)
    col_black = (col_mean < threshold) & (col_max < threshold * 3)
    h, w = gray.shape
    top = 0
    while top < h and row_black[top]:
        top += 1
    bottom = h
    while bottom > top and row_black[bottom - 1]:
        bottom -= 1
    left = 0
    while left < w and col_black[left]:
        left += 1
    right = w
    while right > left and col_black[right - 1]:
        right -= 1
    if (bottom - top) < h * 0.5 or (right - left) < w * 0.5:
        top, bottom, left, right = 0, h, 0, w
    img = img[top:bottom, left:right]

    # Phase 2: dark textured frame around a saturated game UI.
    # Skip if the image is already mostly content (no significant border).
    if img.ndim != 3 or img.size == 0:
        return img
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    sat = hsv[:, :, 1]
    row_sat = sat.mean(axis=1)
    col_sat = sat.mean(axis=0)

    def _bounds(profile: np.ndarray, frac: float = 0.55) -> tuple[int, int]:
        if profile.size == 0:
            return 0, len(profile)
        thresh = profile.max() * frac
        active = np.where(profile > thresh)[0]
        if active.size == 0:
            return 0, len(profile)
        return int(active[0]), int(active[-1]) + 1

    t2, b2 = _bounds(row_sat)
    l2, r2 = _bounds(col_sat)

    # Only trust phase-2 trim when it removes a substantial border (≥3 %
    # on a side) AND keeps ≥60 % of the image — otherwise it's noise.
    H, W = img.shape[:2]
    if (
        (t2 + (H - b2) + l2 + (W - r2)) >= 0.06 * (H + W) / 2
        and (b2 - t2) >= 0.6 * H
        and (r2 - l2) >= 0.6 * W
    ):
        img = img[t2:b2, l2:r2]

    return img


def normalize_canvas(img: np.ndarray) -> np.ndarray:
    """
    Resize trimmed content to fit inside 1280×720 *preserving aspect*.

    Result dimensions vary by source aspect — 16:9 → 1280×720,
    20:9 → 1280×576, 4:3 (iPad) → 960×720. No black padding is added,
    so anchor fractions (panel = 13 % of width, ban bar = top 9 % of
    height, etc.) always describe real content, not letterbox bars.

    The original stretch-resize broke ban-circle detection on 4:3
    iPad screenshots because round icons became ovals after the y-axis
    was compressed 33 %.
    """
    h, w = img.shape[:2]
    if h <= 0 or w <= 0:
        return img
    scale = min(CANVAS_W / w, CANVAS_H / h)
    if scale >= 1.0:
        return img
    new_w = max(1, int(w * scale))
    new_h = max(1, int(h * scale))
    return cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)


def prepare(img: np.ndarray) -> np.ndarray:
    """trim_black_borders + normalize_canvas in one call."""
    return normalize_canvas(trim_black_borders(img))


# ── 2. Ally row detection via flag anchors ───────────────────────────────────

# Per-row layout (on the normalized 1280×720 canvas), driven by the flag bbox:
#   top of row    = flag.y - small margin
#   bottom of row = flag.y + ~120px (portrait + nickname)
#   left of row   = flag.x
#   right of row  = flag.x2 + ~85px (covers spell icon + portrait width)

def _saturation_mask(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]
    # Flag pixels: saturated AND bright (excludes dark UI bg, excludes greyish text)
    mask = ((s > 90) & (v > 90)).astype(np.uint8) * 255
    return mask


def _row_peaks(profile: np.ndarray, k: int = 5, min_gap_frac: float = 0.10) -> list[int]:
    """
    Pick k peaks from a 1D profile, requiring a minimum vertical gap
    (as fraction of profile length) between selected peaks.
    """
    n = len(profile)
    min_gap = int(n * min_gap_frac)
    # Smooth to suppress flicker
    kernel = max(5, n // 100)
    smoothed = np.convolve(profile, np.ones(kernel) / kernel, mode="same")
    # Greedy peak picking by descending magnitude
    order = np.argsort(-smoothed)
    picked: list[int] = []
    for idx in order:
        if all(abs(idx - p) >= min_gap for p in picked):
            picked.append(int(idx))
            if len(picked) == k:
                break
    picked.sort()
    return picked


def _largest_portrait_blobs(mask: np.ndarray, k: int = 5) -> list[Bbox]:
    """
    From a saturation mask of the left panel, find the k largest
    connected components corresponding to hero portraits.
    Filters out tiny shapes (flags, spell icons, text) by area.
    """
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    boxes: list[tuple[int, Bbox]] = []
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        # Portrait profile: medium-to-large blob with somewhat balanced aspect.
        if area < 800:
            continue
        if cw < 25 or ch < 25:
            continue
        boxes.append((int(area), Bbox(int(x), int(y), int(cw), int(ch))))
    boxes.sort(key=lambda t: -t[0])
    # Take top-k, then sort by Y for ordering.
    top = [b for _, b in boxes[:k]]
    top.sort(key=lambda b: b.y)
    return top


def _find_panel_vrange(
    strip: np.ndarray, side: str = "left", top_skip: int | None = None
) -> tuple[int, int, int, int] | None:
    """
    Find the vertical extent and horizontal extent of an ally/enemy panel
    inside a vertical strip. A panel is the contiguous Y-range where
    saturated content sits (portraits + flags + nicknames).

    Returns (y_top, y_bottom, x_left, x_right) in strip coordinates,
    or None if no panel could be found.
    """
    mask = _saturation_mask(strip)
    # Close gaps so the panel becomes one vertical region.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    # Exclude the top ban-bar zone so it can't merge with the ally panel
    # under lenient gap tolerance. Callers pass the measured bottom of
    # the ban bar; the 16% fallback clears the bar on every layout but
    # cuts into the first row on wide phone screenshots, which squeezes
    # all five rows and shifts them down.
    if top_skip is None:
        top_skip = int(mask.shape[0] * 0.16)
    mask[:top_skip] = 0
    # Exclude the bottom chat/input zone — text overlays leak into row 5
    # otherwise and corrupt the portrait crop.
    bot_skip = int(mask.shape[0] * 0.08)
    mask[-bot_skip:] = 0

    row_profile = mask.sum(axis=1)
    # Threshold: rows with > 3% of mask width saturated count as panel rows.
    # Low enough that rows with only a flag + spell (no portrait yet, e.g.
    # mid-draft) still register.
    thresh = mask.shape[1] * 255 * 0.03
    inside = row_profile > thresh
    if not inside.any():
        return None
    # Pick the longest contiguous run of True values.
    runs: list[tuple[int, int]] = []
    start = None
    for i, v in enumerate(inside):
        if v and start is None:
            start = i
        elif not v and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(inside)))
    if not runs:
        return None
    # Allow merging across short gaps (≤ 10% of strip height — empty hero
    # slots in mid-draft create gaps as wide as a full row).
    gap_tol = max(8, int(strip.shape[0] * 0.10))
    merged: list[tuple[int, int]] = [runs[0]]
    for s, e in runs[1:]:
        ps, pe = merged[-1]
        if s - pe <= gap_tol:
            merged[-1] = (ps, e)
        else:
            merged.append((s, e))
    y_top, y_bot = max(merged, key=lambda r: r[1] - r[0])

    # Horizontal extent: within the panel y-range, find left/right edges
    # of meaningful saturation.
    panel_mask = mask[y_top:y_bot]
    col_profile = panel_mask.sum(axis=0)
    col_thresh = max(1, col_profile.max() * 0.15)
    cols = np.where(col_profile > col_thresh)[0]
    if len(cols) == 0:
        x_l, x_r = 0, mask.shape[1]
    else:
        x_l, x_r = int(cols[0]), int(cols[-1]) + 1
    return y_top, y_bot, x_l, x_r


def _ban_bar_bottom(img: np.ndarray) -> int | None:
    """Y just below the ban icons, or None when no ban bar is found."""
    bans = find_ban_slots(img)
    return max(b.y2 for b in bans) + 4 if bans else None


def find_ally_rows(img: np.ndarray) -> list[Bbox]:
    """
    Locate 5 ally rows by finding the vertical extent of the left ally
    panel, then slicing it into 5 equal strips.

    This is far more robust than trying to detect each portrait as a
    separate blob: portraits often merge in saturation masks because
    they sit flush against each other. The panel itself is one
    contiguous saturated band — its top/bottom give us pitch directly.
    """
    h, w = img.shape[:2]
    strip_w = int(w * 0.13)
    strip = img[:, :strip_w]
    panel = _find_panel_vrange(strip, side="left", top_skip=_ban_bar_bottom(img))
    if panel is None:
        return []
    y_top, y_bot, x_l, x_r = panel
    panel_h = y_bot - y_top
    # Sanity: panel must cover at least 40% of canvas height for 5 rows to fit.
    if panel_h < h * 0.4:
        return []

    # The game lays the rows out on a 1280x720 design canvas scaled to fit
    # the screen and centred vertically; on 41 phone screenshots the panel
    # found above is within 6 px of that. On a 4:3 tablet the hero preview
    # in the middle reaches the side strips and stretches the found panel
    # (by 90 px with Alice's wings), so a panel far from the expected place
    # is replaced by the expected one.
    scale = min(w / CANVAS_W, h / CANVAS_H)
    exp_top = h / 2 + _ROWS_TOP * scale
    exp_bot = h / 2 + _ROWS_BOTTOM * scale
    tol = 0.2 * (exp_bot - exp_top) / 5
    if abs(y_top - exp_top) > tol or abs(y_bot - exp_bot) > tol:
        y_top, y_bot = int(exp_top), int(exp_bot)
        panel_h = y_bot - y_top

    pitch = panel_h / 5.0
    rows: list[Bbox] = []
    for i in range(5):
        ry1 = int(y_top + i * pitch)
        ry2 = int(y_top + (i + 1) * pitch)
        rx1 = max(0, x_l - 2)
        rx2 = min(w, x_r + 4)
        rows.append(Bbox(rx1, ry1, rx2 - rx1, ry2 - ry1))
    return rows


# ── 3. Enemy row detection (mirrors ally Ys, anchored on right panel) ────────

def find_enemy_rows(img: np.ndarray, ally_rows: list[Bbox]) -> list[Bbox]:
    """
    Enemy rows live directly opposite ally rows on the right side of the
    canvas. We reuse the ally Ys (most reliable signal we have) and find
    the right panel's X-extent the same way as for allies, but mirrored.
    """
    if not ally_rows:
        return []
    h, w = img.shape[:2]
    strip_w = int(w * 0.13)
    strip = img[:, w - strip_w:]
    panel = _find_panel_vrange(strip, side="right", top_skip=_ban_bar_bottom(img))
    # Determine X-extent from right strip if found; fall back to mirror of ally.
    if panel is not None:
        _, _, x_l_local, x_r_local = panel
        rx1_global = w - strip_w + x_l_local
        rx2_global = w - strip_w + x_r_local
    else:
        ally_left = min(b.x for b in ally_rows)
        ally_right = max(b.x2 for b in ally_rows)
        rx1_global = w - ally_right
        rx2_global = w - ally_left

    enemies: list[Bbox] = []
    for ally in ally_rows:
        ry1 = ally.y
        ry2 = ally.y2
        enemies.append(
            Bbox(
                max(0, rx1_global - 2),
                ry1,
                min(w, rx2_global + 4) - max(0, rx1_global - 2),
                ry2 - ry1,
            )
        )
    return enemies


# ── 4. Ban bar detection (10 circular icons across the top) ──────────────────

def find_ban_slots(img: np.ndarray) -> list[Bbox]:
    """
    Find ban slots in the top strip — N left + N right of a central
    gap (timer/status text). N is either 3 (Brawl mode) or 5 (Rank).
    Each slot is a circular icon (a hero portrait with red-X overlay,
    or a '?' placeholder during ban phase).

    Strategy: HoughCircles on the top ~13% of the canvas, then cluster
    by Y, split left/right, and return whatever balanced count (3+3 or
    5+5) is most plausible.
    """
    h, w = img.shape[:2]
    # Ban bar lives in the very top of the canvas. 14% is large enough
    # for iPad 4:3 (where the bar sits a bit lower) yet still clears the
    # picker-grid first row on phone layouts (which starts around 18 %).
    top_h = int(h * 0.14)
    strip = img[:top_h]
    gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 3)

    # Ban icons are small circles (radius ≈ 11-22 on a 1280-wide canvas,
    # 13-26 on iPad's 960-wide canvas). Picker-grid hero icons have
    # radius ≥ 28 so the upper bound excludes them.
    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.1,
        minDist=int(w * 0.022),
        param1=80,
        param2=16,
        minRadius=10,
        maxRadius=26,
    )
    if circles is None:
        return []

    raw = circles[0]
    keep = [c for c in raw if c[1] - c[2] >= 0 and c[1] + c[2] <= top_h]
    if len(keep) < 6:
        return []

    ys = np.array([c[1] for c in keep])
    median_y = float(np.median(ys))
    keep = [c for c in keep if abs(c[1] - median_y) < top_h * 0.25]
    if len(keep) < 6:
        return []

    mid = w / 2
    # The middle of the bar is the phase title and timer; Hough fires on
    # its digits, and such circles must not stand in for a ban icon.
    keep = [c for c in keep if abs(c[0] - mid) > w * 0.08]
    left = sorted([c for c in keep if c[0] < mid], key=lambda c: c[0])
    right = sorted([c for c in keep if c[0] >= mid], key=lambda c: c[0])

    # Try 5+5 first, fall back to 3+3.
    target = 5 if (len(left) >= 5 and len(right) >= 5) else 3
    if len(left) < target or len(right) < target:
        return []

    def pick_uniform(circles_side: list[np.ndarray], k: int) -> list[np.ndarray]:
        from itertools import combinations
        if len(circles_side) == k:
            return circles_side
        r = float(np.median([c[2] for c in circles_side]))
        best, score = None, float("inf")
        for combo in combinations(range(len(circles_side)), k):
            picks = [circles_side[i] for i in combo]
            xs = [p[0] for p in picks]
            gaps = np.diff(xs)
            # Hough also fires between two neighbouring icons. A set that
            # includes such ghosts is evenly spaced too, but its circles
            # overlap, which real ban icons never do — it must lose.
            s = float(np.std(gaps)) + (w if gaps.min() < 2 * r else 0)
            if s < score:
                score, best = s, picks
        return best  # type: ignore[return-value]

    left_pick = pick_uniform(left, target)
    right_pick = pick_uniform(right, target)

    picks = list(left_pick) + list(right_pick)
    # Ban icons on one screenshot are the same size, but per-circle Hough
    # radii wobble by a few px and a looser crop flips the icon model
    # (Paquito was read as Faramis), so every slot gets the median radius.
    r = float(np.median([c[2] for c in picks]))
    bboxes: list[Bbox] = []
    for c in picks:
        cx, cy = float(c[0]), float(c[1])
        x1 = int(max(0, cx - r - 2))
        y1 = int(max(0, cy - r - 2))
        x2 = int(min(w, cx + r + 2))
        y2 = int(min(h, cy + r + 2))
        bboxes.append(Bbox(x1, y1, x2 - x1, y2 - y1))
    return bboxes
