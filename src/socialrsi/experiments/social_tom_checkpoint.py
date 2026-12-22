"""Resume a stopped paid episode at the last complete evaluated-seat decision.

The native engine is always new. Only prior actions and the evaluated seat's
private state survive. The model and the guest are never called during replay.
"""
from __future__ import annotations

from base64 import b64decode, b64encode
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time

from socialrsi.agents.social_tom import SocialExecWorkspaceAgent, TextBaseAgent
from socialrsi.core.models import Action
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.billing import BudgetStop, budget_cause
from socialrsi.runtime.storage import CheckpointWriteError, read_jsonl, save_snapshot
from socialrsi.workspace.paths import check_files
from socialrsi.workspace.shell_backend import ShellFiles

VERSION = "complete_decision_v1"


def _digest(obj):
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _encode(data):
    return b64encode(data).decode("ascii")


def _private_state(agent):
    """Capture references before an incomplete decision can change the agent.

    ShellWorkspace publishes a new file map on success. No file bytes are copied
    on the normal path. The trial archive, command log and seat steps are rebuilt.
    """
    state = {"forecast": agent.forecast.saved if agent.forecast else ""}
    if isinstance(agent, SocialExecWorkspaceAgent):
        state.update(files=agent.workspace.files, runs=list(agent.workspace._runs),
                     automatic=agent._consecutive_automatic, policy=agent._policy_source,
                     cursor=agent._move_cursor)
    return state


def _pack(state):
    result = dict(state)
    if "files" in state:
        files = state["files"]
        result.update(files={p: _encode(v) for p, v in files.items()},
                      directories=sorted(files.directories), executables=sorted(files.executables),
                      policy=_encode(state["policy"]) if state["policy"] is not None else None)
    return result


def _restore_private(agent, state):
    if agent.forecast:
        agent.forecast.saved = state["forecast"]
    if isinstance(agent, SocialExecWorkspaceAgent):
        files = ShellFiles({p: b64decode(v, validate=True) for p, v in state["files"].items()})
        check_files(files, max_files=480, max_bytes=12 * 1024 * 1024)
        files.directories.update(state["directories"])
        files.executables.update(state["executables"])
        agent.workspace.files = files
        agent.workspace._runs.extend(state["runs"])
        agent._consecutive_automatic = state["automatic"]
        policy = state["policy"]
        agent._policy_source = b64decode(policy, validate=True) if policy is not None else None
        agent._move_cursor = state["cursor"]


def _advance_to_seat(adapter, state, seat):
    if not adapter.is_terminal(state) and adapter.current_actor(state) != seat:
        adapter.advance_non_evaluated(state, None)
    if adapter.is_terminal(state) or adapter.current_actor(state) != seat:
        raise ValueError("Stopped episode no longer reaches the expected seat")


