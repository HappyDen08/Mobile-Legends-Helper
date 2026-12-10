"""
Local CV-based draft screen parser. No AI required.

Works for any source resolution / aspect ratio: black borders are
trimmed, the canvas is normalized to 1280×720, then UI anchors (ally
panel, enemy panel, ban bar) are detected per-image. Hero/ban slots
are sliced from those anchors instead of being hard-coded.

Supports both screen layouts (Hero Selection + Classic Draft) under
the same code path.
"""

import io
import os
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.services.cv import anchors as anc
from app.services.cv.clip_matcher import clip_matcher
from app.services.cv.effnet_matcher import effnet_matcher, icon_effnet_matcher

# Production debug: when DRAFT_DEBUG=1 the parser dumps every
# parse_draft call to <DRAFT_DEBUG_DIR>/<timestamp>_<id>/ — original,
# canvas, anchor overlay, per-slot crops with top-3 matches, summary.
_DEBUG_ENABLED = os.getenv("DRAFT_DEBUG", "0") not in ("0", "false", "False", "")
_DEBUG_DIR = Path(os.getenv("DRAFT_DEBUG_DIR", "debug_draft_recognition"))

# Fraction of row height to drop from top (flag+spell strip) and bottom
# (nickname strip) when extracting the portrait sub-crop for picks.
_PORTRAIT_TOP_DROP = 0.18
_PORTRAIT_BOT_DROP = 0.22

# Lane icon templates (exp, gold, jungle, mid, roam), cut from screenshots
# at the UI scale of a 1280x576 phone canvas, i.e. 0.8 of the game's
# 1280x720 design canvas.
_GLYPH_DIR = Path(__file__).parents[3] / "assets" / "lane_glyphs"
_GLYPH_SCALE = 0.8
_GLYPH_MATCH = 0.8
_SMALL_GLYPH_MATCH = 0.77

# EfficientNet pick acceptance bounds. Score 0.7+ with margin 0.10+ is a
# strong call; below that the ensemble can still salvage it.
_EFF_ACCEPT = 0.25
_EFF_MARGIN = 0.10

# Per-model "strong" thresholds used by the ensemble. Different score
# scales: EffNet is softmax (sharp), CLIP is cosine (tight 0.7-0.95).
_EFF_STRONG_SCORE = 0.80
_EFF_STRONG_MARGIN = 0.25
_CLIP_STRONG_SCORE = 0.84
_CLIP_STRONG_MARGIN = 0.025

# Toggle: when 0 only EffNet runs (no CLIP load, no ensemble). Useful on
# small VPS where the +1 GB RAM CLIP model isn't affordable.
_CLIP_FALLBACK_ENABLED = os.getenv("ENABLE_CLIP_FALLBACK", "1") not in ("0", "false", "False", "")

def _to_bgr(image_bytes: bytes) -> np.ndarray:
    """
    Decode bytes → BGR, trim black borders, normalize to 1280×720.
    Aspect-distorting resize is fine — the anchor detectors and the CLIP
    matcher both work on the normalized canvas.
    """
    pil = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    bgr = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    return anc.prepare(bgr)


def _has_red_x(patch: np.ndarray) -> bool:
    """Detect if an icon has a red X ban overlay."""
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    # Red hue: 0-10 and 170-180
    mask1 = cv2.inRange(hsv, (0, 100, 100), (10, 255, 255))
    mask2 = cv2.inRange(hsv, (170, 100, 100), (180, 255, 255))
    red_pixels = cv2.countNonZero(mask1 | mask2)
    total = patch.shape[0] * patch.shape[1]
    return red_pixels / total > 0.08  # >8% red pixels = likely banned


def _is_filled_slot(patch: np.ndarray) -> bool:
    """Check if a slot has a hero portrait (not empty/grey/gradient).

    Two signals must both pass:
      * brightness variance — rejects flat grey placeholders;
      * edge density — rejects smooth colour gradients (the red
        "not picked yet" enemy slots have variance but no edges;
        real portraits measure 0.08-0.28 edge ratio vs ~0.03 empty).
    """
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    if float(np.std(gray)) <= 20.0:
        return False
    edges = cv2.Canny(gray, 50, 150)
    edge_ratio = cv2.countNonZero(edges) / edges.size
    return edge_ratio > 0.05


