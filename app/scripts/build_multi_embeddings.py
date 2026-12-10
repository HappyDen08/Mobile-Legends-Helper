"""Build a multi-reference CLIP embedding bank for hero recognition.

For every hero subdir in ``assets/heroes_images/<Hero>/`` we encode each
available reference image (icon, full portrait, augmented variants) and
store them as a ragged matrix indexed by hero. At match time we take
the MAX cosine similarity across that hero's references — this lets a
single bank handle both ban-row icons and pick-column portraits.

Reference variants per hero:
    icon (128x128)
        * icon              — clean
        * icon_ban          — desaturate + red tint (banned-state filter)

    full portrait (240x390)
        * full              — clean
        * full_face         — top-square (face only)
        * full_dark         — dimmed (≈ unrevealed enemy slot)

    synthetic draft-slot crops (geometry-matched to what slot_detector emits)
        * ally_crop_*       — narrow tall crop mimicking the in-row portrait
                              area on the ally side, with a player-name
                              gradient at the bottom and a bluish UI tint
        * enemy_crop_*      — wider-tall crop mimicking the half-transparent
                              enemy panel, with a reddish vignette

Output: ``assets/hero_embeddings_multi.npz`` containing
    names:        (N,) hero name array
    embeddings:   (M, D) float32 normalized embedding matrix
    hero_index:   (M,) int array mapping each embedding row -> hero index

Run with:
    python -m app.scripts.build_multi_embeddings
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np
import open_clip
import torch
from PIL import Image, ImageDraw, ImageEnhance, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

HEROES_DIR = ROOT / "assets" / "heroes_images"
OUT_PATH = ROOT / "assets" / "hero_embeddings_multi.npz"

MODEL_NAME = "ViT-L-14"
PRETRAINED = "openai"

# How many synthetic samples per hero per side. Each one introduces a
# small random variation (crop offset, tint strength, name-strip height).
N_ALLY_SYNTH = 4
N_ENEMY_SYNTH = 3

random.seed(0)


# ────────────────────────────────────────────────────────────────────────
# Augmentations
# ────────────────────────────────────────────────────────────────────────

def _ban_variant(img: Image.Image) -> Image.Image:
    """Approximate the in-game banned-state filter: desaturate + red tint."""
    gray = ImageOps.grayscale(img).convert("RGB")
    r, g, b = gray.split()
    arr = np.stack([
        np.clip(np.array(r) * 1.15, 0, 255).astype(np.uint8),
        np.clip(np.array(g) * 0.75, 0, 255).astype(np.uint8),
        np.clip(np.array(b) * 0.75, 0, 255).astype(np.uint8),
    ], axis=-1)
    return Image.fromarray(arr, mode="RGB")


def _darkened(img: Image.Image, factor: float = 0.55) -> Image.Image:
    arr = (np.array(img.convert("RGB")) * factor).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _face_crop(img: Image.Image) -> Image.Image:
    """Top-square crop — focuses on the face for full-body portraits."""
    w, h = img.size
    if h < w * 1.2:
        return img
    return img.crop((0, 0, w, w))


def _ally_synthetic(full: Image.Image, seed: int) -> Image.Image:
    """Mimic an ally row crop emitted by slot_detector.

    The detector crop is roughly 134 x 73 (working-canvas px), wide-ish.
    Visually it shows the upper portion of the hero portrait with a UI
    overlay strip on top (avatar circle, country flag, emblem letter)
    and a thin player-name gradient at the bottom.
    """
    rng = random.Random(seed)
    w, h = full.size
    # Take the face/upper-torso region.
    top = int(h * rng.uniform(0.00, 0.05))
    bot = int(h * rng.uniform(0.45, 0.62))
    left = int(w * rng.uniform(0.00, 0.10))
    right = int(w * rng.uniform(0.90, 1.00))
    patch = full.crop((left, top, right, bot))

    # Apply mild blue tint and brightness shift (draft UI).
    overlay = Image.new("RGB", patch.size, (20, 50, 110))
    patch = Image.blend(patch.convert("RGB"), overlay, alpha=rng.uniform(0.06, 0.16))
    patch = ImageEnhance.Brightness(patch).enhance(rng.uniform(0.85, 1.10))
    patch = ImageEnhance.Contrast(patch).enhance(rng.uniform(0.95, 1.20))

    # Optional: paint a small dark bar at the bottom (name strip).
    if rng.random() < 0.7:
        draw = ImageDraw.Draw(patch)
        strip_h = int(patch.height * rng.uniform(0.10, 0.22))
        draw.rectangle((0, patch.height - strip_h, patch.width, patch.height), fill=(8, 12, 28))

    # Optional: tiny dark circle in the upper-left (player avatar bleed).
    if rng.random() < 0.55:
        draw = ImageDraw.Draw(patch)
        r = int(min(patch.width, patch.height) * rng.uniform(0.10, 0.18))
        cx = int(patch.width * rng.uniform(0.05, 0.18))
        cy = int(patch.height * rng.uniform(0.10, 0.25))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(40, 35, 30))

    return patch


def _enemy_synthetic(full: Image.Image, seed: int) -> Image.Image:
    """Mimic an enemy panel crop — taller, half-transparent, red-tinted."""
    rng = random.Random(seed)
    w, h = full.size
    # Take a tall slice; vary which vertical portion is visible.
    top = int(h * rng.uniform(0.00, 0.20))
    bot = int(h * rng.uniform(0.70, 1.00))
    left = int(w * rng.uniform(0.00, 0.05))
    right = int(w * rng.uniform(0.95, 1.00))
    patch = full.crop((left, top, right, bot))

    # Reddish/grey tint + reduced brightness (enemy not yet revealed).
    overlay_color = (90, 25, 35) if rng.random() < 0.6 else (40, 25, 25)
    overlay = Image.new("RGB", patch.size, overlay_color)
    patch = Image.blend(patch.convert("RGB"), overlay, alpha=rng.uniform(0.18, 0.36))
    patch = ImageEnhance.Brightness(patch).enhance(rng.uniform(0.55, 0.90))

    # Player-N text at the bottom (a single grey bar).
    if rng.random() < 0.6:
        draw = ImageDraw.Draw(patch)
        strip_h = int(patch.height * rng.uniform(0.06, 0.12))
        draw.rectangle((0, patch.height - strip_h, patch.width, patch.height), fill=(15, 10, 10))

    return patch


# ────────────────────────────────────────────────────────────────────────
# Reference set builder
# ────────────────────────────────────────────────────────────────────────

def reference_set(hero_dir: Path) -> list[tuple[str, Image.Image]]:
    refs: list[tuple[str, Image.Image]] = []
    icon_p = hero_dir / "icon.png"
    full_p = hero_dir / "full_photo.png"
    seed_base = hash(hero_dir.name) & 0xFFFF
    if icon_p.exists():
        icon = Image.open(icon_p).convert("RGB")
        refs.append(("icon", icon))
        refs.append(("icon_ban", _ban_variant(icon)))
    if full_p.exists():
        full = Image.open(full_p).convert("RGB")
        refs.append(("full", full))
        refs.append(("full_face", _face_crop(full)))
        refs.append(("full_dark", _darkened(full)))
        for i in range(N_ALLY_SYNTH):
            refs.append((f"ally_{i}", _ally_synthetic(full, seed_base + i)))
        for i in range(N_ENEMY_SYNTH):
            refs.append((f"enemy_{i}", _enemy_synthetic(full, seed_base + 100 + i)))
    return refs


def main() -> None:
    print(f"Loading CLIP {MODEL_NAME}/{PRETRAINED}...")
    model, _, preprocess = open_clip.create_model_and_transforms(MODEL_NAME, pretrained=PRETRAINED)
    model.eval()

    heroes = sorted([d for d in HEROES_DIR.iterdir() if d.is_dir()])
    print(f"Found {len(heroes)} heroes")

    names: list[str] = []
    embeddings: list[np.ndarray] = []
    hero_index: list[int] = []

    for hidx, hero_dir in enumerate(heroes):
        name = hero_dir.name
        refs = reference_set(hero_dir)
        if not refs:
            print(f"  skip {name} — no reference images")
            continue
        names.append(name)
        batch = torch.stack([preprocess(img) for _, img in refs])
        with torch.no_grad():
            emb = model.encode_image(batch)
            emb = emb / emb.norm(dim=-1, keepdim=True)
        emb_np = emb.numpy().astype(np.float32)
        embeddings.append(emb_np)
        hero_index.extend([len(names) - 1] * len(refs))
        if hidx % 20 == 0:
            print(f"  [{hidx + 1}/{len(heroes)}] {name} → {len(refs)} refs")

    all_emb = np.concatenate(embeddings, axis=0)
    np.savez_compressed(
        OUT_PATH,
        names=np.array(names),
        embeddings=all_emb,
        hero_index=np.array(hero_index, dtype=np.int32),
    )
    print(f"\nSaved {len(names)} heroes, {all_emb.shape[0]} reference embeddings ({all_emb.shape[1]}d)")
    print(f"  → {OUT_PATH}")


if __name__ == "__main__":
    main()
