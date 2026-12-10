"""
Public entry point used by the bot. Thin async wrapper around
app.services.cv.draft_parser.parse_draft (anchor-based detection +
trained EfficientNet for picks + template matcher for bans).

This file used to contain the legacy pipeline with hard-coded slot
coordinates and an adaptive layout detector. That code is gone — the
new pipeline is resolution-independent and lives under
app/services/cv/.
"""
from __future__ import annotations

import asyncio
import logging

from app.services.cv.draft_parser import parse_draft

log = logging.getLogger(__name__)


async def recognize_draft(image_bytes: bytes) -> dict:
    """Parse a draft screenshot and return the bot-facing dict."""
    # parse_draft is CPU-bound; offload to default executor so the bot's
    # event loop stays responsive while a screenshot is processed.
    result = await asyncio.to_thread(parse_draft, image_bytes)

    log.info(
        "Draft recognized — allies: %s, enemies: %s, bans: %s",
        result.allies, result.enemies, result.bans,
    )

    return {
        "allies": result.allies,
        "enemies": result.enemies,
        "bans": result.bans,
        "ally_scores": result.ally_scores,
        "enemy_scores": result.enemy_scores,
        "ban_scores": result.ban_scores,
        "tentative": result.tentative,
        # Ally rows top to bottom: see DraftResult.
        "own_slot": result.own_slot,
        "choosing": result.choosing,
        "lanes": [lane.capitalize() if lane else None for lane in result.lanes],
        "layout": result.screen_type,
        "phase": "picking",
        "pick_position": None,
    }
