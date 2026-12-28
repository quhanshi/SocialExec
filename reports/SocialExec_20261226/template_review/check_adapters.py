"""Offline interface probes with synthetic observations. No model, engine, or network."""
from types import SimpleNamespace as State

from socialrsi.adapters.benchmarks.avalon.adapter import AvalonBenchmarkAdapter
from socialrsi.adapters.benchmarks.craft.adapter import CraftAdapter
from socialrsi.adapters.benchmarks.ct.adapter import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.enact.adapter import EnactToMAdapter
from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter
from socialrsi.adapters.benchmarks.rhs.adapter import RepeatedHideSeekAdapter
from socialrsi.experiments.socialexec_loop import prompt
from socialrsi.workspace.initial import InitialWorkspace, starter


def examples():
    yield (RepeatedHideSeekAdapter(), "seeker", {"opponent_next_action": 1},
           State(history=[]), State(history=[dict(round=1, opp_choice=1)]), None)
    yield (ColoredTrailsAdapter(), "P0", {"next_response_type": "accept"},
           State(public_history=[]),
           State(public_history=[dict(player="P1", outcome="accept", offer_for_actor=None)]),
           State(name="propose"))
    play = dict(player="P1", turn=2, action_type="PLAY", move=dict(action_type="PLAY", card_index=1))
    hint = dict(giver="P0", turn=1, targeted_indices=[1])
    yield (HanabiAdapter(), "P0", dict(partner_next_action_type="PLAY", responded_to_hint=True),
           State(public_log=[]), State(public_log=[play], hint_events=[hint]), None)
    yield (CraftAdapter(), "D1", {"builder_next_action": "clarify"},
           State(turn_records=[]), State(turn_records=[dict(action="clarify", ok=True)]), None)
    yield (EnactToMAdapter(), "a", {"message_received": True},
           State(evaluated_seat_id="a", messages_received_by_seat={"a": []}, done=True),
           State(evaluated_seat_id="a", messages_received_by_seat={"a": ["ok"]}, done=False), None)


def inspect_interface(cls):
    methods = ("seat_view", "legal_actions_spec", "parse_action", "shell_projection",
               "workspace_moves", "feedback_cursor", "h_prediction_schema", "extract_observable_feedback")
    missing = [key for key in methods if not hasattr(cls, key)]
    try:
        InitialWorkspace.build(cls.name, starter())
        accepted = True
    except ValueError as exc:
        if str(exc) != "Unsupported initial workspace task":
            raise
        accepted = False
    print(cls.name, "initial:", accepted, "loop schema:", cls.name in prompt.STATE, "absent:", missing)


def main():
    count = 0
    for adapter, seat, prediction, empty, revealed, own in examples():
        inspect_interface(type(adapter))
        assert set(prediction) <= set(adapter.h_prediction_schema()["predicted_fields"])
        for state, invalid, status in ((empty, False, "unobservable"), (revealed, False, "observed"),
                                       (revealed, True, "invalidated_condition")):
            pending = dict(feedback_cursor=adapter.feedback_cursor(empty), predicted_fields=prediction,
                           condition_invalidated_at_commit=invalid)
            result = adapter.extract_observable_feedback(state, seat, pending, own)
            assert result["status"] == status
            if status == "observed":
                assert result["matched"] is True and result["observed"] is not None
            else:
                assert result["observed"] is None and result["match_score"] is None
            count += 1
    inspect_interface(AvalonBenchmarkAdapter)
    print("Feedback checks passed:", count)


if __name__ == "__main__":
    main()
