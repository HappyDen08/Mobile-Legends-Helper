#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def sanitize_name(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._ -]+", "", value).strip()
    clean = re.sub(r"\s+", "_", clean)
    return clean or "unknown_hero"


def infer_extension(url: str, default: str = ".png") -> str:
    path = urlparse(url).path.lower()
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        if ext in path:
            return ext
    return default


def download(url: str, dest: Path) -> None:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as resp:
        data = resp.read()
    dest.write_bytes(data)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download hero full photos and icons.")
    parser.add_argument("--input", default="../../data/raw/heroes.json", help="Path to heroes JSON file")
    parser.add_argument(
        "--output-dir",
        default="assets/heroes_images",
        help="Base output directory for hero folders",
    )
    args = parser.parse_args()

    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    heroes = json.loads(input_path.read_text(encoding="utf-8"))

    ok = 0
    failed = 0

    for hero in heroes:
        name = str(hero.get("name", "")).strip()
        full_photo = str(hero.get("full_photo", "")).strip()
        icon = str(hero.get("icon", "")).strip()

        if not name:
            failed += 1
            continue

        hero_dir = output_dir / sanitize_name(name)
        hero_dir.mkdir(parents=True, exist_ok=True)

        try:
            if full_photo:
                fp_ext = infer_extension(full_photo, default=".png")
                download(full_photo, hero_dir / f"full_photo{fp_ext}")

            if icon:
                icon_ext = infer_extension(icon, default=".png")
                download(icon, hero_dir / f"icon{icon_ext}")

            ok += 1
            print(f"[OK] {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"[FAIL] {name}: {exc}")

    print(f"Done. Success: {ok}, Failed: {failed}, Output: {output_dir}")


if __name__ == "__main__":
    main()
