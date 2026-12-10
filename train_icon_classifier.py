"""
Train a hero ICON classifier using EfficientNet-B0.
Primary source images: assets/heroes_icons/*.png (official square icons)
Fallback source images: assets/heroes_images/*/icon.png

Used for: ban icons (top bar) and ally panel slots (left side of draft screen),
both of which show small circular face icons — not the full-body portraits
that train_classifier.py handles.

Augmentation simulates real draft UI:
- circular crop (icon is shown inside a circle)
- red diagonal strike-through (banned heroes)
- brightness/contrast variation
- compression/blur
"""

import io
import os
import random
from pathlib import Path

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms, models
from PIL import Image, ImageFilter, ImageEnhance, ImageDraw

OFFICIAL_ICONS_DIR = Path("assets/heroes_icons")
FALLBACK_ASSETS_DIR = Path("assets/heroes_images")
MODEL_SAVE_PATH = Path("models/hero_icon_classifier.pth")
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"

IMG_SIZE = 128
NUM_AUGMENTED = int(os.getenv("TRAIN_SAMPLES_PER_HERO", "300"))
EPOCHS = int(os.getenv("TRAIN_EPOCHS", "7"))

CANONICAL_ALIASES = {
    "Popol and Kupa": "Popol And Kupa",
    "Yi Sun-shin": "Yi Sun-Shin",
}


class IconDataset(Dataset):
    def __init__(self, templates: dict[str, list[Image.Image]], samples_per_hero: int):
        self.hero_names = sorted(templates.keys())
        self.name_to_idx = {n: i for i, n in enumerate(self.hero_names)}
        self.templates = templates
        self.samples_per_hero = samples_per_hero
        self.index = [
            (name, i) for name in self.hero_names for i in range(samples_per_hero)
        ]

        self.transform = transforms.Compose([
            transforms.Resize((IMG_SIZE, IMG_SIZE)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])

    def _augment(self, img: Image.Image) -> Image.Image:
        # Random scale + small translation (icon is centered but UI may vary)
        scale = random.uniform(0.85, 1.0)
        w, h = img.size
        nw, nh = int(w * scale), int(h * scale)
        if scale < 1.0:
            img = img.resize((nw, nh), Image.LANCZOS)
            canvas = Image.new("RGB", (w, h), (20, 20, 30))
            ox = random.randint(0, w - nw)
            oy = random.randint(0, h - nh)
            canvas.paste(img, (ox, oy))
            img = canvas

        # Circular mask (most draft icons are circle-cropped)
        if random.random() < 0.7:
            mask = Image.new("L", img.size, 0)
            ImageDraw.Draw(mask).ellipse((0, 0, img.size[0], img.size[1]), fill=255)
            bg = Image.new("RGB", img.size, (
                random.randint(0, 60),
                random.randint(0, 40),
                random.randint(20, 80),
            ))
            bg.paste(img, (0, 0), mask)
            img = bg

        # Red strike-through (banned)
        if random.random() < 0.35:
            overlay = img.copy()
            draw = ImageDraw.Draw(overlay)
            w, h = img.size
            draw.line([(w * 0.15, h * 0.85), (w * 0.85, h * 0.15)],
                      fill=(220, 40, 40), width=max(3, w // 16))
            img = Image.blend(img, overlay, alpha=random.uniform(0.5, 0.85))
            # Dim banned icons
            img = ImageEnhance.Brightness(img).enhance(random.uniform(0.4, 0.7))

        img = ImageEnhance.Brightness(img).enhance(random.uniform(0.6, 1.15))
        img = ImageEnhance.Contrast(img).enhance(random.uniform(0.7, 1.3))

        if random.random() < 0.4:
            img = ImageEnhance.Color(img).enhance(random.uniform(0.6, 1.2))

        if random.random() < 0.4:
            img = img.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.4, 1.2)))

        if random.random() < 0.5:
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=random.randint(45, 85))
            buf.seek(0)
            img = Image.open(buf).convert("RGB")

        return img

    def __len__(self):
        return len(self.index)

    def __getitem__(self, idx):
        name, _ = self.index[idx]
        label = self.name_to_idx[name]
        src = random.choice(self.templates[name])
        # Real ban crops are already circle-cropped, dimmed and struck
        # through — the synthetic-icon augmentation would double those
        # effects, so they get only light jitter.
        if getattr(src, "_is_real_crop", False):
            img = src
            if random.random() < 0.5:
                img = ImageEnhance.Brightness(img).enhance(random.uniform(0.8, 1.15))
            if random.random() < 0.5:
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=random.randint(55, 90))
                buf.seek(0)
                img = Image.open(buf).convert("RGB")
        else:
            img = self._augment(src)
        return self.transform(img), label


