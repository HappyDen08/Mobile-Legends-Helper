"""
Rule-Based Explanation Generator.

Generates human-readable reasons for hero recommendations WITHOUT using AI models.
Uses template patterns driven by scoring data.
"""

from app.services.analytics.scoring import HeroScore


def generate_explanation(
    score: HeroScore,
    hero_roles: list[str],
    enemy_names: list[str],
    ally_names: list[str],
    meta_tier: str | None,
    counter_details: list[tuple[str, float]],
    synergy_details: list[tuple[str, float]],
    player_matches: int,
    player_winrate: float,
    win_probability: float | None = None,
) -> list[str]:
    """
    Generate a list of human-readable explanation strings.

    Each reason is a short sentence explaining one factor.
    """
    reasons = []

    # Meta reasons
    if meta_tier:
        if meta_tier in ("S+", "S"):
            reasons.append(f"Top tournament pick (Tier {meta_tier})")
        elif meta_tier == "A":
            reasons.append(f"Solid meta choice (Tier {meta_tier})")

    if score.meta_score > 0.7:
        reasons.append("Picked or banned in most recent tournament games")

    # Matchups and pairings behind the counter and synergy scores, as
    # (hero name, win-rate shift in points) with the shift's sign.
    for known, good, bad in (
        (counter_details, "Wins more against", "Warning: loses more against"),
        (synergy_details, "Wins more with", "Warning: wins less with"),
    ):
        for text, shifts in ((good, [k for k in known if k[1] > 0]), (bad, [k for k in known if k[1] < 0])):
            if shifts:
                named = sorted(shifts, key=lambda k: -abs(k[1]))
                reasons.append(f"{text} " + ", ".join(f"{name} ({points:+.1f}%)" for name, points in named))

    # Role balance reasons
    if score.role_balance_score > 0.7:
        role_str = "/".join(hero_roles) if hero_roles else "?"
        reasons.append(f"Fills the needed {role_str} role in your team composition")
    elif score.role_balance_score < 0.4:
        reasons.append("Warning: role overlaps with existing teammates")

    # Player preference reasons
    if player_matches > 50 and player_winrate > 55:
        reasons.append(f"You perform well on this hero ({player_winrate:.1f}% WR over {player_matches} matches)")
    elif player_matches > 100:
        reasons.append(f"One of your most experienced heroes ({player_matches} matches)")
    elif player_matches == 0:
        reasons.append("You haven't played this hero yet — consider practicing first")

    # Monte Carlo simulation result
    if win_probability is not None:
        pct = int(win_probability * 100)
        if pct > 55:
            reasons.append(f"Draft simulation: {pct}% estimated win rate")
        elif pct < 45:
            reasons.append(f"Draft simulation: only {pct}% win rate — risky pick")

    # Fallback if no strong reasons
    if not reasons:
        reasons.append("Balanced pick for the current draft situation")

    return reasons


def format_recommendation(
    rank: int,
    hero_name: str,
    total_score: float,
    reasons: list[str],
    win_probability: float | None = None,
) -> str:
    """Format a single hero recommendation as a human-readable text block."""
    lines = [f"#{rank} {hero_name} (score: {total_score:.2f})"]

    if win_probability is not None:
        lines[0] += f" | Win prob: {int(win_probability * 100)}%"

    for reason in reasons:
        prefix = "+" if not reason.startswith("Warning") else "!"
        lines.append(f"  {prefix} {reason}")

    return "\n".join(lines)
