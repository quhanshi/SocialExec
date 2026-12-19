"""Apply a caller-defined score to native actions under explicit assumptions."""


def evaluate(actions, scenarios, score):
    """Return (action, {scenario_label: score}) rows in input order.

    Pass a mapping of labels to hypotheses. score(action, hypothesis) should
    be pure. No inferred likelihoods, automatic aggregation or tie-breaking.
    """
    return [(action, {label: score(action, hypothesis) for label, hypothesis in scenarios.items()})
            for action in actions]


def regret(rows):
    """Return each action's largest gap to a scenario winner. Higher score is better."""
    rows = list(rows)
    if not rows:
        return []
    labels = rows[0][1].keys()
    if not labels or any(scores.keys() != labels for _, scores in rows):
        raise ValueError("Every action needs scores for the same nonempty scenarios")
    best = {k: max(scores[k] for _, scores in rows) for k in labels}
    return [(action, max(best[k] - scores[k] for k in labels)) for action, scores in rows]
