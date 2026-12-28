"""Optional comparison for a declared failure scenario. No environment access."""
from math import isfinite, isclose


def _number(v):
    if type(v) not in (float, int) or not isfinite(v):
        raise ValueError("Expected a finite number")
    return float(v)


def _value(case):
    p, success, failure = (case[k] for k in ("p", "success_net", "failure_net"))
    if p is None:
        return None
    p = _number(p)
    if not 0 <= p <= 1:
        raise ValueError("Invalid event probability")
    if (success is None and p > 0) or (failure is None and p < 1):
        return None
    if p == 1:
        return _number(success)
    if p == 0:
        return _number(failure)
    return _number(p*_number(success) + (1-p)*_number(failure))


def compare(reference, alternative):
    """Check strict improvement and vary only the alternative's event probability.

    The caller supplies both conditional net returns, counting each cost once.
    A certain payoff can omit the inapplicable branch. Unknowns never cause a veto.
    """
    baseline, candidate = _value(reference), _value(alternative)
    if baseline is None or candidate is None:
        return None
    delta = _number(candidate-baseline)
    result = dict(reference_value=baseline, alternative_value=candidate, delta=delta,
                  improves=delta > 0 and not isclose(delta, 0., abs_tol=1e-8))
    gain, loss = alternative["success_net"], alternative["failure_net"]
    if gain is None or loss is None or gain == loss:
        result["condition"] = "value is fixed at the stated outcome"
    else:
        gain, loss = _number(gain), _number(loss)
        threshold = _number((baseline-loss)/(gain-loss))
        if 0 <= threshold <= 1:
            result.update(p_at_tie=threshold, improves_if_probability="above" if gain>loss else "below")
        else:
            result["condition"] = ("strictly better at every probability" if min(gain,loss)>baseline
                                   else "cannot match the reference for any probability")
    return result
