"""Hero recognition via CLIP image embeddings.

Supports two embedding banks:
    * ``hero_embeddings_multi.npz`` — preferred. Each hero has multiple
      reference embeddings (icon, full portrait, augmented variants). At
      match time we take the MAX cosine similarity across all references
      for a given hero, then return the hero with the highest such score.
    * ``hero_embeddings.npz`` — legacy single-reference bank. Used as a
      fallback if the multi-reference bank is missing.

The multi-reference design is crucial for the draft pipeline because the
same hero appears with very different visuals across the three slot
types (small grey-tinted ban icon, half-revealed enemy portrait, full
ally portrait with player UI on top). One reference per hero cannot span
that distribution.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import torch
from PIL import Image

try:  # CLIP is an optional fallback — production runs fine without it.
    import open_clip  # type: ignore
    _OPEN_CLIP_AVAILABLE = True
except ImportError:
    open_clip = None  # type: ignore
    _OPEN_CLIP_AVAILABLE = False

ROOT = Path(__file__).parent.parent.parent.parent
EMB_MULTI_PATH = ROOT / "assets" / "hero_embeddings_multi.npz"
EMB_LEGACY_PATH = ROOT / "assets" / "hero_embeddings.npz"

MODEL_NAME = "ViT-L-14"
PRETRAINED = "openai"

# Default decision thresholds. Callers can override via match(...) kwargs.
DEFAULT_ACCEPT = 0.84       # top-1 score required to accept a match
DEFAULT_MARGIN = 0.015      # required gap between top-1 and top-2 (different heroes)


class ClipMatcher:
    """Lazy-loading CLIP matcher with multi-reference per-hero scoring."""

    def __init__(self) -> None:
        self._loaded = False
        self._model = None
        self._preprocess = None
        self._names: list[str] = []
        # (M, D) float32 — all reference embeddings stacked
        self._embeddings: np.ndarray | None = None
        # (M,) int32 — hero_index[i] = which hero embedding row i belongs to
        self._hero_index: np.ndarray | None = None

    @property
    def available(self) -> bool:
        return _OPEN_CLIP_AVAILABLE

    def load(self) -> None:
        if self._loaded:
            return
        if not _OPEN_CLIP_AVAILABLE:
            return  # silently no-op; match()/topk() return defaults
        self._model, _, self._preprocess = open_clip.create_model_and_transforms(
            MODEL_NAME, pretrained=PRETRAINED,
        )
        self._model.eval()

        path = EMB_MULTI_PATH if EMB_MULTI_PATH.exists() else EMB_LEGACY_PATH
        data = np.load(str(path))
        self._names = data["names"].tolist()
        self._embeddings = data["embeddings"].astype(np.float32)
        if "hero_index" in data.files:
            self._hero_index = data["hero_index"].astype(np.int32)
        else:
            # Legacy bank: 1 embedding per hero.
            self._hero_index = np.arange(len(self._names), dtype=np.int32)
        self._loaded = True

    # ── core matching ───────────────────────────────────────────────────

    def _encode(self, patch: Image.Image) -> np.ndarray:
        if not self._loaded:
            self.load()
        t = self._preprocess(patch.convert("RGB")).unsqueeze(0)
        with torch.no_grad():
            emb = self._model.encode_image(t)
            emb = emb / emb.norm(dim=-1, keepdim=True)
        return emb.squeeze(0).numpy().astype(np.float32)

    def score(self, patch: Image.Image) -> np.ndarray:
        """Return per-hero score array (len == len(names)).

        Score for hero h = max cosine similarity across all reference
        embeddings tagged with hero index h.
        """
        if not _OPEN_CLIP_AVAILABLE or self._embeddings is None:
            return np.zeros(0, dtype=np.float32)
        emb = self._encode(patch)
        sims = self._embeddings @ emb  # (M,)
        n = len(self._names)
        per_hero = np.full(n, -1.0, dtype=np.float32)
        # Vectorised max-per-group using np.maximum.at
        np.maximum.at(per_hero, self._hero_index, sims)
        return per_hero

    def topk(self, patch: Image.Image, k: int = 5) -> list[tuple[str, float]]:
        if not _OPEN_CLIP_AVAILABLE:
            return []
        scores = self.score(patch)
        if scores.size == 0:
            return []
        idxs = np.argpartition(-scores, min(k, len(scores) - 1))[:k]
        idxs = idxs[np.argsort(-scores[idxs])]
        return [(self._names[i], float(scores[i])) for i in idxs]

    def match(
        self,
        patch: Image.Image,
        *,
        accept: float = DEFAULT_ACCEPT,
        margin: float = DEFAULT_MARGIN,
    ) -> tuple[str, float]:
        """Return ``(hero_name, score)`` or ``("Unknown", score)`` when
        the top score is below ``accept`` or the gap to top-2 < ``margin``.
        Returns ``("Unknown", 0.0)`` if open_clip is not installed.
        """
        top = self.topk(patch, k=2)
        if not top:
            return "Unknown", 0.0
        (name1, s1) = top[0]
        s2 = top[1][1] if len(top) > 1 else 0.0
        if s1 < accept or (s1 - s2) < margin:
            return "Unknown", s1
        return name1, s1

    def match_bytes(self, image_bytes: bytes) -> tuple[str, float]:
        return self.match(Image.open(io.BytesIO(image_bytes)))


clip_matcher = ClipMatcher()
