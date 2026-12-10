"""
EfficientNet-B0 hero classifier wrapper.

Loads the trained model at models/hero_classifier.pth (132 heroes,
trained on portrait splashes + augmentations + real draft slots) and
provides a top-k / match interface mirroring ClipMatcher.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms

ROOT = Path(__file__).parent.parent.parent.parent
MODEL_PATH = ROOT / "models" / "hero_classifier.pth"
ICON_MODEL_PATH = ROOT / "models" / "hero_icon_classifier.pth"

IMG_SIZE = 224
ICON_IMG_SIZE = 128
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"

# Thresholds tuned on 9 real draft screenshots: the classifier is sharp
# enough that 0.50 gives strong recall with very few false positives.
DEFAULT_ACCEPT = 0.50
DEFAULT_MARGIN = 0.10


class EffNetMatcher:
    def __init__(self, model_path: Path = MODEL_PATH, img_size: int = IMG_SIZE) -> None:
        self._loaded = False
        self._model: nn.Module | None = None
        self._names: list[str] = []
        self._model_path = model_path
        self._img_size = img_size
        self._transform = transforms.Compose([
            transforms.Resize((img_size, img_size)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])

    def load(self) -> None:
        if self._loaded:
            return
        data = torch.load(str(self._model_path), map_location=DEVICE, weights_only=False)
        m = models.efficientnet_b0()
        m.classifier[1] = nn.Linear(m.classifier[1].in_features, data["num_classes"])
        m.load_state_dict(data["model_state"])
        m.eval()
        m.to(DEVICE)
        self._model = m
        self._names = data["hero_names"]
        self._loaded = True

    def _probs(self, patch: Image.Image) -> np.ndarray:
        if not self._loaded:
            self.load()
        t = self._transform(patch.convert("RGB")).unsqueeze(0).to(DEVICE)
        with torch.no_grad():
            logits = self._model(t)
            probs = torch.softmax(logits, dim=1)[0]
        return probs.cpu().numpy()

    def topk(self, patch: Image.Image, k: int = 5) -> list[tuple[str, float]]:
        probs = self._probs(patch)
        idxs = np.argpartition(-probs, min(k, len(probs) - 1))[:k]
        idxs = idxs[np.argsort(-probs[idxs])]
        return [(self._names[i], float(probs[i])) for i in idxs]

    def match(
        self,
        patch: Image.Image,
        *,
        accept: float = DEFAULT_ACCEPT,
        margin: float = DEFAULT_MARGIN,
    ) -> tuple[str, float]:
        top = self.topk(patch, k=2)
        if not top:
            return "Unknown", 0.0
        (n1, s1) = top[0]
        s2 = top[1][1] if len(top) > 1 else 0.0
        if s1 < accept or (s1 - s2) < margin:
            return "Unknown", s1
        return n1, s1


effnet_matcher = EffNetMatcher()
# Separate model trained on 128×128 ban/icon crops — use this for ban slots.
icon_effnet_matcher = EffNetMatcher(model_path=ICON_MODEL_PATH, img_size=ICON_IMG_SIZE)
