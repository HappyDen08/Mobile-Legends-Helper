"""
Whose turn it is on a draft screen and which lane they go to, read from
example screens in Draft_Fresh/ (app/services/cv/draft_parser.py).
"""

from pathlib import Path

import pytest

from app.services.cv import anchors as anc
from app.services.cv.draft_parser import (
    _is_choosing_ally_row,
    _lane_glyph,
    _own_ally_row,
    _small_lane_icon,
    _to_bgr,
)

SCREENS = Path(__file__).parents[1] / "Draft_Fresh"


# The lane of each row: from the big icon before the pick, from the small
# one under the flag after it.
@pytest.mark.parametrize(("name", "own", "choosing", "lanes", "small"), [
    # The player (yellow name, row 4) has picked; row 5 is choosing, its lane shown.
    ("fresh_10.jpg", 3, [4], [None, None, None, None, "mid"], ["gold", "exp", "roam", "jungle", None]),
    # A double pick: rows 1 and 2 are choosing, three rows show their lane.
    ("fresh_02.webp", 4, [0, 1], ["jungle", "roam", "mid", None, None], [None, None, None, "exp", "gold"]),
    # Row 3 is choosing with its panel washed out to white.
    ("fresh_07.webp", 1, [2], [None, None, "exp", None, "roam"], ["gold", "mid", None, "jungle", None]),
])
def test_draft_rows(name, own, choosing, lanes, small):
    img = _to_bgr((SCREENS / name).read_bytes())
    rows = anc.find_ally_rows(img)
    assert _own_ally_row(img, rows) == own
    assert [i for i, b in enumerate(rows) if _is_choosing_ally_row(img, b)] == choosing
    assert [_lane_glyph(img, b) for b in rows] == lanes
    assert [_small_lane_icon(img, b) for b in rows] == small
