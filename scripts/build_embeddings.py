"""
Precompute CLIP embeddings for all hero icons.
Saves to assets/hero_embeddings.npz

Also generates augmented versions (dark border overlay) to better match
in-game ban bar icons.

Usage:
    python3.12 scripts/build_embeddings.py
"""
import sys
from pathlib import Path
import numpy as np
import torch
import open_clip
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).parent.parent
ICONS_DIR = ROOT / "assets" / "heroes_icons"
IMAGES_DIR = ROOT / "assets" / "heroes_images"
OUT_PATH = ROOT / "assets" / "hero_embeddings.npz"

MODEL_NAME = "ViT-L-14"
PRETRAINED = "openai"


def add_circular_border(img: Image.Image, size: int = 56) -> Image.Image:
    """Simulate in-game circular icon with dark vignette border."""
    img = img.resize((size, size), Image.LANCZOS).convert("RGBA")

    # Dark circular border overlay (like in-game)
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Dark ring at edge
    for r_offset, alpha in [(0, 180), (2, 120), (4, 60)]:
        r = size // 2 - r_offset
        draw.ellipse(
            [size//2 - r, size//2 - r, size//2 + r, size//2 + r],
            outline=(0, 0, 0, alpha), width=3
        )
    img = Image.alpha_composite(img, overlay)
    return img.convert("RGB")


def main():
    print(f"Loading CLIP {MODEL_NAME}...")
    model, _, preprocess = open_clip.create_model_and_transforms(MODEL_NAME, pretrained=PRETRAINED)
    model.eval()

    icons = sorted(ICONS_DIR.glob("*.png"))
    print(f"Found {len(icons)} hero icons")

    names = []
    vecs = []

    for icon_path in icons:
        hero_name = icon_path.stem
        base_img = Image.open(icon_path).convert("RGB")

        # Also load in-game icon if available (from heroes_images/)
        ingame_path = IMAGES_DIR / hero_name / "icon.png"
        ingame_img = Image.open(ingame_path).convert("RGB") if ingame_path.exists() else None

        # Augmentations: official icon + in-game icon + dark border variants
        variants = [
            base_img,
            add_circular_border(base_img, 56),
            add_circular_border(base_img, 48),
        ]
        if ingame_img:
            variants += [
                ingame_img,
                add_circular_border(ingame_img, 56),
            ]

        hero_vecs = []
        for variant in variants:
            t = preprocess(variant).unsqueeze(0)
            with torch.no_grad():
                emb = model.encode_image(t)
                emb = emb / emb.norm(dim=-1, keepdim=True)
            hero_vecs.append(emb.squeeze().numpy())

        # Average embedding across variants
        avg = np.mean(hero_vecs, axis=0)
        avg = avg / np.linalg.norm(avg)

        names.append(hero_name)
        vecs.append(avg)
        print(f"  {hero_name}")

    names_arr = np.array(names)
    vecs_arr = np.stack(vecs)

    np.savez(str(OUT_PATH), names=names_arr, embeddings=vecs_arr)
    print(f"\nSaved {len(names)} embeddings → {OUT_PATH}")


if __name__ == "__main__":
    main()
