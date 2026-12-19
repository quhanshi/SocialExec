"""Current visible state. Repeated imports in a turn see the same public delta."""
from . import context as c

moves = c["moves"]
new_moves = moves[c["new_from"]:]
