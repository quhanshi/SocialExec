"""Copy just the useful slots into the private program. A blank means unknown.

Implementations receive visible data only. Additional helpers or a completely
different estimator are allowed. No slot decides which action is executed.
"""


class Rules:
    def edits(self, event, order):
        """One event -> ordered (start, delete_count, new_local_ids) edits.
        Return [] when it is known to leave the list unchanged, None when unclear.
        """
        pass

    def matches(self, obj, action):
        """One visible object and one action -> True, False or None."""
        pass

    def group_key(self, before, action):
        """One pre-action view and optional action -> group key or None."""
        pass

    def value(self, before, action, outcome):
        """One action under ONE possible outcome -> utility or None."""
        pass

    def propose(self, view, space, limit):
        """Optional bounded native candidates when the menu is not enumerable."""
        pass
