"""Pure functions shared by the guest and unit tests. Never load model-written files here."""
from fractions import Fraction
from math import comb


def support(wins, losses):
    """Marginal likelihood for p uniform on [.5,1], divided by that for p=.5.

    For integer counts, integrate the binomial likelihood via a binomial tail.
    Use exact fractions so rounding cannot break a tie. Counts cover disagreements only.
    """
    if any(type(n) is not int or n < 0 for n in (wins, losses)):
        raise ValueError("Expected nonnegative integer counts")
    total = wins + losses
    numerator = sum(comb(total + 1, k) for k in range(wins + 1))
    return Fraction(numerator, (total + 1) * comb(total, wins))


def resolve(previous, stats, step, winner):
    """Settle a recorded disagreement once, when its public outcome becomes available."""
    if (previous["step"] + 1 != step or set(previous["votes"]) != set(stats)
            or type(winner) is not int or winner not in (0, 1)):
        raise ValueError("Missing, stale or misaligned feedback")
    for name, prefers in previous["votes"].items():
        if prefers:
            stats[name][int(winner == previous["base"])] += 1


def recommend(stats, votes, use_history):
    """Fixed majority or a historical mixture with an equal-size reserve for the original."""
    if not stats or set(stats) != set(votes) or not all(type(v) is bool for v in votes.values()):
        raise ValueError("Expected one boolean vote per forecaster")
    weights = {k:support(*v) for k,v in stats.items()}
    active = sum(weights[k] for k,v in votes.items() if v)
    total = len(stats) + sum(weights.values())
    switch = 2*active > total if use_history else 2*sum(votes.values()) > len(votes)
    return switch, round(float(active / total), 5)
