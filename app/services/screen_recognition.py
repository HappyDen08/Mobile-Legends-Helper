"""
Tell which game screen an image shows and read it with that screen's
reader: one entry point for a client that sends whatever is on the screen.
"""

from app.services.draft_recognition import recognize_draft
from app.services.match_recognition import recognize_match
from app.services.stats_recognition import recognize_stats


async def recognize_screen(image_bytes: bytes) -> dict:
    """{"screen": "scoreboard", "result", "draft", "stats" or "unknown", "data": what
    that screen's reader returned, None for "unknown"}.

    The readers are tried in turn and each refuses a screen that is not its
    own; how they do was measured on 18 example screens (4 scoreboards, 10
    drafts, 4 statistics pages):
    - the scoreboard reader says no to most other screens at once, and a
      table it does find counts only with six or more heroes it is sure of
      and the gold of six or more players read: 31 real scoreboards had
      9-10 heroes and 9-10 golds, a grid it saw in pure noise no heroes, a
      loading screen and two end-of-match tables (other layout, see
      observations 32, 60 and 68) 6-8 heroes but at most one gold;
    - the same reader reads the table at the end of a match ("result") by
      its title; that counts with the gold of six or more players read:
      the two frames of it had all ten, and 5 and 8 heroes sure (a level
      number and a flag cover the avatars there);
    - the draft reader always returns something, so its answer counts only
      with five or more different banned heroes each read at 0.98 or more:
      46 drafts had 5-10 such, statistics pages none, a scoreboard at most 3,
      and an image of pure noise ten times the same hero at 0.8. Frames of
      a match in progress had at most 3, though up to 9 bans at lower scores
      (Marcel three times at 0.90-1.00). A draft without bans (seen in a
      Classic match: the ban slots show "?") comes out "unknown";
    - the statistics reader read 3-7 heroes on its pages and none elsewhere.
    Screens of other kinds (lobby, the match itself, the medal and rank
    screens after it) came out "unknown" on 47 phone frames.
    """
    match = await recognize_match(image_bytes)
    golds = 0 if match is None else sum(player["gold"] is not None for player in match["players"])
    if match is not None and match["result"] is not None and golds >= 6:
        return {"screen": "result", "data": match}
    if match is not None and sum(player["hero_sure"] for player in match["players"]) >= 6 and golds >= 6:
        return {"screen": "scoreboard", "data": match}
    draft = await recognize_draft(image_bytes)
    if len({hero for hero, score in zip(draft["bans"], draft["ban_scores"]) if score >= 0.98}) >= 5:
        return {"screen": "draft", "data": draft}
    stats = await recognize_stats(image_bytes)
    if stats["heroes"]:
        return {"screen": "stats", "data": stats}
    return {"screen": "unknown", "data": None}
