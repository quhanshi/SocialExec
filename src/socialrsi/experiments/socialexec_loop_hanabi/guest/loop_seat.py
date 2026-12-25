"""Hanabi specialization. Delegation, dual slots, old-policy tracking and counters come from V1."""
from parent_seat import Seat as Parent, digest
from loop_events import using_forecasts
from public_play import PublicPlay


class Seat(Parent):
    def __init__(self, game, direct=False):
        if game != "hanabi":
            raise ValueError("Hanabi guest only")
        super().__init__(game, direct)
        self.response = PublicPlay()
        self.warned_slot = None
        self.accept_loss = False

    def begin(self, obs):
        if self.pending or self.watch.pending:
            raise ValueError("prior turn incomplete")
        self.warned_slot = None
        with using_forecasts(self.response.prepare(obs["state"])):
            return super().begin(obs)

    def validate(self, reply):
        if not isinstance(reply, dict):
            raise ValueError("expected an object")
        data = reply.copy()
        acknowledge = data.pop("accept_loss", False)
        if type(acknowledge) is not bool:
            raise ValueError("accept_loss must be boolean")
        self.accept_loss = acknowledge
        try:
            return super().validate(data)
        finally:
            self.accept_loss = False

    def commit(self, move, auto, edit, new, a, p, note):
        # Check *before* the inherited commit can rotate slots, clear counters or advance the turn.
        x, active, old, current, previous, reasons = self.pending
        chosen = a["move"] if move == "run" else move
        slot = chosen.get("card_index") if chosen["action_type"] == "PLAY" else None
        impossible = slot is not None and slot in x["stats"]["impossible"]
        if impossible and not self.direct:
            if not reasons:
                reasons = ["no_playable_copy"]
                self.pending = (x, active, old, current, previous, reasons)
                self.warned_slot = slot
                return dict(request=True,turn=self.turn,reasons=reasons,active=current,previous=previous,
                            version=digest(active),backup=digest(old),base=x["base"],hint=x["hint"],
                            stats=x["stats"],audit=self.watch.receipt(),note=self.note)
            if not (move != "run" and self.accept_loss and self.warned_slot == slot):
                self.warned_slot = slot
                raise ValueError(f"Slot {slot} cannot play. Reselect. Only intentional life loss: manual PLAY + accept_loss true.")
        elif self.accept_loss:
            raise ValueError("accept_loss is only for the same previously warned PLAY")
        row = super().commit(move,auto,edit,new,a,p,note)
        row["decision"] = dict(warned=self.warned_slot, accepted_loss=self.accept_loss,
                               play_chance=x["stats"]["play_chance"][slot] if slot is not None else None,
                               conditional_p=self.response.commit(chosen))
        return row

    def settle(self, feedback):
        row = super().settle(feedback)
        row["response_context"] = self.response.observe(row["y"])
        return row
