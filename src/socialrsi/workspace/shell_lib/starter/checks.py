# Write synthetic, deterministic checks of the strategy and signals.
import signals
import strategy

assert signals.ranked([1, 2], float)[0][1] == 2