def _is_empty_ally_slot(patch: np.ndarray) -> bool:
    """An ally who hasn't picked yet shows a big lane glyph on a plain
    blue panel: few edges and almost no non-blue colour. The glyph alone
    passes _is_filled_slot and the classifier then names a random hero.

    Thresholds come from 147 labelled ally portraits (none is below
    both) and 28 empty ally slots.
    """
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    edge_ratio = cv2.countNonZero(cv2.Canny(gray, 50, 150)) / gray.size
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    non_blue = (sat > 70) & (val > 70) & ((hue < 85) | (hue > 135))
    return edge_ratio < 0.08 and float(non_blue.mean()) < 0.03


@lru_cache(maxsize=1)
def _lane_glyphs() -> dict[str, np.ndarray]:
    glyphs = {p.stem: cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in sorted(_GLYPH_DIR.glob("*.png"))}
    if len(glyphs) != 5 or any(g is None for g in glyphs.values()):
        raise FileNotFoundError(f"expected 5 lane icon templates in {_GLYPH_DIR}")
    return glyphs


def _lane_glyph(img: np.ndarray, b: anc.Bbox) -> str | None:
    """An ally who has not picked yet shows a big lane icon where the
    portrait would be. _is_empty_ally_slot misses a third of such slots
    (a flag fragment, suggested-hero icons or the camera cut-out push them
    over its thresholds), and what the classifier answers on them is noise
    that changes with every retrain. Best template match measured on 33
    empty slots is 0.96+, on 174 portraits at most 0.63; the lane of the
    best template beats the second best by 0.3+.
    Returns that lane (a template's file name), None for no glyph."""
    h, w = img.shape[:2]
    scale = _GLYPH_SCALE / min(w / anc.CANVAS_W, h / anc.CANVAS_H)
    row = cv2.cvtColor(img[b.y : b.y + int(b.h * 0.8), b.x : b.x2], cv2.COLOR_BGR2GRAY)
    row = cv2.resize(row, None, fx=scale, fy=scale)
    for lane, g in _lane_glyphs().items():
        if g.shape[0] <= row.shape[0] and g.shape[1] <= row.shape[1] and cv2.matchTemplate(row, g, cv2.TM_CCOEFF_NORMED).max() > _GLYPH_MATCH:
            return lane
    return None


def _small_lane_icon(img: np.ndarray, b: anc.Bbox) -> str | None:
    """Once an ally has picked, the game shows the lane they chose as a
    small copy of the lane icon, half the size, under the flag left of the
    portrait. Best match measured on 1455 ally rows without the big icon:
    on drafts at least 0.78 (a row lit up while choosing), mostly 0.84+;
    on frames that are not drafts at most 0.74, on drafts without the icon
    less. Returns that lane, None for no icon."""
    h, w = img.shape[:2]
    scale = 2 * _GLYPH_SCALE / min(w / anc.CANVAS_W, h / anc.CANVAS_H)
    row = cv2.cvtColor(img[b.y : b.y + int(b.h * 0.8), b.x : b.x2], cv2.COLOR_BGR2GRAY)
    row = cv2.resize(row, None, fx=scale, fy=scale)
    score, lane = max(
        (float(cv2.matchTemplate(row, g, cv2.TM_CCOEFF_NORMED).max()), lane)
        for lane, g in _lane_glyphs().items()
        if g.shape[0] <= row.shape[0] and g.shape[1] <= row.shape[1]
    )
    return lane if score > _SMALL_GLYPH_MATCH else None


