"""Bind an optional finite-outcome comparison to the existing Episode interface."""
from copy import deepcopy
from math import fsum, isfinite
if __package__:
    from ..full.episode import Episode as BaseEpisode
else:
    from episode import Episode as BaseEpisode


def distribution(labels, weight):
    """Do not invent a prior when any weight is unknown or all are zero."""
    if not labels or len(set(labels)) != len(labels):
        raise ValueError("need distinct finite outcome labels")
    weights = {}
    for label in labels:
        w = weight(label)
        if w is not None and (type(w) not in (int, float) or not isfinite(w) or w < 0):
            raise ValueError("bad outcome weight")
        weights[label] = w
    if None in weights.values() or not any(weights.values()):
        return None
    scale = max(weights.values())
    scaled = {label: w / scale for label, w in weights.items()}
    total = fsum(scaled.values())
    return {label: v / total for label, v in scaled.items()}


def ranked(rows, field):
    """Stable order. Equal scores have the same rank. Unknown is never a zero."""
    values = [r["values"].get(field) for r in rows]
    if any(v is not None and (type(v) not in (int, float) or not isfinite(v)) for v in values):
        raise ValueError("bad candidate value")
    scores = sorted({v for v in values if v is not None}, reverse=True)
    ranks = {v: i + 1 for i, v in enumerate(scores)}
    return [dict(row, rank=ranks.get(v)) for row, v in zip(rows, values, strict=True)]


def bind(program, question):
    """Turn one finite comparison into a V2-compatible class. Other fields are untouched."""
    field, labels = question.field, tuple(question.labels)
    if not field or not labels or len(set(labels)) != len(labels):
        raise ValueError("a categorical question with distinct labels is required")

    class Bound(program):
        def predict(self, c, name, given):
            direct = super().predict(c, name, given)
            if name != field or direct is not None:
                return direct
            return distribution(labels, lambda label: deepcopy(self).weight(
                deepcopy(c), deepcopy(given), deepcopy(label)))

        def suggest(self, c, rows):
            return super().suggest(c, ranked(rows, field))

    return Bound


class Episode(BaseEpisode):
    """Keep the existing host's approval, feedback, replay and plan lifetime."""
    def __init__(self, initial, questions, *, rank_by, **options):
        questions = tuple(questions)
        self.primary = next((q for q in questions if q.field == rank_by), None)
        if self.primary is None:
            raise ValueError("unknown ranking field")
        super().__init__(initial, questions, **options)

    def test_version(self, name, cls):
        super().test_version(name, bind(cls, self.primary))

    def preview(self, request, actions=None, *, direct=False):
        report = super().preview(request, actions, direct=direct)
        report["rows"] = ranked(report["rows"], self.primary.field)
        return report
