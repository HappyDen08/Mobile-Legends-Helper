"""
Multi-Factor Hero Scoring Engine.

Combines all signals into a single hero recommendation score:

score(hero) = w1*meta + w2*counter + w3*synergy + w4*embedding + w5*player + w6*role_balance

All sub-scores are normalized to [0, 1] before combining.
"""

import numpy as np
from dataclasses import dataclass, field


@dataclass
class ScoringWeights:
    meta: float = 0.20
    counter: float = 0.25
    synergy: float = 0.20
    embedding: float = 0.10
    player: float = 0.15
    role_balance: float = 0.10


@dataclass
class HeroScore:
    hero_id: int
    hero_name: str
    total_score: float = 0.0
    meta_score: float = 0.0
    counter_score: float = 0.0
    synergy_score: float = 0.0
    embedding_score: float = 0.0
    player_score: float = 0.0
    role_balance_score: float = 0.0
    reasons: list[str] = field(default_factory=list)


ROLE_SLOTS = {"Tank", "Fighter", "Assassin", "Mage", "Marksman", "Support"}

# hero_counters.effectiveness and hero_synergies.score are on a 0-10 scale
# with 5 as "no difference": 0.45 for each point of win rate a matchup or a
# pairing shifts, so that the 10 points of the strongest ones nearly reach
# the ends.
_PER_POINT = 0.45
# Points of win rate, summed over the enemies or the allies, that take a
# matchup score from the neutral 0.5 to its end.
_FULL_SWING = 10.0


def to_effectiveness(points: float) -> float:
    """A win-rate shift in points -> the stored 0-10 scale."""
    return round(max(0.0, min(10.0, 5.0 + _PER_POINT * points)), 2)


def to_points(effectiveness: float) -> float:
    """The stored 0-10 scale -> the win-rate shift in points."""
    return (effectiveness - 5.0) / _PER_POINT