class EpisodeCheckpoint:
    """Local to one frozen run, game and seat. Completed rows take precedence."""

    @classmethod
    def for_live(cls, run_dir, episode, agent, partner):
        if (run_dir is None or episode.benchmark not in ("rhs", "ct", "hanabi") or partner is not None
                or type(agent) not in (TextBaseAgent, SocialExecWorkspaceAgent)):
            return None
        return cls(run_dir, episode)

    def __init__(self, run_dir, episode):
        self.manifest = Path(run_dir) / "frozen_manifest.json"
        self.path = self.manifest.parent / "checkpoints" / (_digest(episode.record_key) + ".json")
        self.key = episode.record_key
        self.seat = episode.evaluated_seat
        self.actions = []
        self.prefix_seconds = 0.0
        self.restored = {}

    def _identity(self):
        return [VERSION, self.key, self.seat, hashlib.sha256(self.manifest.read_bytes()).hexdigest()]

    def _verify_requests(self, data):
        """Only restore work accounted for by this run, including multi-stop resumes."""
        fields = ("input_tokens", "output_tokens", "reasoning_tokens")
        expected = []
        origins = {}
        for idx, turn in enumerate(data["turns"], 1):
            origin = turn.get("request_attempt_id")
            if not origin or len(turn["call_records"]) != turn["budget"]["model_calls"]:
                raise ValueError("Missing decision provenance in stopped episode")
            origins[idx] = origin
            for call in turn["call_records"]:
                expected.append((origin, turn["turn_idx"], turn["round_no"],
                                 *(call.get(k) or 0 for k in fields)))
        actual = []
        for row in read_jsonl(self.manifest.parent / "requests.jsonl"):
            if row["record_key"] != self.key or not row.get("ok"):
                continue
            turn = row.get("turn_idx")
            if turn in origins and row["attempt_id"] == origins[turn]:
                actual.append((row["attempt_id"], turn, row["round_no"],
                               *(row["usage"].get(k) or 0 for k in fields)))
        if not expected or actual != expected:
            raise ValueError("Stopped decisions do not match this run's paid request journal")

    @contextmanager
    def boundary(self, agent, state, turns, started):
        """Save only on controlled budget interruption. No per-turn disk writes."""
        before = _private_state(agent)
        # CT also counts rejected proposals before a successful format repair.
        # An action replay alone cannot reproduce that parser-side counter.
        if hasattr(state, "invalid_proposal_attempts"):
            before["invalid_proposal_attempts"] = state.invalid_proposal_attempts
        elapsed = self.prefix_seconds + time.monotonic() - started
        scope = ACTIVE_REQUEST.get()
        try:
            yield
            if scope and scope.blocked_reason:
                raise BudgetStop(scope.blocked_reason)
        except Exception as exc:
            if turns and (budget_cause(exc) or (scope and scope.blocked_reason)):
                data = dict(identity=self._identity(), events_hash=_digest(state.events),
                            actions=self.actions, turns=turns, private=_pack(before),
                            prefix_seconds=elapsed, attempt_id=scope.attempt_id if scope else None)
                try:
                    save_snapshot(self.path, {"data": data, "digest": _digest(data)})
                except (OSError, TypeError, ValueError) as error:
                    raise CheckpointWriteError(
                        f"Failed to save {len(turns)} completed decisions. Resuming can repeat paid work."
                    ) from error
            raise

    def restore(self, adapter, state, agent):
        if not self.path.is_file():
            return []
        payload = json.loads(self.path.read_bytes())
        data = payload["data"]
        if _digest(data) != payload["digest"] or data["identity"] != self._identity():
            raise ValueError("Stopped episode or its frozen manifest changed")
        self._verify_requests(data)
        turns = data["turns"]
        for idx, (turn, action) in enumerate(zip(turns, data["actions"], strict=True), 1):
            _advance_to_seat(adapter, state, self.seat)
            view = adapter.seat_view(state, self.seat)
            if (turn["turn_idx"] != idx or action["seat"] != self.seat or turn["seat_name"] != self.seat
                    or turn["round_no"] != view.round_no or turn["visible_evidence_summary"]
                    != json.dumps(view.extra_visible, ensure_ascii=False)[:600]):
                raise ValueError("Seat observation diverged during decision replay")
            # Rebuild R15's shared observation history before executing this turn's action.
            if getattr(agent, "seat_history", None) is not None:
                projection = adapter.shell_projection(state, self.seat, idx)
                agent.seat_history.observe({**projection, "public_moves": adapter.workspace_moves(state, self.seat)})
            if isinstance(agent, SocialExecWorkspaceAgent):
                agent._step = idx
                proj = adapter.shell_projection(state, self.seat, idx)
                if agent.with_trials:
                    proj["public_moves"] = adapter.workspace_moves(state, self.seat)
                agent.workspace.begin_turn(**proj)
                agent.workspace.audit.extend(turn["audit"]["bash_audit"])
            adapter.execute_action(state, Action(**action))
        _advance_to_seat(adapter, state, self.seat)
        if not turns or _digest(state.events) != data["events_hash"]:
            raise ValueError("Native events diverged during decision replay")
        _restore_private(agent, data["private"])
        if hasattr(state, "invalid_proposal_attempts"):
            state.invalid_proposal_attempts = data["private"]["invalid_proposal_attempts"]
        self.actions = data["actions"]
        self.prefix_seconds = data["prefix_seconds"]
        self.restored = {"resumed_decisions": len(turns), "checkpoint_attempt_id": data["attempt_id"]}
        for field in ("model_calls", "input_tokens", "output_tokens", "reasoning_tokens", "tool_calls"):
            self.restored["resumed_" + field] = sum(int(t["budget"].get(field) or 0) for t in turns)
        return turns

    def commit(self, action):
        self.actions.append(asdict(action))