def _portrait_subcrop(img: np.ndarray, b: anc.Bbox) -> np.ndarray:
    """Take the central portrait region of a row bbox by trimming the
    flag/spell strip on top and the nickname strip on bottom."""
    drop_top = int(b.h * _PORTRAIT_TOP_DROP)
    drop_bot = int(b.h * _PORTRAIT_BOT_DROP)
    y1 = b.y + drop_top
    y2 = b.y2 - drop_bot
    return img[y1:y2, b.x:b.x2]


def _trim_active_highlight(patch: np.ndarray) -> np.ndarray:
    """Cut the bright red panel right of the portrait in the enemy slot
    that is picking right now. With it in the crop the classifier answers
    with a red hero (Balmond was read as X.Borg)."""
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    red = ((hue < 10) | (hue > 170)) & (sat > 150) & (val > 150)
    red_cols = red.mean(axis=0) > 0.8
    keep = len(red_cols)
    while keep > 0 and red_cols[keep - 1]:
        keep -= 1
    return patch[:, :keep]


def _panel(img: np.ndarray, b: anc.Bbox) -> np.ndarray | None:
    """The blue pixels of the bare row panel left of the flag, None when
    too few show. The game paints the panel of a locked pick lighter than
    an unlocked one, and much brighter while that player is choosing.
    Median green measured on 40 screenshots: locked 43-45, shown-only
    31-38, choosing 89+ (or under 10)."""
    y1 = b.y + int(b.h * _PORTRAIT_TOP_DROP)
    y2 = b.y2 - int(b.h * _PORTRAIT_BOT_DROP)
    strip = img[y1:y2, : b.x + 40]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    panel = strip[(hsv[..., 0] >= 100) & (hsv[..., 0] <= 125) & (hsv[..., 1] > 150)]
    return panel if len(panel) >= 50 else None


def _is_choosing_ally_row(img: np.ndarray, b: anc.Bbox) -> bool:
    """That teammate is choosing right now (two at once in a double pick)."""
    panel = _panel(img, b)
    return panel is not None and not 10 <= float(np.median(panel[:, 1])) < 80


def _own_ally_row(img: np.ndarray, rows: list[anc.Bbox]) -> int | None:
    """Index of the player's own row: the game writes their nickname in
    yellow, the others in white. Share of yellow pixels in the nickname
    strip measured on 50 drafts: a yellow name 1.5-8.2, every other name
    at most half of it; some screens show no yellow name at all."""
    shares = []
    for b in rows:
        nick = cv2.cvtColor(img[b.y2 - int(b.h * _PORTRAIT_BOT_DROP) : b.y2, : b.x2 + 140], cv2.COLOR_BGR2HSV)
        hue, sat, val = nick[..., 0], nick[..., 1], nick[..., 2]
        shares.append(float(((hue >= 15) & (hue <= 35) & (sat > 100) & (val > 150)).mean()) * 100)
    if not shares:
        return None
    best = int(np.argmax(shares))
    second = max((s for i, s in enumerate(shares) if i != best), default=0.0)
    return best if shares[best] >= 1.2 and shares[best] >= 1.8 * second else None


def _is_unlocked_ally_row(img: np.ndarray, b: anc.Bbox) -> bool:
    """A teammate can show a hero before locking it: see _panel."""
    panel = _panel(img, b)
    if panel is None:
        return False
    q25, med, q75 = np.percentile(panel[:, 1], [25, 50, 75])
    if 10 <= med < 39:
        # On a tablet the row hugs the screen edge: there is no bare panel
        # and the mask catches flag and portrait pixels instead. A dim panel
        # is flat (IQR 0-4), those pixels are not (17-20) and prove nothing.
        return bool(q75 - q25 <= 8)
    return not 39 <= med < 70


