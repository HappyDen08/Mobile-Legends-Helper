"""
Train a hero portrait classifier using EfficientNet-B0.
Primary source images: MAIN HERO IMAGE/*.png game portraits
Fallback source images: assets/heroes_images/*/full_photo.png

Augmentation simulates how heroes appear on the draft screen:
- right side cropped (portrait cut off at screen edge)
- dark overlay (draft screen dimming)
- compression artifacts from phone screenshot
"""

import io
import os
import random
from pathlib import Path

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms, models
from PIL import Image, ImageFilter, ImageEnhance
from tqdm import tqdm

FALLBACK_ASSETS_DIR = Path("assets/heroes_images")
GAME_PORTRAITS_DIR = Path("MAIN HERO IMAGE")
REAL_DRAFT_SLOTS_DIR = Path("training/draft_slots")
MODEL_SAVE_PATH = Path("models/hero_classifier.pth")
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"

IMG_SIZE = 224
NUM_AUGMENTED = int(os.getenv("TRAIN_SAMPLES_PER_HERO", "300"))
EPOCHS = int(os.getenv("TRAIN_EPOCHS", "7"))
# How many times a labelled real pick crop is repeated among a hero's
# templates. 1 already memorises them (242/242 on 2026-11-24); at 50 the
# June crops with outdated art pushed out the current art and the model
# lost Paquito on a fresh screenshot.
REAL_SLOT_WEIGHT = int(os.getenv("REAL_SLOT_WEIGHT", "1"))
# Checkpoint to continue from instead of ImageNet weights. A run from
# scratch is a lottery on slots without a real crop: on 2026-11-25 the same
# recipe plus 20 new crops lost 2 held-out slots and added 4 phantom heroes.
INIT_FROM = os.getenv("INIT_FROM")
LR = float(os.getenv("TRAIN_LR", "1e-3"))

CANONICAL_ALIASES = {
    "Aemon": "Aamon",
    "Aldos": "Aldous",
    "Arlot": "Arlott",
    "Belerik": "Belerick",
    "Change": "Chang'e",
    "Darius": "Dyrroth",
    "Fredderin": "Fredrinn",
    "Funny": "Fanny",
    "Gatotkacha": "Gatotkaca",
    "Grok": "Grock",
    "Guinerve": "Guinevere",
    "Helcart": "Helcurt",
    "KImmy": "Kimmy",
    "Karmilla": "Carmilla",
    "Khalid": "Khaleed",
    "Leyla": "Layla",
    "Liliya": "Lylia",
    "Lucas": "Lukas",
    "Mia": "Miya",
    "Minsitar": "Minsitthar",
    "Moskow": "Moskov",
    "Odetta": "Odette",
    "Phasha": "Pharsa",
    "Raphael": "Rafaela",
    "Rubi": "Ruby",
    "Sesilion": "Cecilion",
    "Silvana": "Silvanna",
    "Tammuz": "Thamuz",
    "UraNUS": "Uranus",
    "WanWan": "Wanwan",
    "Yiv": "Yve",
    "Zask": "Zhask",
    "Zuntian": "Zetian",
}