REAL_DRAFT_SLOTS_DIR = Path("training/draft_slots")
# At 40 the real crops crowded out the icons and a held-out ban flipped
# (Fanny read as Sun); 10 kept all of them on 2026-11-24.
REAL_BAN_WEIGHT = int(os.getenv("REAL_BAN_WEIGHT", "10"))


def load_templates() -> dict[str, list[Image.Image]]:
    templates: dict[str, list[Image.Image]] = {}
    if OFFICIAL_ICONS_DIR.exists():
        for icon in sorted(OFFICIAL_ICONS_DIR.glob("*.png")):
            hero_name = CANONICAL_ALIASES.get(icon.stem, icon.stem)
            templates[hero_name] = [Image.open(icon).convert("RGB")]

    for hero_dir in sorted(FALLBACK_ASSETS_DIR.iterdir()):
        if not hero_dir.is_dir():
            continue
        icon = hero_dir / "icon.png"
        if not icon.exists():
            print(f"  SKIP {hero_dir.name} — no icon.png")
            continue
        # Both arts are kept: heroes_icons holds the pre-revamp icon,
        # heroes_images the current one from the official site.
        templates.setdefault(hero_dir.name, []).append(Image.open(icon).convert("RGB"))
    print(f"Loaded {len(templates)} hero icons")

    # Real labelled ban crops (from the labeling tool) — the strongest
    # signal for icons the synthetic pipeline renders poorly.
    if REAL_DRAFT_SLOTS_DIR.exists():
        added = 0
        for hero_dir in sorted(REAL_DRAFT_SLOTS_DIR.iterdir()):
            if not hero_dir.is_dir():
                continue
            hero_name = CANONICAL_ALIASES.get(hero_dir.name, hero_dir.name)
            if hero_name not in templates:
                continue
            for crop in sorted(hero_dir.glob("real_*ban*")):
                pil = Image.open(crop).convert("RGB")
                pil._is_real_crop = True  # type: ignore[attr-defined]
                templates[hero_name].extend([pil] * max(1, REAL_BAN_WEIGHT))
                added += 1
        print(f"Loaded {added} real ban crops (weight={REAL_BAN_WEIGHT})")
    return templates


def train():
    templates = load_templates()
    num_classes = len(templates)

    dataset = IconDataset(templates, samples_per_hero=NUM_AUGMENTED)
    loader = DataLoader(dataset, batch_size=32, shuffle=True, num_workers=0)

    print(f"Device: {DEVICE} | classes: {num_classes} | samples/hero: {NUM_AUGMENTED}", flush=True)

    model = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.DEFAULT)
    model.classifier[1] = nn.Linear(model.classifier[1].in_features, num_classes)
    model = model.to(DEVICE)

    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=4, gamma=0.5)
    criterion = nn.CrossEntropyLoss()

    MODEL_SAVE_PATH.parent.mkdir(exist_ok=True)
    best_acc = 0.0

    for epoch in range(EPOCHS):
        model.train()
        total_loss = 0
        correct = 0
        total = 0

        for imgs, labels in loader:
            imgs, labels = imgs.to(DEVICE), labels.to(DEVICE)
            optimizer.zero_grad()
            out = model(imgs)
            loss = criterion(out, labels)
            loss.backward()
            optimizer.step()

            total_loss += loss.item()
            correct += (out.argmax(1) == labels).sum().item()
            total += labels.size(0)

        scheduler.step()
        acc = correct / total
        print(f"Epoch {epoch+1:2d}: loss={total_loss/len(loader):.4f}  acc={acc*100:.1f}%", flush=True)

        if acc > best_acc:
            best_acc = acc
            torch.save({
                "model_state": model.state_dict(),
                "hero_names": dataset.hero_names,
                "num_classes": num_classes,
                "img_size": IMG_SIZE,
            }, str(MODEL_SAVE_PATH))
            print(f"  ↳ saved checkpoint (best acc={acc*100:.1f}%)", flush=True)

    print(f"\nDone. Best acc: {best_acc*100:.1f}% → {MODEL_SAVE_PATH}", flush=True)


if __name__ == "__main__":
    train()
