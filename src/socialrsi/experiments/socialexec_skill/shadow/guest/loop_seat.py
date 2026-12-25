"""Authorization lives in the private workspace, alongside the version slots and watcher."""
from history_seat import Seat as HistorySeat
from parent_seat import digest
from phase import REQUIRE_SHADOW


class Seat(HistorySeat):
    def validate(self, reply):
        edit = reply.get("edit") if type(reply) is dict else None
        # The checked protocol interprets install+code as a non-committing test.
        if REQUIRE_SHADOW and edit == "install" and "code" not in reply:
            raise ValueError("New drafts must first use edit=shadow with current ticket. "
                             "Later use edit=promote for the tracked draft.")
        if edit != "promote":
            return super().validate(reply)
        if set(reply) - {"edit", "move", "auto", "note", "accept_warning"}:
            raise ValueError("promote uses the exact shadow_rule. Send no code or ticket.")
        if not self.shadow or not self.observed:
            raise ValueError("promote needs a tracked draft and at least one settled observation")

        # Bind to the observed source before re-testing. No old ticket, external score
        # threshold or fresh code can authorize a different draft. Only commit rotates slots.
        candidate, count = self.shadow, len(self.observed)
        pending_draft = self.draft
        try:
            checked = super().validate({"edit": "test", "code": candidate})["tested"]
            if not checked.get("ticket") or checked["source_sha256"] != digest(candidate):
                raise ValueError("fresh test of tracked rule failed. Keep, drop or test another draft.")
            if checked["status"] == "warning" and reply.get("accept_warning") is not True:
                raise ValueError("tracked rule warning: confirm with accept_warning=true or keep")
            result = super().validate(dict(reply, edit="install", tested=checked["ticket"]))
        except Exception:
            # A failed automatic recheck must not consume the model's pending decision.
            self.draft = pending_draft
            raise
        if not result["changed"] or result["version"] != digest(candidate):
            raise RuntimeError("wrong draft activated")
        return dict(result, edit="promote", observed_count=count, activation_report=checked)