def _ensemble_pick(
    eff_top: list[tuple[str, float]],
    clip_top: list[tuple[str, float]],
) -> tuple[str, float, str]:
    """
    Combine EffNet + CLIP top-2 into a single decision.

    Rules in order of priority:
      1. Both agree on top-1 → accept (strongest signal).
      2. They disagree:
         a. EffNet "strong" and CLIP "weak" → EffNet wins.
         b. CLIP "strong" and EffNet "weak" → CLIP wins.
         c. Both strong but disagree → abstain (conflict = unsure).
         d. Both weak → abstain.

    Returns (name, score, source-tag).
    """
    eff_name, eff_score = (eff_top[0] if eff_top else ("Unknown", 0.0))
    eff_margin = eff_score - (eff_top[1][1] if len(eff_top) > 1 else 0.0)
    clip_name, clip_score = (clip_top[0] if clip_top else ("Unknown", 0.0))
    clip_margin = clip_score - (clip_top[1][1] if len(clip_top) > 1 else 0.0)

    eff_strong = eff_score >= _EFF_STRONG_SCORE and eff_margin >= _EFF_STRONG_MARGIN
    eff_ok = eff_score >= _EFF_ACCEPT and eff_margin >= _EFF_MARGIN
    clip_strong = clip_score >= _CLIP_STRONG_SCORE and clip_margin >= _CLIP_STRONG_MARGIN

    if eff_name != "Unknown" and clip_name != "Unknown" and eff_name == clip_name:
        return eff_name, max(eff_score, clip_score), "agree"

    if eff_strong and not clip_strong:
        return eff_name, eff_score, "effnet"
    if clip_strong and not eff_strong:
        return clip_name, clip_score, "clip"
    if eff_strong and clip_strong:
        # Both confident but disagree — refusing is safer than gambling.
        return "Unknown", max(eff_score, clip_score), "conflict"
    # Neither model is confident. Last-chance EffNet-solo needs a clearly
    # higher bar than the plain accept threshold: weak guesses in the
    # 0.25-0.45 range with CLIP disagreeing are mostly noise (empty or
    # heavily-obscured slots), not recoverable picks.
    if eff_ok and eff_score >= 0.45:
        return eff_name, eff_score, "effnet-only"
    return "Unknown", eff_score, "abstain"


def _extract_picks(
    img: np.ndarray,
    bboxes: list[anc.Bbox],
    debug_acc: list | None = None,
    role: str = "?",
) -> list[tuple[str, float, bool]]:
    """Match ally/enemy portraits via EffNet + CLIP ensemble.

    Both classifiers vote; agreement = trust, disagreement = whichever
    is clearly more confident wins, both confident but disagreeing =
    abstain. If CLIP is disabled via env var, falls back to EffNet only.
    """
    out: list[tuple[str, float, bool]] = []
    for i, b in enumerate(bboxes, 1):
        patch = _portrait_subcrop(img, b)
        # Shown but not locked: a teammate's pre-pick, or the hero the
        # enemy who is choosing right now is hovering.
        tentative = role == "A" and _is_unlocked_ally_row(img, b)
        if role == "E" and patch.size:
            full_w = patch.shape[1]
            patch = _trim_active_highlight(patch)
            tentative = patch.shape[1] < 0.9 * full_w
        skipped = None
        if patch.size == 0:
            skipped = "empty-patch"
        elif not _is_filled_slot(patch):
            skipped = "filled-check-failed"
        elif role == "A" and (_is_empty_ally_slot(patch) or _lane_glyph(img, b) is not None):
            skipped = "empty-ally-slot"

        name, score, used = "Unknown", 0.0, "skipped"
        eff_top: list[tuple[str, float]] = []
        clip_top: list[tuple[str, float]] = []

        if skipped is None:
            pil = Image.fromarray(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB))
            eff_top = effnet_matcher.topk(pil, k=2)
            if _CLIP_FALLBACK_ENABLED:
                try:
                    clip_top = clip_matcher.topk(pil, k=2)
                except Exception:
                    clip_top = []
            name, score, used = _ensemble_pick(eff_top, clip_top)
            if name != "Unknown":
                out.append((name, score, tentative))

        if debug_acc is not None:
            debug_acc.append({
                "role": role, "i": i, "bbox": (b.x, b.y, b.w, b.h),
                "tentative": tentative,
                "patch": patch, "skipped": skipped, "used": used,
                "decision": (name, score),
                "effnet_top3": eff_top[:3] if eff_top else [],
                "clip_top3": clip_top[:3] if clip_top else [],
            })
    return out


