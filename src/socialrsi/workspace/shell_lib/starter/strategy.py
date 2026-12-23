# Specialize the decision rule, keeping its interface.
import signals


def advise(c, moves, memory):
    """Return a native move dict and a small dict of evidence for the decision maker."""
    raise NotImplementedError("Supply a strategy for this game")
