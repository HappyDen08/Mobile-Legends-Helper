"""
Main Recommendation Engine — orchestrates all analytics components.

Pipeline:
1. Load precomputed data (meta, counters, synergies, embeddings)
2. Filter candidate heroes (exclude picked/banned)
3. Score each candidate with multi-factor engine
4. Run Monte Carlo simulation on top candidates
5. Generate explanations
6. Return top N recommendations
"""

from dataclasses import dataclass, field
from itertools import permutations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.hero import Hero
from app.db.models.hero_meta import HeroMeta
from app.db.models.hero_counter import HeroCounter
from app.db.models.hero_synergy import HeroSynergy
from app.db.models.hero_embedding import HeroEmbedding
from app.db.models.user_hero_stats import UserHeroStats

from app.services.analytics.scoring import HeroScoringEngine, HeroScore, to_points
from app.services.analytics.monte_carlo import simulate_drafts
from app.services.analytics.explainer import generate_explanation, format_recommendation


# A player who has uploaded their stats is only recommended heroes they play:
# this many matches on the hero over all seasons, or this many in the
# current season (a season is short, so the bar is lower).
MIN_PLAYER_MATCHES = 20
MIN_SEASON_MATCHES = 3
# A hero the player has played this often on the lane asked, in the games
# the app tracked, counts as theirs on that lane whatever the tournaments
# play it as, its meta weighed at this share of a main-lane hero. Both a guess.
MIN_TRACKED_GAMES = 2
TRACKED_LANE_FIT = 0.5
# The bot's lane names -> the names used in heroes.lane_recc.
LANE_RECC = {"Mid": "Mid", "Jungle": "Jungle", "Gold": "Gold", "Exp": "EXP", "Roam": "Roaming"}


@dataclass
class HeroRecommendation:
    hero_id: int
    hero_name: str
    hero_roles: list[str]
    total_score: float
    win_probability: float | None
    reasons: list[str]
    scores_breakdown: dict
    # What is known about the hero in this draft, for a reader of the list
    # rather than of the score: its tournament tier, the player's own record
    # and the known win-rate shifts in points, as (hero name, shift),
    # against the enemies and with the allies.
    tier: str | None = None
    player_matches: int = 0
    player_winrate: float = 0.0
    matchups: list[tuple[str, float]] = field(default_factory=list)
    pairings: list[tuple[str, float]] = field(default_factory=list)


@dataclass
class DraftRecommendationResult:
    recommendations: list[HeroRecommendation]
    ally_heroes: list[str]
    enemy_heroes: list[str]
    # False while the player has uploaded no hero stats: the pick then says
    # nothing about what they can play.
    personalized: bool = False
    # True when no hero the player has MIN_PLAYER_MATCHES on was available.
    outside_pool: bool = False
    # Off-role picks for the chosen lane: (hero, share of its tournament
    # games on that lane), strongest first.
    hidden_pool: list[tuple[str, float]] = field(default_factory=list)
    # The lanes the pick was made for: of the ones the player chose, those
    # the allies' picks leave free. None when the player chose none.
    lanes: list[str] | None = None
    # {lane: ally hero}: where the allies' picks were taken to go.
    ally_lanes: dict[str, str] = field(default_factory=dict)
    # True when every lane the player chose is taken and the pick is for a
    # lane still free instead.
    lanes_taken: bool = False


def _lane_shares(hero: Hero, meta_data: dict[int, dict]) -> dict[str, float]:
    """Share of the hero's games on each lane: from tournaments where they
    are known, otherwise its usual lanes at full weight."""
    shares = meta_data.get(hero.id, {}).get("lanes")
    return shares or {lane: 1.0 for lane, usual in LANE_RECC.items() if usual in (hero.lane_recc or [])}


def _ally_lanes(allies: list[Hero], meta_data: dict[int, dict]) -> dict[str, str]:
    """{lane: ally}: the allies' picks put on lanes, one each, so that the
    shares of their games there add up to the most — Freya goes to the gold
    lane when Argus is there for EXP. An ally left with a lane it does not
    play is not placed."""
    shares = [_lane_shares(hero, meta_data) for hero in allies]
    best = max(
        permutations(LANE_RECC, len(allies)),
        key=lambda order: sum(share.get(lane, 0.0) for share, lane in zip(shares, order)),
        default=(),
    )
    return {lane: hero.name for hero, share, lane in zip(allies, shares, best) if share.get(lane, 0.0) > 0}


