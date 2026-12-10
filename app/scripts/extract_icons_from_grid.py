"""
Extract hero icons from hero selection grid screenshots (draft phase).

Usage:
    python -m app.scripts.extract_icons_from_grid

Reads all images from assets/examples/Test_icons/,
detects the hero grid, reads hero names via OCR,
and saves icons to assets/heroes_images/<Name>/icon.png
"""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import easyocr

ROOT = Path(__file__).parents[2]
ICONS_DIR = ROOT / "assets" / "examples" / "Test_icons"
OUT_DIR = ROOT / "assets" / "heroes_images"
ICON_SIZE = (128, 128)

# Initialize OCR once
reader = easyocr.Reader(['en'], verbose=False)


def find_hero_grid(img: np.ndarray):
    """
    Find the hero selection grid on the right side of the screen.
    Returns list of (x1, y1, x2, y2, name) tuples for each hero cell.
    """
    h, w = img.shape[:2]

    # The grid is on the right ~60% of the screen
    grid_x_start = int(w * 0.38)
    grid_region = img[:, grid_x_start:]

    gray = cv2.cvtColor(grid_region, cv2.COLOR_BGR2GRAY)

    # Find circular icons using HoughCircles
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    circles = cv2.HoughCircles(
        blurred,
        cv2.HOUGH_GRADIENT,
        dp=1,
        minDist=35,
        param1=50,
        param2=25,
        minRadius=18,
        maxRadius=32
    )

    if circles is None:
        print("  No circles found!")
        return []

    circles = np.round(circles[0, :]).astype(int)
    # Shift x back to full image coordinates
    circles[:, 0] += grid_x_start

    # Filter: only circles in top 80% of image (avoid bottom UI)
    circles = [c for c in circles if c[1] < h * 0.85]

    # Sort by row then column
    circles = sorted(circles, key=lambda c: (round(c[1] / 40) * 40, c[0]))

    return circles


def extract_icon_patch(img: np.ndarray, cx: int, cy: int, r: int) -> np.ndarray:
    """Extract square patch around circle center."""
    pad = int(r * 1.1)
    x1, y1 = max(0, cx - pad), max(0, cy - pad)
    x2, y2 = min(img.shape[1], cx + pad), min(img.shape[0], cy + pad)
    patch = img[y1:y2, x1:x2]
    if patch.size == 0:
        return None
    return patch


def read_hero_name(img: np.ndarray, cx: int, cy: int, r: int) -> str:
    """Read hero name text below the icon circle."""
    h, w = img.shape[:2]
    # Name label is roughly below the circle
    tx1 = max(0, cx - int(r * 1.8))
    tx2 = min(w, cx + int(r * 1.8))
    ty1 = cy + r
    ty2 = min(h, cy + r + int(r * 1.4))

    if ty2 <= ty1 or tx2 <= tx1:
        return ""

    text_patch = img[ty1:ty2, tx1:tx2]
    if text_patch.size == 0:
        return ""

    # Upscale for better OCR
    scale = 3
    text_patch_large = cv2.resize(text_patch, (text_patch.shape[1] * scale, text_patch.shape[0] * scale), interpolation=cv2.INTER_CUBIC)

    # Convert to PIL for easyocr
    results = reader.readtext(text_patch_large, detail=0, paragraph=False)
    if results:
        # Join if multiple parts (e.g. "Luo Yi")
        name = " ".join(results).strip()
        # Clean up common OCR artifacts
        name = name.replace("|", "I").replace("0", "O")
        return name
    return ""


def normalize_name(raw: str) -> str:
    """Normalize OCR name to match existing hero names."""
    # Title case
    name = raw.title()
    # Known corrections
    corrections = {
        "Layla": "Layla",
        "Yi Sun-Shin": "Yi Sun-Shin",
        "Sun": "Sun",
    }
    return corrections.get(name, name)


def process_image(image_path: Path, saved_names: set) -> int:
    print(f"\nProcessing: {image_path.name}")
    img_pil = Image.open(image_path).convert("RGB")
    img = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)

    circles = find_hero_grid(img)
    print(f"  Found {len(circles)} circles")

    saved = 0
    for cx, cy, r in circles:
        patch = extract_icon_patch(img, cx, cy, r)
        if patch is None:
            continue

        name_raw = read_hero_name(img, cx, cy, r)
        if not name_raw:
            continue

        name = normalize_name(name_raw)

        if name in saved_names:
            # Already saved from another screenshot
            continue

        out_dir = OUT_DIR / name
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "icon.png"

        patch_rgb = cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)
        img_out = Image.fromarray(patch_rgb).resize(ICON_SIZE, Image.LANCZOS)
        img_out.save(str(out_path))
        print(f"  Saved: {name} → {out_path.relative_to(ROOT)}")
        saved_names.add(name)
        saved += 1

    return saved


def main():
    images = sorted(ICONS_DIR.glob("*.png"))
    if not images:
        print(f"No PNG files found in {ICONS_DIR}")
        sys.exit(1)

    print(f"Found {len(images)} images to process")
    saved_names = set()
    total = 0

    for img_path in images:
        count = process_image(img_path, saved_names)
        total += count

    print(f"\nDone: {total} new icons saved to assets/heroes_images/")


if __name__ == "__main__":
    main()
