"""
Monte Carlo Draft Simulation.

For each top candidate hero, simulate N random draft completions:
1. Add candidate to ally team
2. Randomly fill remaining slots (both teams) from hero pool
3. Evaluate each completed draft using a fast team strength estimator
4. Estimate win probability = wins / simulations

This gives a more robust assessment than static scoring alone.
"""

import random
from dataclasses import dataclass

import numpy as np


@dataclass
class SimulationResult:
    hero_id: int
    hero_name: str
    win_probability: float
    simulations: int
    avg_team_strength: float


def estimate_team_strength(
    team_ids: list[int],
    meta_data: dict[int, dict],
    counter_data: dict[tuple[int, int], float],
    synergy_data: dict[tuple[int, int], float],
) -> float:
    """
    Fast team strength estimator.
    Combines meta scores + internal synergy - enemy counters.
    Returns a value roughly in [0, 1].
    """
    # Meta component: average meta score of team
    meta_scores = [meta_data.get(h, {}).get("meta_score", 0.3) for h in team_ids]
    meta_avg = np.mean(meta_scores) if meta_scores else 0.3

    # Synergy component: average pairwise synergy within team
    syn_scores = []
    for i in range(len(team_ids)):
        for j in range(i + 1, len(team_ids)):
            key1 = (team_ids[i], team_ids[j])
            key2 = (team_ids[j], team_ids[i])
            s = synergy_data.get(key1) or synergy_data.get(key2)
            if s is not None:
                syn_scores.append(s / 10.0)
    syn_avg = np.mean(syn_scores) if syn_scores else 0.5

    return float(0.6 * meta_avg + 0.4 * syn_avg)


def simulate_drafts(
    candidate_hero_id: int,
    candidate_hero_name: str,
    current_allies: list[int],
    current_enemies: list[int],
    all_hero_ids: list[int],
    meta_data: dict[int, dict],
    counter_data: dict[tuple[int, int], float],
    synergy_data: dict[tuple[int, int], float],
    banned_ids: list[int] | None = None,
    n_simulations: int = 500,
    team_size: int = 5,
) -> SimulationResult:
    """
    Simulate random draft completions with the candidate hero.

    Process:
    1. Place candidate in ally team
    2. For each simulation:
       a. Randomly fill remaining ally/enemy slots from available pool
       b. Compute team strength for both teams
       c. Winner = team with higher strength (with noise)
    3. Return win probability
    """
    banned = set(banned_ids or [])
    taken = set(current_allies + current_enemies + [candidate_hero_id])
    all_banned_or_taken = banned | taken

    available_pool = [h for h in all_hero_ids if h not in all_banned_or_taken]

    ally_team_base = current_allies + [candidate_hero_id]
    ally_slots_needed = max(0, team_size - len(ally_team_base))
    enemy_slots_needed = max(0, team_size - len(current_enemies))
    total_needed = ally_slots_needed + enemy_slots_needed

    if total_needed == 0 or len(available_pool) < total_needed:
        # Not enough heroes to simulate
        return SimulationResult(
            hero_id=candidate_hero_id,
            hero_name=candidate_hero_name,
            win_probability=0.5,
            simulations=0,
            avg_team_strength=0.5,
        )

    wins = 0
    total_strength = 0.0

    for _ in range(n_simulations):
        # Random sample for remaining slots
        sampled = random.sample(available_pool, total_needed)
        ally_fill = sampled[:ally_slots_needed]
        enemy_fill = sampled[ally_slots_needed:]

        full_ally = ally_team_base + ally_fill
        full_enemy = current_enemies + enemy_fill

        ally_strength = estimate_team_strength(full_ally, meta_data, counter_data, synergy_data)
        enemy_strength = estimate_team_strength(full_enemy, meta_data, counter_data, synergy_data)

        # Add counter bonus: how well allies counter enemies
        counter_bonus = 0.0
        for a in full_ally:
            for e in full_enemy:
                eff = counter_data.get((a, e), 5.0)
                counter_bonus += (eff - 5.0) / 50.0  # small per-pair contribution
        ally_strength += counter_bonus

        # Add noise for realism
        ally_strength += random.gauss(0, 0.05)
        enemy_strength += random.gauss(0, 0.05)

        total_strength += ally_strength

        if ally_strength > enemy_strength:
            wins += 1

    return SimulationResult(
        hero_id=candidate_hero_id,
        hero_name=candidate_hero_name,
        win_probability=round(wins / n_simulations, 4),
        simulations=n_simulations,
        avg_team_strength=round(total_strength / n_simulations, 4),
    )
