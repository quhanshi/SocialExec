"""Per-game workspace. Only settled snapshots enter replay. Only a final decision acts."""
from checked_seat import Seat as CheckedSeat
from parent_seat import clone, digest, run
from policy_replay import compare, receipt, replay


class Seat(CheckedSeat):
    def __init__(self, game, direct=False):
        super().__init__(game, direct)
        self.frames = []
        self.forward = []
        self.committed = None
        self.shadow = None
        self.observed = []

    def begin(self, obs):
        result = super().begin(obs)
        if result["request"] and self.forward:
            result["followup"] = receipt(self.forward)
        if result["request"] and self.shadow:
            result["shadow"] = receipt(self.observed)
        return result

    def preview(self, reply):
        result = super().preview(reply)
        if self.draft is not None:
            _, active, *_ = self.pending
            # A ticket already binds code, versions, serial and turn. The settled prefix is
            # immutable throughout this review. A poor historical result never vetoes a ticket.
            result["replay"] = replay(self.frames, active, self.draft[1], run)
        return result

    def validate(self, reply):
        edit = reply.get("edit") if type(reply) is dict else None
        if edit not in ("shadow", "drop"):
            return super().validate(reply)
        extra = set(reply) - {"edit", "move", "auto", "note"}
        if edit == "shadow":
            if (not self.draft or reply.get("tested") != self.draft[0]
                    or extra - {"tested", "accept_warning"}):
                raise ValueError("shadow requires the latest ticket this turn and no code")
            _, candidate, status = self.draft
            if type(reply.get("accept_warning", False)) is not bool or (
                    status == "warning" and not reply.get("accept_warning")):
                raise ValueError("inspect warning or explicitly set accept_warning=true")
            if candidate == self.pending[1] or candidate == self.shadow:
                raise ValueError("already active or tracking this draft")
        elif not self.shadow or extra:
            raise ValueError("drop requires a tracked draft and a normal final decision")
        else:
            candidate = None
        # Validation still uses the actual active program. Roll back a rejected final decision.
        prior = self.shadow, self.observed
        self.shadow, self.observed = candidate, []
        try:
            out = super().validate({k:v for k,v in reply.items() if k not in extra | {"edit"}})
        except Exception:
            self.shadow, self.observed = prior
            raise
        return dict(out, edit=edit)

    def commit(self, move, auto, edit, new, a, p, note):
        x = self.pending[0]
        result = super().commit(move, auto, edit, new, a, p, note)
        if result["changed"]:
            self.forward.clear()
            self.shadow, self.observed = None, []
        # Observation only. Never feed a draft to the mover, previous slot or handoff watcher.
        probe = run(x, self.shadow)
        if probe is not None:
            result["shadow_prediction"] = dict(version=digest(self.shadow), output=probe)
        # Freeze both outputs before seeing the event, even if the final action was manual.
        self.committed = clone([x, result["move"], p, a, probe])
        return result

    def settle(self, feedback):
        settled = super().settle(feedback)
        x, actual, old, new, probe = self.committed
        self.committed = None
        self.frames.append((x, actual, settled["y"]))
        if old is not None:
            self.forward.append(compare(x, actual, settled["y"], old, new))
            settled = dict(settled, followup=receipt(self.forward))
        if probe is not None:
            self.observed.append(compare(x, actual, settled["y"], new, probe))
            settled = dict(settled, shadow=receipt(self.observed))
        return settled
