# Reusable calculations. Extend this with the game's visible signals.
def ranked(options, value):
    """Return (score, option) pairs, highest first, preserving order on ties."""
    return sorted(((value(o), o) for o in options), key=lambda pair: -pair[0])