class HeroDataset(Dataset):
    def __init__(self, templates: dict[str, list[Image.Image]], samples_per_hero: int):
        self.hero_names = sorted(templates.keys())
        self.name_to_idx = {n: i for i, n in enumerate(self.hero_names)}
        self.templates = templates
        self.samples_per_hero = samples_per_hero

        # Flat index: (hero_name, sample_idx). Augmentation happens lazily in __getitem__.
        self.index = [
            (name, i) for name in self.hero_names for i in range(samples_per_hero)
        ]

        self.transform = transforms.Compose([
            transforms.Resize((IMG_SIZE, IMG_SIZE)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])

    def _telegram_pass(self, img: Image.Image) -> Image.Image:
        """
        Simulate the Telegram photo-upload pipeline:
          1. *Down*-resize to a small target (so a crop that started at
             256×320 ends up around 128-256 long edge — the same loss
             of detail Telegram introduces).
          2. JPEG re-encode at q=60-85, then decode.
          3. Optional sub-pixel blur from imperfect resampling.

        Importantly the resize ONLY downscales — we never upsize the
        template, which would balloon memory (256→1600 = 36× pixels).
        """
        w, h = img.size
        m = max(w, h)
        # Pick a target shorter than current — only downscale.
        target = random.choice([int(m * 0.4), int(m * 0.55), int(m * 0.75)])
        target = max(48, min(target, m))
        if target < m:
            scale = target / m
            img = img.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))),
                Image.LANCZOS if random.random() < 0.5 else Image.BILINEAR,
            )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=random.randint(60, 85))
        buf.seek(0)
        out = Image.open(buf).convert("RGB")
        if random.random() < 0.25:
            out = out.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.2, 0.6)))
        return out

    def _augment(self, img: Image.Image) -> Image.Image:
        w, h = img.size

        # Already-exported draft slots are wide crops. Do not crop them again,
        # otherwise the only real training signal gets destroyed.
        if w / h >= 1.15:
            if random.random() < 0.5:
                img = ImageEnhance.Brightness(img).enhance(random.uniform(0.75, 1.15))
            if random.random() < 0.5:
                img = ImageEnhance.Contrast(img).enhance(random.uniform(0.85, 1.25))
            if random.random() < 0.25:
                img = ImageEnhance.Color(img).enhance(random.uniform(0.85, 1.15))
            if random.random() < 0.20:
                img = img.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.2, 0.8)))
            if random.random() < 0.35:
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=random.randint(55, 90))
                buf.seek(0)
                img = Image.open(buf).convert("RGB")
            if random.random() < 0.80:
                img = self._telegram_pass(img)
            return img

        # Draft slots are wide dark rectangles that show only part of a portrait.
        # Use variable aspect crops instead of only taking the left side of art.
        if random.random() < 0.85:
            aspect = random.uniform(1.15, 1.85)  # close to 190x120 side slots
            crop_h = random.randint(max(80, int(h * 0.32)), max(90, int(h * 0.72)))
            crop_w = min(w, int(crop_h * aspect))
            if crop_w < int(w * 0.45):
                crop_w = int(w * random.uniform(0.45, 0.95))
            left = random.randint(0, max(0, w - crop_w))
            top = random.randint(0, max(0, h - crop_h))
            img = img.crop((left, top, left + crop_w, top + crop_h))
        else:
            # Full/near-full portrait fallback keeps the model useful for large slots.
            keep_w = random.uniform(0.65, 1.0)
            keep_h = random.uniform(0.55, 1.0)
            crop_w = int(w * keep_w)
            crop_h = int(h * keep_h)
            left = random.randint(0, max(0, w - crop_w))
            top = random.randint(0, max(0, h - crop_h))
            img = img.crop((left, top, left + crop_w, top + crop_h))

        # Simulate team-side blue/red glass overlays and text gradients.
        if random.random() < 0.65:
            side = random.choice([(20, 65, 130), (120, 25, 45), (0, 0, 0)])
            overlay = Image.new("RGB", img.size, side)
            img = Image.blend(img, overlay, alpha=random.uniform(0.10, 0.35))

        if random.random() < 0.45:
            # Dark side fade like the player-name strip on draft slots.
            fade = Image.new("RGB", img.size, (0, 0, 0))
            img = Image.blend(img, fade, alpha=random.uniform(0.10, 0.30))

        # Brightness/contrast (dark draft screen)
        img = ImageEnhance.Brightness(img).enhance(random.uniform(0.35, 1.15))
        img = ImageEnhance.Contrast(img).enhance(random.uniform(0.65, 1.45))

        # Slight color shift
        if random.random() < 0.4:
            img = ImageEnhance.Color(img).enhance(random.uniform(0.6, 1.2))

        # Blur (phone screenshot compression)
        if random.random() < 0.3:
            img = img.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.5, 1.5)))

        # Dark overlay (draft dimming effect)
        if random.random() < 0.5:
            overlay = Image.new("RGB", img.size, (0, 0, 0))
            img = Image.blend(img, overlay, alpha=random.uniform(0.1, 0.45))

        # JPEG compression artifacts (phone screenshot)
        if random.random() < 0.4:
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=random.randint(40, 80))
            buf.seek(0)
            img = Image.open(buf).convert("RGB")

        # Telegram resize+re-encode chain. Most samples go through it so
        # the model treats Telegram artifacts as ordinary input.
        if random.random() < 0.80:
            img = self._telegram_pass(img)

        return img

    def __len__(self):
        return len(self.index)

    def __getitem__(self, idx):
        name, _ = self.index[idx]
        label = self.name_to_idx[name]
        img = self._augment(random.choice(self.templates[name]))
        return self.transform(img), label


def _add_template(templates: dict[str, list[Image.Image]], hero_name: str, path: Path) -> None:
    templates.setdefault(hero_name, []).append(Image.open(path).convert("RGB"))


