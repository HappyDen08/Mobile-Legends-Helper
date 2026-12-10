"""
Extract hero icon templates from real game screenshots.

Usage:
    python -m app.scripts.extract_templates stats screenshot.jpg "Zhuxin,Miya,Layla,Alucard,Freya,Kagura,Natan"

Provide the heroes IN ORDER as they appear in the Favorite Heroes table (top to bottom).
The script crops each row's icon and saves it to assets/heroes_images/<Name>/icon.png

Run this for 2-3 screenshots to build a good template set.
"""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT))

TARGET_W, TARGET_H = 1280, 720
ICON_OUT_SIZE = (128, 128)


def letterbox(image_path: str) -> tuple[np.ndarray, int, int, float]:
    img = Image.open(image_path).convert("RGB")
    src_w, src_h = img.size
    scale = min(TARGET_W / src_w, TARGET_H / src_h)
    new_w, new_h = int(src_w * scale), int(src_h * scale)
    img = img.resize((new_w, new_h), Image.LANCZOS)
    canvas = Image.new("RGB", (TARGET_W, TARGET_H), (0, 0, 0))
    ox, oy = (TARGET_W - new_w) // 2, (TARGET_H - new_h) // 2
    canvas.paste(img, (ox, oy))
    return cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR), ox, oy, scale


def detect_row_centers(img: np.ndarray, oy: int, content_h: int) -> list[int]:
    """Detect row centers via variance profile in icon column x=330-410."""
    ix1, ix2 = 330, 410
    variances = []
    for y in range(oy, oy + content_h - 5):
        patch = img[y:y + 5, ix1:ix2]
        variances.append(float(np.var(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY))))

    centers = []
    last = -60
    threshold = 800.0
    for i, v in enumerate(variances):
        y = oy + i
        if v > threshold and y - last >= 55:
            window = variances[max(0, i - 10): i + 10]
            if v >= max(window):
                centers.append(y)
                last = y

    return centers


def extract_templates(image_path: str, hero_names: list[str]):
    img, ox, oy, scale = letterbox(image_path)
    content_h = TARGET_H - oy * 2
    centers = detect_row_centers(img, oy, content_h)

    print(f"Detected {len(centers)} rows, given {len(hero_names)} hero names")
    if len(centers) < len(hero_names):
        print("WARNING: fewer rows detected than heroes — check screenshot or adjust threshold")

    saved = 0
    for i, name in enumerate(hero_names):
        if i >= len(centers):
            print(f"  Skipping {name} — no row detected")
            continue

        cy = centers[i]
        y1, y2 = cy - 30, cy + 30
        x1, x2 = 330, 410
        patch = img[y1:y2, x1:x2]

        if patch.size == 0:
            print(f"  Skipping {name} — empty patch")
            continue

        # Save as PNG to assets
        out_dir = ROOT / "assets" / "heroes_images" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "icon.png"

        patch_rgb = cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)
        img_out = Image.fromarray(patch_rgb).resize(ICON_OUT_SIZE, Image.LANCZOS)
        img_out.save(str(out_path))
        print(f"  Saved {name} → {out_path} (row center y={cy})")
        saved += 1

    print(f"\nDone: {saved} templates saved")
    print("Rebuild Docker image to include updated assets: make recreate")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python -m app.scripts.extract_templates <screenshot.jpg> <Hero1,Hero2,...>")
        sys.exit(1)

    path = sys.argv[1]
    names = [n.strip() for n in sys.argv[2].split(",") if n.strip()]
    extract_templates(path, names)