def _extract_bans(
    img: np.ndarray,
    bboxes: list[anc.Bbox],
    debug_acc: list | None = None,
) -> list[tuple[str, float]]:
    """Match ban slot icons via the small-icon template matcher (works
    well for ban-style circular icons). The crop is matched as-is: the
    icon model is trained on raw ban crops, and inpainting red pixels to
    hide the ban mark wiped out warm-coloured icons (Aulus, Sun, skin).

    The ban anchor itself is strict enough (top 9% of canvas, ban-only
    circle radius range) that a red-X presence check would just discard
    real bans whose overlay happens to be dim — so we trust the anchor."""
    out: list[tuple[str, float]] = []
    for i, b in enumerate(bboxes, 1):
        patch = img[b.y:b.y2, b.x:b.x2]
        skipped = None
        name, score = "Unknown", 0.0
        if patch.size == 0:
            skipped = "empty-patch"
        elif not _is_filled_slot(patch):
            skipped = "filled-check-failed"
        if skipped is None:
            pil = Image.fromarray(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB))
            name, score = icon_effnet_matcher.match(
                pil, accept=_EFF_ACCEPT, margin=_EFF_MARGIN
            )
            # Low-confidence icon guesses (<0.5) often mix up similar
            # icons (e.g. Silvanna vs Lukas — both blond close-ups).
            # Second opinion: main portrait classifier + CLIP ensemble
            # on the same crop; if it produces a confident
            # answer, it overrides the icon model's weak guess.
            if score < 0.50:
                eff_top = effnet_matcher.topk(pil, k=2)
                clip_top = []
                if _CLIP_FALLBACK_ENABLED:
                    try:
                        clip_top = clip_matcher.topk(pil, k=2)
                    except Exception:
                        clip_top = []
                e_name, e_score, e_src = _ensemble_pick(eff_top, clip_top)
                if e_name != "Unknown" and e_score > score:
                    name, score = e_name, e_score
            # A wrong ban is worse than a missing one: it removes a
            # live hero from the recommendation pool. Drop weak guesses.
            if score < 0.45:
                name = "Unknown"
            if name != "Unknown":
                out.append((name, score))
        if debug_acc is not None:
            debug_acc.append({
                "role": "B", "i": i, "bbox": (b.x, b.y, b.w, b.h),
                "patch": patch, "skipped": skipped,
                "decision": (name, score),
            })
    return out


@dataclass
class DraftResult:
    allies: list[str] = field(default_factory=list)
    enemies: list[str] = field(default_factory=list)
    bans: list[str] = field(default_factory=list)
    ally_scores: list[float] = field(default_factory=list)
    enemy_scores: list[float] = field(default_factory=list)
    ban_scores: list[float] = field(default_factory=list)
    # Allies/enemies whose hero is shown but not locked yet.
    tentative: list[str] = field(default_factory=list)
    # Ally rows top to bottom: the player's own (None when not found), those
    # choosing right now, and the lane of each row: the big icon before the
    # pick, the small one after it.
    own_slot: int | None = None
    choosing: list[int] = field(default_factory=list)
    lanes: list[str | None] = field(default_factory=list)
    screen_type: str = "anchor"
    confidence: float = 0.0