class DraftRecommender:
    """Main recommendation engine that wires all components together."""

    def __init__(self):
        self.scoring = HeroScoringEngine()

    async def recommend(
        self,
        session: AsyncSession,
        ally_hero_names: list[str],
        enemy_hero_names: list[str],
        player_id: int | None = None,
        role_needed: str | list[str] | None = None,
        lanes: list[str] | None = None,
        banned_hero_names: list[str] | None = None,
        tracked: dict[str, int] | None = None,
        top_n: int = 3,
        run_simulation: bool = True,
    ) -> DraftRecommendationResult:
        """Full recommendation pipeline. `tracked`: the player's games on the
        lanes asked, by hero, from the games the app tracked."""

        # --- 1. Load all heroes ---
        all_heroes = (await session.execute(select(Hero))).scalars().all()
        name_to_hero = {h.name.lower(): h for h in all_heroes}
        id_to_hero = {h.id: h for h in all_heroes}

        # Resolve names to IDs
        ally_ids = [name_to_hero[n.lower()].id for n in ally_hero_names if n.lower() in name_to_hero]
        enemy_ids = [name_to_hero[n.lower()].id for n in enemy_hero_names if n.lower() in name_to_hero]
        banned_ids = [name_to_hero[n.lower()].id for n in (banned_hero_names or []) if n.lower() in name_to_hero]

        excluded = set(ally_ids + enemy_ids + banned_ids)

        # Team roles from current allies
        team_roles = []
        for aid in ally_ids:
            hero = id_to_hero[aid]
            if hero.role:
                team_roles.extend(hero.role)

        # --- 2. Load precomputed data ---
        # Meta data
        meta_rows = (await session.execute(select(HeroMeta))).scalars().all()
        meta_data = {
            m.hero_id: {
                "win_rate": m.win_rate,
                "pick_rate": m.pick_rate,
                "ban_rate": m.ban_rate,
                "meta_score": m.meta_score,
                "tier": m.tier,
                "lanes": m.lane,
            }
            for m in meta_rows
        }

        # Counter data: (counter_hero_id, hero_id) -> effectiveness
        counter_rows = (await session.execute(select(HeroCounter))).scalars().all()
        counter_data = {
            (c.counter_hero_id, c.hero_id): c.effectiveness
            for c in counter_rows
        }

        # Synergy data
        synergy_rows = (await session.execute(select(HeroSynergy))).scalars().all()
        synergy_data = {
            (s.hero_id, s.synergy_hero_id): s.score
            for s in synergy_rows
        }

        # Embeddings
        emb_rows = (await session.execute(select(HeroEmbedding))).scalars().all()
        embeddings = {e.hero_id: e.vector for e in emb_rows}

        ally_vectors = [embeddings[aid] for aid in ally_ids if aid in embeddings]
        enemy_vectors = [embeddings[eid] for eid in enemy_ids if eid in embeddings]

        # Player stats
        player_stats = {}
        if player_id:
            stats_rows = (await session.execute(
                select(UserHeroStats).where(UserHeroStats.user_id == player_id)
            )).scalars().all()
            # Scoring takes the all-time numbers; a hero known only from the
            # current season table goes in with the season's.
            player_stats = {
                s.hero_id: {
                    "matches": s.matches or s.season_matches,
                    "winrate": s.winrate if s.matches else s.season_winrate,
                    "grade": s.grade,
                    "played": s.matches >= MIN_PLAYER_MATCHES or s.season_matches >= MIN_SEASON_MATCHES,
                }
                for s in stats_rows
            }

        # --- 3. Score all candidates ---
        candidates = [h for h in all_heroes if h.id not in excluded]
        # A player who uploaded stats is offered only heroes they really
        # play. If none of those is free, the pick comes from the full list
        # and the result says so.
        outside_pool = False
        ours = {hero for hero, games in (tracked or {}).items() if games >= MIN_TRACKED_GAMES}
        if player_stats:
            played = [h for h in candidates if player_stats.get(h.id, {}).get("played") or h.name in ours]
            outside_pool = not played
            candidates = played or candidates

        # A lane the player chose narrows the pick to heroes really played
        # there: by the share of the hero's tournament games on that lane
        # where it is known — that is what lets an off-role pick through,
        # Freya for the gold lane or a tank for the EXP lane — and by the
        # hero's usual lanes otherwise. The share also scales the hero's meta.
        lane_fit: dict[int, float] = {}
        scoring_meta = meta_data
        # The lanes the allies have picked for are not the player's to take,
        # whichever of them the player would have liked.
        ally_lanes = _ally_lanes([id_to_hero[ally] for ally in ally_ids], meta_data)
        lanes_taken = False
        if lanes:
            free = [lane for lane in lanes if lane not in ally_lanes]
            lanes_taken = not free
            lanes = free or [lane for lane in LANE_RECC if lane not in ally_lanes] or lanes
            for h in all_heroes:
                lane_fit[h.id] = max(
                    max(_lane_shares(h, meta_data).get(lane, 0.0) for lane in lanes),
                    TRACKED_LANE_FIT if h.name in ours else 0.0,
                )
            fitting = [h for h in candidates if lane_fit[h.id] > 0]
            if not fitting and player_stats:
                outside_pool = True
                fitting = [h for h in all_heroes if h.id not in excluded and lane_fit[h.id] > 0]
            candidates = fitting or candidates
            scoring_meta = {
                hero_id: {**m, "meta_score": m["meta_score"] * lane_fit.get(hero_id, 1.0)}
                for hero_id, m in meta_data.items()
            }
        scored: list[HeroScore] = []

        for hero in candidates:
            hero_roles = hero.role or []
            hero_vector = embeddings.get(hero.id)

            result = self.scoring.score_hero(
                hero_id=hero.id,
                hero_name=hero.name,
                hero_roles=hero_roles,
                enemy_ids=enemy_ids,
                ally_ids=ally_ids,
                team_roles=team_roles,
                meta_data=scoring_meta,
                counter_data=counter_data,
                synergy_data=synergy_data,
                hero_vector=hero_vector,
                ally_vectors=ally_vectors,
                enemy_vectors=enemy_vectors,
                player_stats=player_stats,
                # With a lane given, the class must not count against an
                # off-role pick; team balance still does.
                needed_role=None if lanes else role_needed,
            )
            scored.append(result)

        scored.sort(key=lambda x: x.total_score, reverse=True)
        top_candidates = scored[:top_n * 2]  # take extra for simulation filtering

        # --- 4. Monte Carlo simulation on top candidates ---
        all_hero_ids = [h.id for h in all_heroes]
        simulation_results = {}

        if run_simulation and top_candidates:
            for s in top_candidates[:top_n * 2]:
                sim = simulate_drafts(
                    candidate_hero_id=s.hero_id,
                    candidate_hero_name=s.hero_name,
                    current_allies=ally_ids,
                    current_enemies=enemy_ids,
                    all_hero_ids=all_hero_ids,
                    # The candidate goes in at its strength on the chosen
                    # lane; everyone else keeps their overall meta.
                    meta_data={**meta_data, s.hero_id: scoring_meta.get(s.hero_id, {})},
                    counter_data=counter_data,
                    synergy_data=synergy_data,
                    banned_ids=banned_ids,
                    n_simulations=500,
                )
                simulation_results[s.hero_id] = sim

            # Re-rank with simulation results
            for s in top_candidates:
                sim = simulation_results.get(s.hero_id)
                if sim:
                    # Blend: 70% scoring + 30% simulation
                    s.total_score = 0.7 * s.total_score + 0.3 * sim.win_probability

            top_candidates.sort(key=lambda x: x.total_score, reverse=True)

        # --- 5. Generate explanations ---
        recommendations = []
        for i, s in enumerate(top_candidates[:top_n]):
            hero = id_to_hero[s.hero_id]
            hero_roles = hero.role or []
            meta_info = meta_data.get(s.hero_id, {})
            sim = simulation_results.get(s.hero_id)

            p_stats = player_stats.get(s.hero_id, {})

            # The known matchups and pairings behind the scores, as
            # (hero name, win-rate shift in points).
            counter_details = [
                (id_to_hero[enemy].name, to_points(counter_data.get((s.hero_id, enemy), 5.0))
                 - to_points(counter_data.get((enemy, s.hero_id), 5.0)))
                for enemy in enemy_ids
            ]
            synergy_details = [
                (id_to_hero[ally].name,
                 to_points(synergy_data.get((s.hero_id, ally), synergy_data.get((ally, s.hero_id), 5.0))))
                for ally in ally_ids
            ]

            reasons = generate_explanation(
                score=s,
                hero_roles=hero_roles,
                enemy_names=enemy_hero_names,
                ally_names=ally_hero_names,
                meta_tier=meta_info.get("tier"),
                counter_details=[d for d in counter_details if d[1]],
                synergy_details=[d for d in synergy_details if d[1]],
                player_matches=p_stats.get("matches", 0),
                player_winrate=p_stats.get("winrate", 50.0),
                win_probability=sim.win_probability if sim else None,
            )
            fit = lane_fit.get(s.hero_id, 1.0)
            if meta_info.get("lanes") and 0 < fit < 0.5:
                reasons.insert(0, f"Off-role pick: {fit:.0%} of its tournament games are on this lane")

            recommendations.append(HeroRecommendation(
                hero_id=s.hero_id,
                hero_name=s.hero_name,
                hero_roles=hero_roles,
                total_score=round(s.total_score, 4),
                win_probability=sim.win_probability if sim else None,
                reasons=reasons,
                scores_breakdown={
                    "meta": round(s.meta_score, 3),
                    "counter": round(s.counter_score, 3),
                    "synergy": round(s.synergy_score, 3),
                    "embedding": round(s.embedding_score, 3),
                    "player": round(s.player_score, 3),
                    "role_balance": round(s.role_balance_score, 3),
                },
                tier=meta_info.get("tier"),
                player_matches=p_stats.get("matches", 0),
                player_winrate=p_stats.get("winrate", 0.0),
                matchups=[d for d in counter_details if d[1]],
                pairings=[d for d in synergy_details if d[1]],
            ))

        return DraftRecommendationResult(
            recommendations=recommendations,
            ally_heroes=ally_hero_names,
            enemy_heroes=enemy_hero_names,
            personalized=bool(player_stats),
            outside_pool=outside_pool,
            hidden_pool=[
                (h.name, lane_fit[h.id])
                for h in sorted(candidates, key=lambda h: -scoring_meta.get(h.id, {}).get("meta_score", 0.0))
                if meta_data.get(h.id, {}).get("lanes") and 0 < lane_fit.get(h.id, 1.0) < 0.5
            ][:3],
            lanes=lanes,
            ally_lanes=ally_lanes,
            lanes_taken=lanes_taken,
        )
