"""
Which screen a frame is taken for (app/services/screen_recognition.py),
with the readers stubbed by what they returned on real frames.
"""

import pytest

from app.services import screen_recognition


def stub(monkeypatch, bans=(), scores=(), match=None):
    async def table(image):
        return match

    async def draft(image):
        return {"bans": bans, "ban_scores": scores}

    async def no_stats(image):
        return {"heroes": []}

    monkeypatch.setattr(screen_recognition, "recognize_match", table)
    monkeypatch.setattr(screen_recognition, "recognize_draft", draft)
    monkeypatch.setattr(screen_recognition, "recognize_stats", no_stats)


@pytest.mark.parametrize(("bans", "scores", "screen"), [
    # A draft where one ban was read twice (observation 31).
    (["Kadita", "Hirara", "Lesley", "Marcel", "Eudora", "Freya", "Aamon", "Hirara", "Hanzo", "Belerick"], [1.0] * 10, "draft"),
    # The first ban phase: five bans.
    (["Hirara", "Atlas", "Alpha", "Alice", "Angela"], [1.0, 0.99, 1.0, 1.0, 1.0], "draft"),
    # A frame of a match in progress (observation 52): nine bans, few of them sure.
    (["Marcel", "Helcurt", "Aulus", "Marcel", "Brody", "Diggie", "Marcel", "Julian"],
     [0.984, 0.973, 0.812, 0.902, 1.0, 0.846, 0.997, 0.766], "unknown"),
    # Pure noise: one hero everywhere.
    (["Marcel"] * 10, [1.0] * 10, "unknown"),
], ids=["repeated ban", "five bans", "match in progress", "noise"])
async def test_draft_counts_only_with_five_sure_different_bans(monkeypatch, bans, scores, screen):
    stub(monkeypatch, bans, scores)
    assert (await screen_recognition.recognize_screen(b""))["screen"] == screen


def players(sure, gold, result=None):
    return {"players": [{"hero_sure": i < sure, "gold": 1000 if i < gold else None} for i in range(10)], "result": result}


@pytest.mark.parametrize(("match", "screen"), [
    (players(sure=10, gold=10), "scoreboard"),
    (players(sure=6, gold=6), "scoreboard"),
    # The end-of-match table (observation 60): heroes read, numbers not.
    (players(sure=8, gold=1), "unknown"),
    (players(sure=5, gold=10), "unknown"),
    # The end table: avatars half covered, numbers read.
    (players(sure=5, gold=10, result="victory"), "result"),
    (players(sure=10, gold=5, result="defeat"), "unknown"),
], ids=["all read", "six and six", "end of match unread", "five heroes", "end of match", "end of match, five golds"])
async def test_scoreboard_counts_only_with_six_sure_heroes_and_six_golds(monkeypatch, match, screen):
    stub(monkeypatch, match=match)
    assert (await screen_recognition.recognize_screen(b""))["screen"] == screen