class HeroScoringEngine:
    def __init__(self, weights: ScoringWeights | None = None):
        self.weights = weights or ScoringWeights()

    def compute_meta_score(
        self,
        hero_id: int,
        meta_data: dict[int, dict],
    ) -> float:
        """
        meta_data: {hero_id: {"win_rate": float, "pick_rate": float, "ban_rate": float, "meta_score": float}}
        Returns normalized score [0, 1].
        """
        data = meta_data.get(hero_id)
        if not data:
            return 0.3  # below average default
        return data.get("meta_score", 0.3)

    def compute_counter_score(
        self,
        hero_id: int,
        enemy_ids: list[int],
        counter_data: dict[tuple[int, int], float],
    ) -> float:
        """
        counter_data: {(counter_hero_id, countered_hero_id): effectiveness}
        Returns how the hero stands against the enemy team [0, 1], 0.5 when
        nothing is known. The known matchups are added up, for and against:
        averaged with the unknown ones, as it was, one good matchup out of
        four enemies moved the score by a hundredth.
        """
        points = sum(
            to_points(counter_data.get((hero_id, enemy_id), 5.0)) - to_points(counter_data.get((enemy_id, hero_id), 5.0))
            for enemy_id in enemy_ids
        )
        return float(np.clip(0.5 + points / (2 * _FULL_SWING), 0, 1))

    def compute_synergy_score(
        self,
        hero_id: int,
        ally_ids: list[int],
        synergy_data: dict[tuple[int, int], float],
    ) -> float:
        """
        synergy_data: {(hero_a, hero_b): synergy_score}, a pair stored once
        Returns how the hero goes with the allies [0, 1], 0.5 when nothing
        is known: the known pairings added up, good and bad.
        """
        points = sum(
            to_points(synergy_data.get((hero_id, ally_id), synergy_data.get((ally_id, hero_id), 5.0)))
            for ally_id in ally_ids
        )
        return float(np.clip(0.5 + points / (2 * _FULL_SWING), 0, 1))

    def compute_embedding_score(
        self,
        hero_vector: list[float] | None,
        ally_vectors: list[list[float]],
        enemy_vectors: list[list[float]],
    ) -> float:
        """
        Use cosine similarity:
        - High similarity with allies = good synergy (bonus)
        - High distance from enemies = different approach (bonus for counter)
        Returns [0, 1].
        """
        if hero_vector is None:
            return 0.5

        hv = np.array(hero_vector)

        # Synergy with allies
        ally_sim = 0.5
        if ally_vectors:
            ally_center = np.mean(ally_vectors, axis=0)
            cos_sim = np.dot(hv, ally_center) / (np.linalg.norm(hv) * np.linalg.norm(ally_center) + 1e-8)
            ally_sim = (cos_sim + 1) / 2  # normalize from [-1,1] to [0,1]

        # Counter enemies
        enemy_dist = 0.5
        if enemy_vectors:
            enemy_center = np.mean(enemy_vectors, axis=0)
            cos_sim = np.dot(hv, enemy_center) / (np.linalg.norm(hv) * np.linalg.norm(enemy_center) + 1e-8)
            # Lower similarity = better counter (different playstyle)
            enemy_dist = (1 - cos_sim) / 2  # high when dissimilar

        return float(0.6 * ally_sim + 0.4 * enemy_dist)

    def compute_player_score(
        self,
        hero_id: int,
        player_stats: dict[int, dict],
    ) -> float:
        """
        player_stats: {hero_id: {"matches": int, "winrate": float, "grade": str}}
        Returns personalized preference score [0, 1].
        """
        stats = player_stats.get(hero_id)
        if not stats:
            return 0.3  # never played = low preference

        matches = stats.get("matches", 0)
        winrate = stats.get("winrate", 50.0)
        grade = stats.get("grade", "B")

        # Experience bonus (log scale, capped)
        exp_bonus = min(np.log1p(matches) / np.log1p(200), 1.0)

        # Winrate bonus
        wr_bonus = (winrate - 40) / 30  # 40% = 0, 70% = 1
        wr_bonus = max(0, min(1, wr_bonus))

        # Grade bonus
        grade_map = {"S+": 1.0, "S": 0.9, "A+": 0.8, "A": 0.7, "B+": 0.6, "B": 0.5, "C": 0.3, "D": 0.1}
        grade_bonus = grade_map.get(grade, 0.4)

        return float(0.4 * exp_bonus + 0.35 * wr_bonus + 0.25 * grade_bonus)

    def compute_role_balance_score(
        self,
        hero_roles: list[str],
        team_roles: list[str],
        needed_role: str | list[str] | None = None,
    ) -> float:
        """
        Score based on team composition balance.
        Rewards filling missing roles, penalizes redundant roles.
        needed_role can be a single role string or a list of acceptable roles.
        """
        if needed_role:
            needed = needed_role if isinstance(needed_role, list) else [needed_role]
            # Check if hero matches any of the needed roles
            if any(r in hero_roles for r in needed):
                return 0.9
            return 0.3

        # Count existing roles in team
        role_counts = {}
        for r in team_roles:
            role_counts[r] = role_counts.get(r, 0) + 1

        # Check if this hero fills a missing role
        fills_gap = False
        for r in hero_roles:
            if role_counts.get(r, 0) == 0:
                fills_gap = True
                break

        # Check for duplicate roles (bad)
        adds_duplicate = False
        for r in hero_roles:
            if role_counts.get(r, 0) >= 2:
                adds_duplicate = True
                break

        if fills_gap:
            return 0.8
        elif not adds_duplicate:
            return 0.6
        else:
            return 0.3

    def score_hero(
        self,
        hero_id: int,
        hero_name: str,
        hero_roles: list[str],
        enemy_ids: list[int],
        ally_ids: list[int],
        team_roles: list[str],
        meta_data: dict[int, dict],
        counter_data: dict[tuple[int, int], float],
        synergy_data: dict[tuple[int, int], float],
        hero_vector: list[float] | None,
        ally_vectors: list[list[float]],
        enemy_vectors: list[list[float]],
        player_stats: dict[int, dict],
        needed_role: str | list[str] | None = None,
    ) -> HeroScore:
        """Compute final score for a single candidate hero."""
        result = HeroScore(hero_id=hero_id, hero_name=hero_name)

        result.meta_score = self.compute_meta_score(hero_id, meta_data)
        result.counter_score = self.compute_counter_score(hero_id, enemy_ids, counter_data)
        result.synergy_score = self.compute_synergy_score(hero_id, ally_ids, synergy_data)
        result.embedding_score = self.compute_embedding_score(hero_vector, ally_vectors, enemy_vectors)
        result.player_score = self.compute_player_score(hero_id, player_stats)
        result.role_balance_score = self.compute_role_balance_score(hero_roles, team_roles, needed_role)

        w = self.weights
        result.total_score = (
            w.meta * result.meta_score
            + w.counter * result.counter_score
            + w.synergy * result.synergy_score
            + w.embedding * result.embedding_score
            + w.player * result.player_score
            + w.role_balance * result.role_balance_score
        )

        return result
