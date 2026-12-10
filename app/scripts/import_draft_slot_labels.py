"""
Import labeled draft slot crops into the training dataset.

Usage:
    python -m app.scripts.import_draft_slot_labels \
      training/draft_slots_unlabeled/new_draft_example \
      ally_1=Julian ally_2=Vexana enemy_1=Nana enemy_2=Clint

Use empty, none, skip or ? to ignore a slot:
    enemy_5=empty
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.scripts.train_classifier import CANONICAL_ALIASES  # noqa: E402

OUT_ROOT = ROOT / "training" / "draft_slots"
SKIP_LABELS = {"", "?", "skip", "empty", "none", "null"}
LABEL_ALIASES = {
    **CANONICAL_ALIASES,
    "Minsitar": "Minsitthar",
    "Minsittar": "Minsitthar",
    "Popol and Kupa": "Popol And Kupa",
    "Yi Sun-shin": "Yi Sun-Shin",
}


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: python -m app.scripts.import_draft_slot_labels <export-dir> slot=Hero ...")
        return 2

    export_dir = Path(sys.argv[1])
    if not export_dir.exists():
        print(f"Export dir not found: {export_dir}")
        return 1

    imported = 0
    for item in sys.argv[2:]:
        if "=" not in item:
            print(f"Skip invalid arg: {item}")
            continue
        slot, hero_name = item.split("=", 1)
        hero_name = hero_name.strip()
        if hero_name.lower() in SKIP_LABELS:
            continue
        hero_name = LABEL_ALIASES.get(hero_name, hero_name)

        src = export_dir / f"{slot}.jpg"
        if not src.exists():
            print(f"Missing crop: {src}")
            continue

        dst_dir = OUT_ROOT / hero_name
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / f"{export_dir.name}_{slot}.jpg"
        shutil.copy2(src, dst)
        imported += 1
        print(f"{src.name} -> {dst}")

    print(f"Imported {imported} labeled crops")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