def _save_debug(
    image_bytes: bytes,
    canvas: np.ndarray,
    ally_rows: list[anc.Bbox],
    enemy_rows: list[anc.Bbox],
    ban_slots: list[anc.Bbox],
    debug_acc: list,
    result: "DraftResult",
) -> Path:
    """Dump a full diagnostic bundle for one parse_draft call."""
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
    case = _DEBUG_DIR / stamp
    case.mkdir(parents=True, exist_ok=True)

    (case / "original.bin").write_bytes(image_bytes)
    cv2.imwrite(str(case / "canvas.jpg"), canvas)

    overlay = canvas.copy()
    palette = {"A": (0, 255, 0), "E": (0, 0, 255), "B": (255, 200, 0)}
    for role, boxes in (("A", ally_rows), ("E", enemy_rows), ("B", ban_slots)):
        for i, b in enumerate(boxes, 1):
            cv2.rectangle(overlay, (b.x, b.y), (b.x2, b.y2), palette[role], 2)
            cv2.putText(
                overlay, f"{role}{i}", (b.x, max(12, b.y - 4)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, palette[role], 1,
            )
    cv2.imwrite(str(case / "anchors_overlay.jpg"), overlay)

    lines = [
        f"# parse_draft @ {stamp}",
        "",
        f"allies:  {list(zip(result.allies, [round(s,2) for s in result.ally_scores]))}",
        f"enemies: {list(zip(result.enemies, [round(s,2) for s in result.enemy_scores]))}",
        f"bans:    {list(zip(result.bans, [round(s,2) for s in result.ban_scores]))}",
        "",
        f"anchors: ally={len(ally_rows)} enemy={len(enemy_rows)} ban={len(ban_slots)}",
        "",
        "| slot | bbox | decision | used | skipped | top-3 (effnet) | top-3 (clip) |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in debug_acc:
        slot = f"{d['role']}{d['i']}"
        bbox = d["bbox"]
        dec = f"{d['decision'][0]}:{d['decision'][1]:.2f}"
        if d.get("tentative"):
            dec += " (not locked)"
        skip = d.get("skipped") or ""
        used = d.get("used", "")
        e3 = ", ".join(f"{n}:{s:.2f}" for n, s in d.get("effnet_top3", [])) or "-"
        c3 = ", ".join(f"{n}:{s:.2f}" for n, s in d.get("clip_top3", [])) or "-"
        lines.append(f"| {slot} | {bbox} | {dec} | {used} | {skip} | {e3} | {c3} |")
        if isinstance(d.get("patch"), np.ndarray) and d["patch"].size > 0:
            cv2.imwrite(str(case / f"{slot}.png"), d["patch"])
    (case / "summary.md").write_text("\n".join(lines))
    return case


def parse_draft(image_bytes: bytes) -> DraftResult:
    """
    Decode → normalize → detect anchors → match heroes.
    Picks: EfficientNet → CLIP fallback. Bans: template-match w/ X-mask.
    With DRAFT_DEBUG=1 the call also dumps a per-screen diagnostic bundle.
    """
    effnet_matcher.load()
    icon_effnet_matcher.load()
    if _CLIP_FALLBACK_ENABLED:
        clip_matcher.load()
    img = _to_bgr(image_bytes)

    ally_rows = anc.find_ally_rows(img)
    enemy_rows = anc.find_enemy_rows(img, ally_rows) if ally_rows else []
    ban_slots = anc.find_ban_slots(img)

    debug_acc: list | None = [] if _DEBUG_ENABLED else None
    allies = _extract_picks(img, ally_rows, debug_acc, role="A")
    enemies = _extract_picks(img, enemy_rows, debug_acc, role="E")
    bans = _extract_bans(img, ban_slots, debug_acc)

    result = DraftResult(
        allies=[n for n, _, _ in allies],
        enemies=[n for n, _, _ in enemies],
        bans=[n for n, _ in bans],
        ally_scores=[s for _, s, _ in allies],
        enemy_scores=[s for _, s, _ in enemies],
        ban_scores=[s for _, s in bans],
        tentative=[n for n, _, t in allies + enemies if t],
        own_slot=_own_ally_row(img, ally_rows),
        choosing=[i for i, b in enumerate(ally_rows) if _is_choosing_ally_row(img, b)],
        lanes=[_lane_glyph(img, b) or _small_lane_icon(img, b) for b in ally_rows],
        screen_type="anchor",
    )
    if _DEBUG_ENABLED and debug_acc is not None:
        try:
            _save_debug(image_bytes, img, ally_rows, enemy_rows, ban_slots, debug_acc, result)
        except Exception:
            pass  # debug must never break production
    return result
