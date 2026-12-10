"""Generate synthetic draft-slot crops for training the portrait classifier.

The crops are saved under ``training/draft_slots/<HeroName>/`` so that
``train_classifier.py`` picks them up automatically (controlled by the
``REAL_SLOT_WEIGHT`` env var — defaults to 12 in that script).

Each hero produces:
    * N_ALLY ally-style crops (narrow, blue-tinted, with name strip)
    * N_ENEMY enemy-style crops (taller, red-tinted, half-revealed)
    * N_BAN ban-style crops (small square, sometimes desaturated/red-tinted)

The synthesis mirrors the augmentation logic in
``app/scripts/build_multi_embeddings.py`` so the CLIP bank and the portrait
classifier see consistent visual distributions.

Usage:
    python -m app.scripts.generate_synthetic_slots [--out training/draft_slots]
    python -m app.scripts.generate_synthetic_slots --ally 30 --enemy 30 --ban 15
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np

HEROES_DIR = ROOT / "assets" / "heroes_images"


def _ban_filter(img: Image.Image, strength: float) -> Image.Image:
    gray = ImageOps.grayscale(img).convert("RGB")
    r, g, b = gray.split()
    arr = np.stack([
        np.clip(np.array(r) * (1.0 + 0.30 * strength), 0, 255).astype(np.uint8),
        np.clip(np.array(g) * (1.0 - 0.30 * strength), 0, 255).astype(np.uint8),
        np.clip(np.array(b) * (1.0 - 0.30 * strength), 0, 255).astype(np.uint8),
    ], axis=-1)
    return Image.fromarray(arr, mode="RGB")


def make_ally(full: Image.Image, rng: random.Random) -> Image.Image:
    w, h = full.size
    top = int(h * rng.uniform(0.00, 0.06))
    bot = int(h * rng.uniform(0.42, 0.65))
    left = int(w * rng.uniform(0.00, 0.12))
    right = int(w * rng.uniform(0.88, 1.00))
    patch = full.crop((left, top, right, bot)).convert("RGB")

    overlay = Image.new("RGB", patch.size, (
        rng.randint(15, 35), rng.randint(40, 70), rng.randint(95, 130),
    ))
    patch = Image.blend(patch, overlay, alpha=rng.uniform(0.06, 0.22))
    patch = ImageEnhance.Brightness(patch).enhance(rng.uniform(0.80, 1.15))
    patch = ImageEnhance.Contrast(patch).enhance(rng.uniform(0.90, 1.25))

    if rng.random() < 0.75:
        draw = ImageDraw.Draw(patch)
        strip_h = int(patch.height * rng.uniform(0.10, 0.24))
        draw.rectangle((0, patch.height - strip_h, patch.width, patch.height),
                       fill=(rng.randint(5, 18), rng.randint(8, 20), rng.randint(20, 36)))
    if rng.random() < 0.6:
        draw = ImageDraw.Draw(patch)
        r = int(min(patch.width, patch.height) * rng.uniform(0.10, 0.18))
        cx = int(patch.width * rng.uniform(0.03, 0.20))
        cy = int(patch.height * rng.uniform(0.05, 0.25))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r),
                     fill=(rng.randint(30, 90), rng.randint(20, 60), rng.randint(20, 60)))
    return patch


def make_enemy(full: Image.Image, rng: random.Random) -> Image.Image:
    w, h = full.size
    top = int(h * rng.uniform(0.00, 0.22))
    bot = int(h * rng.uniform(0.70, 1.00))
    left = int(w * rng.uniform(0.00, 0.06))
    right = int(w * rng.uniform(0.94, 1.00))
    patch = full.crop((left, top, right, bot)).convert("RGB")

    if rng.random() < 0.55:
        overlay_color = (rng.randint(70, 110), rng.randint(15, 40), rng.randint(20, 45))
    else:
        overlay_color = (rng.randint(20, 50), rng.randint(15, 35), rng.randint(20, 40))
    overlay = Image.new("RGB", patch.size, overlay_color)
    patch = Image.blend(patch, overlay, alpha=rng.uniform(0.15, 0.40))
    patch = ImageEnhance.Brightness(patch).enhance(rng.uniform(0.50, 0.95))

    if rng.random() < 0.6:
        draw = ImageDraw.Draw(patch)
        strip_h = int(patch.height * rng.uniform(0.05, 0.12))
        draw.rectangle((0, patch.height - strip_h, patch.width, patch.height), fill=(10, 8, 8))
    return patch


def make_ban(icon: Image.Image, rng: random.Random) -> Image.Image:
    patch = icon.convert("RGB").copy()
    # Random small crop offset and resize (the detector's bounding box is
    # not pixel-perfect — emulate that jitter).
    w, h = patch.size
    inset = int(min(w, h) * rng.uniform(0.0, 0.08))
    patch = patch.crop((inset, inset, w - inset, h - inset))
    if rng.random() < 0.55:
        patch = _ban_filter(patch, strength=rng.uniform(0.4, 1.0))
    if rng.random() < 0.4:
        patch = ImageEnhance.Brightness(patch).enhance(rng.uniform(0.65, 1.15))
    # Add subtle vignette / circular mask (banned slots are circular).
    if rng.random() < 0.7:
        mask = Image.new("L", patch.size, 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((0, 0, patch.width, patch.height), fill=255)
        bg = Image.new("RGB", patch.size, (5, 5, 8))
        patch = Image.composite(patch, bg, mask)
    return patch


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="training/draft_slots", help="Output dir")
    p.add_argument("--ally", type=int, default=20, help="Ally samples per hero")
    p.add_argument("--enemy", type=int, default=20, help="Enemy samples per hero")
    p.add_argument("--ban", type=int, default=10, help="Ban samples per hero")
    args = p.parse_args()

    out_root = ROOT / args.out
    out_root.mkdir(parents=True, exist_ok=True)
    heroes = sorted([d for d in HEROES_DIR.iterdir() if d.is_dir()])
    print(f"Generating for {len(heroes)} heroes → {out_root}")
    print(f"  per hero: ally={args.ally}  enemy={args.enemy}  ban={args.ban}")

    total = 0
    for h in heroes:
        icon_p = h / "icon.png"
        full_p = h / "full_photo.png"
        if not (icon_p.exists() or full_p.exists()):
            continue
        hero_dir = out_root / h.name
        hero_dir.mkdir(exist_ok=True)
        rng = random.Random(hash(h.name) & 0xFFFFFFFF)
        if full_p.exists():
            full = Image.open(full_p).convert("RGB")
            for i in range(args.ally):
                make_ally(full, rng).save(hero_dir / f"synth_ally_{i:03d}.png")
                total += 1
            for i in range(args.enemy):
                make_enemy(full, rng).save(hero_dir / f"synth_enemy_{i:03d}.png")
                total += 1
        if icon_p.exists():
            icon = Image.open(icon_p).convert("RGB")
            for i in range(args.ban):
                make_ban(icon, rng).save(hero_dir / f"synth_ban_{i:03d}.png")
                total += 1
    print(f"Done. {total} synthetic crops written.")


if __name__ == "__main__":
    main()