def load_templates() -> dict[str, list[Image.Image]]:
    templates: dict[str, list[Image.Image]] = {}
    if GAME_PORTRAITS_DIR.exists():
        for portrait in sorted(GAME_PORTRAITS_DIR.glob("*.png")):
            if portrait.stem == "new_draft_example":
                continue
            hero_name = CANONICAL_ALIASES.get(portrait.stem, portrait.stem)
            _add_template(templates, hero_name, portrait)

    for hero_dir in sorted(FALLBACK_ASSETS_DIR.iterdir()):
        if not hero_dir.is_dir():
            continue
        if hero_dir.name in templates:
            continue
        photo = hero_dir / "full_photo.png"
        if not photo.exists():
            print(f"  SKIP {hero_dir.name} — no full_photo.png")
            continue
        _add_template(templates, hero_dir.name, photo)

    if REAL_DRAFT_SLOTS_DIR.exists():
        added = 0
        for hero_dir in sorted(REAL_DRAFT_SLOTS_DIR.iterdir()):
            if not hero_dir.is_dir():
                continue
            hero_name = CANONICAL_ALIASES.get(hero_dir.name, hero_dir.name)
            for image_path in sorted(hero_dir.glob("*")):
                if image_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                    continue
                # Only labelled real pick crops are replayed; synthetic
                # files and ban icons count once. Weighting every file
                # left real pick crops at ~1.5 % of the samples.
                is_real_pick = (
                    image_path.name.startswith("real_")
                    and "_bans_" not in image_path.name
                )
                weight = max(1, REAL_SLOT_WEIGHT) if is_real_pick else 1
                # Load once, append the SAME PIL object — list entries
                # share memory so duplication is free.
                pil = Image.open(image_path).convert("RGB")
                templates.setdefault(hero_name, []).extend([pil] * weight)
                added += 1
        print(
            f"Loaded {added} real draft slot crops from {REAL_DRAFT_SLOTS_DIR} "
            f"(weight={REAL_SLOT_WEIGHT})",
            flush=True,
        )

    total_images = sum(len(images) for images in templates.values())
    print(f"Loaded {len(templates)} heroes / {total_images} source images")
    return templates


def train():
    templates = load_templates()
    num_classes = len(templates)

    print(f"Generating {NUM_AUGMENTED} samples per hero ({num_classes * NUM_AUGMENTED} total)...", flush=True)
    dataset = HeroDataset(templates, samples_per_hero=NUM_AUGMENTED)
    loader = DataLoader(dataset, batch_size=32, shuffle=True, num_workers=0)

    print(f"Device: {DEVICE}", flush=True)

    model = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.DEFAULT)
    model.classifier[1] = nn.Linear(model.classifier[1].in_features, num_classes)
    if INIT_FROM:
        checkpoint = torch.load(INIT_FROM, map_location="cpu", weights_only=True)
        if checkpoint["hero_names"] != dataset.hero_names:
            raise ValueError(f"{INIT_FROM} was trained on a different hero list")
        model.load_state_dict(checkpoint["model_state"])
        print(f"Continuing from {INIT_FROM}", flush=True)
    model = model.to(DEVICE)

    optimizer = torch.optim.Adam(model.parameters(), lr=LR)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=5, gamma=0.5)
    criterion = nn.CrossEntropyLoss()

    MODEL_SAVE_PATH.parent.mkdir(exist_ok=True)
    best_acc = 0.0

    for epoch in range(EPOCHS):
        model.train()
        total_loss = 0
        correct = 0
        total = 0

        pbar = tqdm(loader, desc=f"Epoch {epoch+1}/{EPOCHS}", ncols=100, leave=True)
        for imgs, labels in pbar:
            imgs, labels = imgs.to(DEVICE), labels.to(DEVICE)
            optimizer.zero_grad()
            out = model(imgs)
            loss = criterion(out, labels)
            loss.backward()
            optimizer.step()

            total_loss += loss.item()
            correct += (out.argmax(1) == labels).sum().item()
            total += labels.size(0)
            pbar.set_postfix(loss=f"{loss.item():.3f}", acc=f"{correct/total*100:.1f}%")

        scheduler.step()
        acc = correct / total
        print(f"Epoch {epoch+1:2d}: loss={total_loss/len(loader):.4f}  acc={acc*100:.1f}%", flush=True)

        if acc > best_acc:
            best_acc = acc
            torch.save({
                "model_state": model.state_dict(),
                "hero_names": dataset.hero_names,
                "num_classes": num_classes,
            }, str(MODEL_SAVE_PATH))
            print(f"  ↳ saved checkpoint (best acc={acc*100:.1f}%)", flush=True)

    print(f"\nDone. Best acc: {best_acc*100:.1f}% → {MODEL_SAVE_PATH}", flush=True)
    print(f"Heroes: {dataset.hero_names}", flush=True)


if __name__ == "__main__":
    train()
