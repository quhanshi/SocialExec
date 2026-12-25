"""One Bash interface per episode/seat. No model or provider configuration."""
from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import re
from typing import Any

from . import unified
from .errors import SandboxInfrastructureError, WorkspaceValidationError
from .paths import check_files, digest, truncate_text
from .shell_backend import MAX_COMMAND_BYTES, ShellBackend, ShellExecResult, ShellFiles, guest_path

PROTOCOL = "socialexec_shell_v6"
MAX_CALLS = 8
GUEST = Path(__file__).with_name("shell_lib")
_COMMON = (
    "Offline Bash + Python in /work. Files in /work and /tmp persist for this seat and episode. Read-only inputs: task.md, "
    "transcript.txt, events.jsonl, context.json. Logs: _runs/history.txt, _runs/last.{sh,out,err}. "
)
BASH_TOOL = {
    "name": "bash",
    "description": (
        _COMMON + "python -c 'from w import messages,context; print(messages[-1:])' See lib/README.md."
    ),
    "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},
                     "required": ["command"], "additionalProperties": False},
}
PLAIN_BASH_TOOL = {**BASH_TOOL, "description": _COMMON + (
    """python -c 'import json; rows=list(map(json.loads,open("events.jsonl"))); print(rows[-1:])'"""
)}
COMPACT_BASH_TOOL = {**BASH_TOOL, "description": (
    "Optional offline Bash in /work. Files persist for this seat and episode. "
    "Python: from w import context as c. Print compact results (1600 chars)."
)}
GAME_BASH_TOOL = {**BASH_TOOL, "description": (
    "Optional offline Bash in /work. Files in /work and /tmp persist for this seat and game. "
    "Python: from w.game import c, moves, new_moves. Print compact results (1600 chars)."
)}
TRIAL_BASH_TOOL = {**COMPACT_BASH_TOOL, "description": (
    "Optional offline Bash in /work. Files persist for this seat and game. "
    "Python: from w.trials import c, moves, trials. Print compact results (1600 chars)."
)}
UNIFIED_BASH_TOOL = {**BASH_TOOL, "description": (
    "Private offline /work persists this game. Save auto.py to run before future turns. "
    "Rename to stop. First comment labels scripts. Print briefly."
)}


def _adjustable_bash_tool(compact):
    schema = UNIFIED_BASH_TOOL["input_schema"]
    normal = unified.COMPACT_PREVIEW if compact else unified.PREVIEW
    preview = {
        "type": "integer", "minimum": unified.MIN_PREVIEW_CHARS, "maximum": unified.MAX_PREVIEW_CHARS,
        "description": (f"Stdout/stderr preview for this call only. Usually {normal} chars. "
                        "Long output omits the middle. Filter first."),
    }
    return {**UNIFIED_BASH_TOOL, "input_schema": {
        **schema, "properties": {**schema["properties"], "preview_chars": preview},
    }}


EXECUTE_BASH_TOOL = {
    **GAME_BASH_TOOL,
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {"type": "string"},
            "submit": {"type": "boolean", "description": "True commits the sole JSON action on stdout. Use one call."},
        },
        "required": ["command"], "additionalProperties": False,
    },
}


def guest_files() -> dict[str, bytes]:
    """Only ship the public library, never project code, run logs or credentials."""
    files = {name: GUEST / name for name in (
        "w/__init__.py", "w/_evidence.py", "README.md", "guide.md", "examples/receipts.py", "examples/what_if.py",
    )}
    for name in ("components.py", "coverage.py"):
        files[f"w/{name}"] = GUEST.parent / name
    return {name: path.read_bytes().replace(b"\r\n", b"\n") for name, path in files.items()}


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def public_text(events):
    """Use the exact representation shown in the pilot prompt."""
    return "\n".join(
        f"{e['id']} {e['speaker']}  {e['text']}" if e["kind"] == "message"
        else f"{e['id']} {e['receipt']} {json.dumps(e['args'])}"
        for e in events
    )


def input_files(context, history, events, *, task="", parameters=None) -> dict[str, bytes]:
    """Serialize the output of shell_views, never a raw transcript."""
    if not isinstance(context, dict) or not {"seat", "round"} <= context.keys() or context.keys() - {
        "seat", "round", "people", "rooms", "objects", "containers",
        "goals", "calls_used", "max_native_calls",
    }:
        raise ValueError("Expected projected seat context")
    if any(not isinstance(m, dict) or set(m) != {"role", "content"} or m["role"] not in {"user", "assistant"}
           or not isinstance(m["content"], str) for m in history):
        raise ValueError("Expected visible text history")
    keys = {"message": {"id", "kind", "speaker", "text"},
            "action": {"id", "kind", "action", "args", "ok", "receipt"}}
    for i, event in enumerate(events, 1):
        if not isinstance(event, dict) or set(event) != keys.get(event.get("kind")) or event["id"] != i:
            raise ValueError("Expected projected visible events with consecutive IDs")
    if parameters:
        context = {**parameters, **context}
    return {"task.md": task.encode(), "transcript.txt": public_text(events).encode(),
            "context.json": _json(context), "history.json": _json(history),
            "events.jsonl": b"".join(_json(row) + b"\n" for row in events)}


class ShellWorkspace:
    """Keep bounded file snapshots. Only the Docker backend interprets commands."""

    def __init__(self, *, episode: str, seat: str, backend=None, max_calls: int = MAX_CALLS,
                 with_library: bool = True, game_mode: str | None = None, compact: bool = False,
                 with_trials: bool = False, unified_mode: bool = False,
                 show_feedback: bool = False, compact_receipts: bool = False,
                 compare_forecasts: bool = False, bind_rules: bool = False, parallel_rules: bool = False,
                 lean_rules: bool = False, reuse_first: bool = False, compare_actions: bool = False,
                 reply_stress: bool = False, ct_offers: bool = False, ct_reply_guide: bool = False,
                 ct_call_guide: bool = False, adjustable_preview: bool = False,
                 api_reference: str | None = None, reference_revision: int = 13):
        if not episode or not seat or max_calls < 1:
            raise ValueError("Provide episode, seat and positive per-turn call limit")
        self.episode, self.seat, self.max_calls = episode, seat, max_calls
        self.backend = ShellBackend() if backend is None else backend
        self.files = ShellFiles()
        self.initial_workspace_sha256 = None
        self._runs = deque(maxlen=3)
        self._previous = None
        self._hint = ""
        self._lib = guest_files() if with_library else {}
        self.tool = BASH_TOOL if with_library else PLAIN_BASH_TOOL
        self.unified_mode = unified_mode
        self.show_feedback = show_feedback
        self.compact_receipts = compact_receipts
        self.v2 = show_feedback or compact_receipts
        self.compare_forecasts = compare_forecasts
        self.bind_rules = bind_rules
        self.parallel_rules = parallel_rules
        self.lean_rules = lean_rules
        self.reuse_first = reuse_first
        self.compare_actions = compare_actions
        self.reply_stress = reply_stress
        self.ct_offers = ct_offers
        self.ct_reply_guide = ct_reply_guide
        self.ct_call_guide = ct_call_guide
        self.adjustable_preview = adjustable_preview
        self.api_reference = api_reference
        if reference_revision not in (13, 14, 15) or (reference_revision != 13 and api_reference is None):
            raise ValueError("Unknown or missing workspace reference")
        self.reference_revision = reference_revision
        if api_reference is not None:
            if not isinstance(api_reference, str) or not api_reference.strip():
                raise ValueError("Expected a nonempty API reference")
            if not (adjustable_preview and compare_actions):
                raise ValueError("The API reference requires action comparisons and adjustable previews")
        if adjustable_preview and not unified_mode:
            raise ValueError("Adjustable previews require the unified workspace")
        if ct_call_guide and not ct_reply_guide:
            raise ValueError("CT call diagnostics require CT reply guidance")
        if ct_reply_guide and not ct_offers:
            raise ValueError("CT response syntax requires CT offer evidence")
        if ct_offers and not reply_stress:
            raise ValueError("CT offer evidence requires the V4.5 comparison workspace")
        if reply_stress and not compare_actions:
            raise ValueError("Reply sensitivity needs the comparison workspace")
        if compare_actions and not reuse_first:
            raise ValueError("Action comparisons require the V4.4 workspace")
        if reuse_first and not lean_rules:
            raise ValueError("Reuse prompts require compact evidence")
        if lean_rules and not parallel_rules:
            raise ValueError("Compact rule evidence requires parallel rules")
        if parallel_rules and not bind_rules:
            raise ValueError("Parallel trials require named rules")
        if bind_rules and not compare_forecasts:
            raise ValueError("Named rules require forecast comparisons")
        self.review_due = False
        if compare_forecasts and not show_feedback:
            raise ValueError("Forecast comparisons require visible feedback")
        self.forecast_benchmark = None
        if self.v2 and not unified_mode:
            raise ValueError("Feedback and receipt controls require the unified workspace")
        if unified_mode:
            compact = with_trials = True
        self.compact = compact
        if compact:
            if not with_library or game_mode:
                raise ValueError("Compact prompts require the standard w library")
            self.tool = COMPACT_BASH_TOOL
        self.with_trials = with_trials
        if with_trials:
            if not compact:
                raise ValueError("Trial history requires the compact workspace")
            self._lib["w/trials.py"] = (GUEST / "w/trials.py").read_bytes().replace(b"\r\n", b"\n")
            self.tool = TRIAL_BASH_TOOL
            self._views: list[tuple[dict, int]] = []
            self._prior_moves = b"[]"
        if unified_mode:
            self.tool = _adjustable_bash_tool(compact_receipts) if adjustable_preview else UNIFIED_BASH_TOOL
            self._lib = {k: v for k, v in self._lib.items() if k.startswith("w/")}
            # Keep the old guest modules byte-identical behind one public interface.
            self._lib["w/_records.py"] = self._lib.pop("w/__init__.py")
            self._lib["w/_trials.py"] = self._lib.pop("w/trials.py")
            for name in ("w/pool.py", "w/decision.py"):
                self._lib[name] = (GUEST / name).read_bytes().replace(b"\r\n", b"\n")
            self._lib["w/__init__.py"] = (GUEST / "w/session.py").read_bytes().replace(b"\r\n", b"\n")
            self._lib["README.md"] = (GUEST / "session.md").read_bytes().replace(b"\r\n", b"\n")
            if self.bind_rules:
                self._lib["w/__init__.py"] += b"\n" + (GUEST / "w/rules.py").read_bytes().replace(b"\r\n", b"\n")
                self._lib["w/__main__.py"] = (GUEST / "w/__main__.py").read_bytes().replace(b"\r\n", b"\n")
                self._lib["README.md"] += (
                    b"\nSubmit Python on stdin to python -m w to save and run auto.py. "
                    b"import w and call w.test({'a': f, 'b': g}, use='a') once. "
                    b"Give 1-10 functions. Replacements are compared against the first test this turn. "
                    b"RHS functions take (my, opp) choice lists. Others take one view dict. "
                    b"Use only these inputs, return None if history is insufficient. "
                    b"Optional checks=[('a', args_tuple, expected)] tests your own examples. "
                    b"Fit uses up to 64 prior seat views. python -m w use NAME switches the primary "
                    b"via a versioned header. A fresh submission resets that override.\n")
                if parallel_rules:
                    prelude = (GUEST / "w/trial.py").read_bytes().replace(b"\r\n", b"\n")
                    self._lib["w/__main__.py"] = prelude + b"\n" + self._lib["w/__main__.py"]
                    self._lib["README.md"] += (
                        b"V4.2: Revisions to an active program run as trial.py. Only that script is saved. "
                        b"Both run before a decision while budget permits. Keep the code self-contained. "
                        b"Use python -m w promote alone to replace auto.py or rm trial.py to discard.\n")
                if lean_rules:
                    self._lib["w/__init__.py"] += b"\n" + (GUEST / "w/order.py").read_bytes().replace(b"\r\n", b"\n")
                    self._lib["README.md"] += (
                        b"V4.3: Equal predictions across all tested inputs share a line. "
                        b"Read _runs/rules.txt for this decision's comparison without rerunning scripts. "
                        b"Online scores are separate from retrospective fit.\n")
                if reuse_first:
                    self._lib["w/__init__.py"] += b"\n" + (GUEST / "w/reuse.py").read_bytes().replace(b"\r\n", b"\n")
                    self._lib["README.md"] += (
                        b"V4.4: w.n is c['round'], the current decision number. "
                        b"Use len(w.moves) for past moves. Only a sole rule can omit use. "
                        b"python -m w promote already reruns the trial.\n")
                if compare_actions:
                    self._lib["w/branches.py"] = (GUEST / "w/branches.py").read_bytes().replace(b"\r\n", b"\n")
                    self._lib["w/__init__.py"] += b"\nfrom .branches import branches\n__all__.append('branches')\n"
                    self._lib["w/__main__.py"] = (
                        b"import sys\nif sys.argv[1:] == ['compare']:\n"
                        b"    from .branches import install\n    install()\n" + self._lib["w/__main__.py"])
                    self._lib["README.md"] += (
                        b"V4.5: python -m w compare saves and runs compare.py. "
                        b"Call w.branches(actions, outcomes) once with 2-6 distinct native dicts. "
                        b"outcomes(action) returns {reply: (probability, own_value)}. "
                        b"Include one distribution per action, higher values better. "
                        b"Range includes zero probability stress cases. Only played actions get feedback. "
                        b"Past reply counts group public moves by type. Contexts may differ. "
                        b"An automatic run skips previously legal stale actions if at least two remain. "
                        b"Recompute from w.c on every run. Rename compare.py to stop.\n")
                    if reply_stress:
                        self._lib["README.md"] += (
                            b"Hanabi can show sensitivity to observed replies for the same action type. "
                            b"CT counts cover an ongoing negotiation only. Your assumptions remain unchanged.\n")
                    if ct_offers:
                        self._lib["w/__init__.py"] += b"\noffers = _log['ct_offers']['proposals']\n__all__.append('offers')\n"
                        self._lib["README.md"] += (
                            b"V4.6 CT: w.offers lists [your holding, net if accepted, chips changed, "
                            b"prior counters to this holding]. Distance from incoming or initial holdings. "
                            b"All proposal payoffs include elapsed fees. At the final step no reply is possible. "
                            b"Comparisons recompute terminal net scores without changing your probabilities.\n")
            elif self.v2:
                self._lib["w/__init__.py"] += b"\n" + (GUEST / "w/predict.py").read_bytes().replace(b"\r\n", b"\n")
                self._lib["README.md"] += (
                    b"\nOptional w.predict(value) inside auto.py registers the next other-player action. "
                    b"One final forecast per decision and version. Print your own evidence.\n"
                    b"Read _runs/last.out or _runs/last.err for the previous Bash output.\n")
                if compare_forecasts:
                    self._lib["w/__init__.py"] += b"\n" + (GUEST / "w/candidates.py").read_bytes().replace(b"\r\n", b"\n")
                    self._lib["README.md"] += (
                        b"w.predict(fn, candidates={'name': fn}) in auto.py. Up to 4 short ASCII names. "
                        b"fn(view) returns a prediction or None to skip. Use only that view. "
                        b"The primary must predict on the current view. A value also works in place of fn. "
                        b"Fits use up to 64 previous seat views. Plain values register for future scoring only. "
                        b"After a miss, compare fits separately from previously registered forecasts.\n")
        if api_reference:
            # Expose the exact injected contract on disk too. Archived revisions retain their old README.
            self._lib["README.md"] = api_reference.encode("utf-8")
            self.reference_sha256 = digest(self._lib["README.md"])
        self.game_mode = game_mode
        if game_mode:
            if not with_library or game_mode not in {"continuity", "decision", "execute", "pool"}:
                raise ValueError("Unknown game mode or missing w")
            self.tool = EXECUTE_BASH_TOOL if game_mode in {"execute", "pool"} else GAME_BASH_TOOL
            self._lib["w/game.py"] = (GUEST / "w/game.py").read_bytes()
            self._lib["README.md"] = (GUEST / "game.md").read_bytes()
            if game_mode in {"decision", "execute", "pool"}:
                self._lib["w/decision.py"] = (GUEST / "w/decision.py").read_bytes()
                self._lib["README.md"] += (
                    b"\nfrom w.decision import evaluate, regret\n"
                    b"# Native dict/list actions work. Supply your own scenarios and score.\n"
                    b"rows = evaluate(actions, {'low': 1, 'high': 3}, lambda a, x: a['gain'] - x*a['cost'])\n"
                    b"print(regret(rows))  # (action, worst gap to best), higher scores are better\n"
                )
            if game_mode in {"execute", "pool"}:
                self._lib["README.md"] += (
                    b"\nUse bash with submit=true for a single action computed from current data.\n"
                    b"Save a reusable check.py and rerun it with python check.py. Example ending:\n"
                    b"import json\nprint(json.dumps(chosen_action))\n"
                )
            if game_mode == "pool":
                self._lib["w/pool.py"] = (GUEST / "w/pool.py").read_bytes()
                self._lib["README.md"] += (GUEST / "pool.md").read_bytes()
        self._inputs: dict[str, bytes] = {}
        self.round = -1
        self.calls = 0
        self.audit: list[dict] = []
        self.rejections: list[dict] = []

    def install_initial(self, template, benchmark):
        """Clone a verified starter before the first turn. Never inherit another seat's state."""
        if not self.unified_mode or self.round != -1 or self.files or self.audit:
            raise ValueError("Install only into a fresh unified workspace")
        self.files = template.checkout(benchmark)
        if benchmark == "hanabi":
            from .initial import bind_hanabi
            bind_hanabi(self.files, self._lib)
        self.initial_workspace_sha256 = template.sha256

    def ready_for_auto(self):
        # An explicitly installed template starts on the first decision. After that
        # normal error handling, version checks and manual re-enabling apply.
        return (unified.check_ready(self.files, self.audit)
                or (self.initial_workspace_sha256 is not None and not self.audit and unified.AUTO in self.files))

    def manifest(self):
        protocol = PROTOCOL if not self.game_mode else "socialexec_game_v1_" + self.game_mode
        if self.with_trials:
            protocol = unified.PROTOCOL if self.unified_mode else "socialexec_trials_v1"
        if self.v2:
            protocol = "socialexec_workspace_v3" if self.compare_forecasts else "socialexec_workspace_v2"
        if self.bind_rules:
            protocol = "socialexec_workspace_v4"
        revision = 2 + int(self.parallel_rules) + int(self.lean_rules) + int(self.reuse_first)
        if self.compare_actions:
            revision = 8 if self.reply_stress else 7
        if self.ct_offers:
            revision = 10 if self.ct_reply_guide else 9
        if self.ct_call_guide:
            revision = 11
        if self.adjustable_preview:
            revision = 12
        if self.api_reference:
            revision = self.reference_revision
        return {"protocol": protocol,
                **({"initial_workspace_sha256": self.initial_workspace_sha256}
                   if self.initial_workspace_sha256 is not None else {}),
                **({"bind_rules": True, "revision": revision,
                    "candidate_limit": 10} if self.bind_rules else {}),
                **({"parallel_rules": True} if self.parallel_rules else {}),
                **({"lean_rules": True} if self.lean_rules else {}),
                **({"reuse_first": True} if self.reuse_first else {}),
                **({"compare_actions": True, "reply_history": True} if self.compare_actions else {}),
                **({"reply_stress": True} if self.reply_stress else {}),
                **({"ct_offers": True} if self.ct_offers else {}),
                **({"ct_reply_guide": True} if self.ct_reply_guide else {}),
                **({"ct_call_guide": True} if self.ct_call_guide else {}),
                **({"adjustable_preview": True} if self.adjustable_preview else {}),
                **({"api_reference_sha256": self.reference_sha256} if self.api_reference else {}),
                **({"compare_forecasts": True} if self.compare_forecasts else {}),
                **({"show_feedback": self.show_feedback, "compact_receipts": self.compact_receipts} if self.v2 else {}),
                "max_calls": self.max_calls, "tool": self.tool,
                "library_sha256": {path: digest(blob) for path, blob in self._lib.items()}}

    def begin_turn(self, *, context, history, events, task="", parameters=None, public_moves=None):
        self.review_due = False
        if context["seat"] != self.seat or context["round"] <= self.round:
            raise ValueError("Fresh turn from the same seat required")
        self.rejections = []
        inputs = input_files(context, history, events, task=task, parameters=parameters)
        if self.with_trials:
            # Only archive inputs already presented to this seat. The cursor
            # excludes any moves preceding the first decision in this workspace.
            if not isinstance(public_moves, list):
                raise ValueError("Expected public move records")
            if self._views and _json(public_moves[:self._views[-1][1]]) != self._prior_moves:
                raise ValueError("Public move history changed before the prior decision")
            current = json.loads(inputs["context.json"])
            archive = (unified.archive(public_moves, self._views, current) if self.unified_mode
                       else {"moves": public_moves, "views": self._views})
            if self.ct_offers:
                from time import perf_counter
                from . import ct_offers
                started = perf_counter()
                self.offer_data = archive["ct_offers"] = ct_offers.catalogue(current, public_moves, self.seat)
                self.offer_preview = ct_offers.preview(archive["ct_offers"])
                self.offer_preview["elapsed_s"] = perf_counter() - started
            inputs["trials.json"] = _json(archive)
            self._views.append((current, len(public_moves)))
            self.move_count = len(public_moves)
            self._prior_moves = _json(public_moves)
        self._inputs = inputs
        if self.unified_mode:
            self._hint = "c keys: " + ", ".join(parameters or {})
            self.round, self.calls = context["round"], 0
            return
        self._previous = next((a for a in reversed(self.audit)
                               if a["round"] == self.round and a["exit_code"] == 0
                               and not a["warning"] and "_runs/" not in a["command"]), None)
        if self.compact:
            self._hint = "c keys: " + ", ".join(parameters or {})
            if parameters and "round_history" in parameters:
                self._hint += ". c['round_history'] is a list of dicts with round, my_choice, opponent_choice, my_payoff."
            if self.with_trials:
                self._hint += f" | {len(self._views) - 1} past trials. " + self._trial_fields(parameters or {})
            self.round, self.calls = context["round"], 0
            return
        if self.game_mode:
            self._hint = self._game_hint(parameters)
            self.round, self.calls = context["round"], 0
            return
        parts = [f"events.jsonl 全量 {len(events)} 条"]
        if events and events[0]["kind"] == "message":
            first = events[0]
            parts.append("首行 " + _json({**first, "text": first["text"][:52]}).decode())
            fields = first["text"].split()
            if len(first["text"]) <= 48 and 2 <= len(fields) <= 6:
                parts.append('row["text"].split() = ' + _json(fields).decode())
            other = next((e for e in events if e["kind"] == "message"
                          and len(e["text"].split()) != len(fields) and len(e["text"]) <= 48), None)
            if other:
                parts.append("另例 " + _json(other).decode())
        if parameters:
            names = [
                f"{k}[0]={_json(v[0]).decode()}" if isinstance(v, list) and v else k
                for k, v in parameters.items()
            ]
            parts.append("context.json 含 " + ", ".join(names))
        if self.files:
            names = sorted(map(guest_path, self.files), key=lambda n: (not n.endswith((".py", ".sh")), n))
            parts.append("保留文件 " + json.dumps(names[:8], ensure_ascii=False)[:240])
        if self._previous:
            parts.append("上轮命令可查 _runs/previous.sh")
        self._hint = "。".join(parts)
        self.round, self.calls = context["round"], 0

    @staticmethod
    def _trial_fields(parameters):
        if "board" in parameters:
            return ("c['board'][r][col] is an int 0..4 indexing the chip lists. c['own_goal'] is [row, col]. "
                    "Move keys: player, action, offer_for_actor (actor's total holdings). Your move first in replies.")
        if "partner_hand" in parameters:
            return ("Each k in c['own_card_knowledge'] or c['partner_card_knowledge'] has k['color'], "
                    "k['rank'] (None if unknown), k['plausible_colors'], k['plausible_ranks']. "
                    "c['partner_hand'][i] has color and rank (1..5). Next playable rank is fireworks[color]+1. Read moves[i]['move']['action_type']. "
                    "Your move first in replies.")
        if "round_history" in parameters:
            return ("moves == c['round_history']. Read moves[i]['my_choice'] and moves[i]['opponent_choice']. "
                    "Each replies list holds one simultaneous round.")
        return ""

    def _game_hint(self, parameters):
        moves = parameters["moves"]
        start = parameters["new_from"]
        parts = [f"{len(moves)} public moves, {len(moves) - start} new since prior decision."]
        if self.round < 0:
            parts.append("c keys: " + ", ".join(k for k in parameters if k not in {"moves", "new_from"}))
        if moves and start == 0:
            parts.append("Latest public row: " + _json(moves[-1]).decode())
        if self.files:
            paths = sorted(map(guest_path, self.files), key=lambda p: (not p.endswith((".py", ".sh")), p))
            parts.append("Saved: " + json.dumps(paths[:6], ensure_ascii=False)[:180])
        return " ".join(parts)

    def turn_hint(self):
        return self._hint

    def default_preview(self, *, final_tool=False):
        if not self.adjustable_preview:
            return None
        if self.compact_receipts and not (self.compare_actions and final_tool):
            return unified.COMPACT_PREVIEW
        return unified.PREVIEW

    def _reject(self, args, reason: str, receipt: str) -> str:
        # These calls spend a slot but have no execution entry. Keep their metadata
        # separate from file history, previous commands and feedback sent to the model.
        if self.adjustable_preview:
            cmd = args.get("command") if isinstance(args, dict) else None
            compare = None
            if isinstance(cmd, str) and cmd.strip():
                compare = bool(re.match(r"^python3?\s+(?:-m\s+w\s+compare\b|compare\.py\b)", cmd.strip()))
            self.rejections.append(dict(call=self.calls, reason=reason, comparison_command=compare))
        return receipt

    def dispatch(self, name: str, args: dict, *, scheduled: bool = False, final_tool: bool = False) -> str:
        """Compatible with run_private_chat_turn. Return short text to the seat."""
        if not self._inputs:
            raise RuntimeError("Call begin_turn with the current visible view first")
        if self.calls >= self.max_calls:
            return "Bash limit reached. Return your action."
        self.calls += 1
        adjustable = self.adjustable_preview and not scheduled
        allowed = {"command", "preview_chars"} if adjustable else {"command"}
        if (name != "bash" or not isinstance(args, dict) or set(args) - allowed or "command" not in args
                or not isinstance(args["command"], str) or not args["command"].strip()
                or "\0" in args["command"] or len(args["command"].encode()) > MAX_COMMAND_BYTES):
            return self._reject(args, "invalid_arguments", "Expected bash(command) with one nonempty command up to 32 KiB.")
        if "preview_chars" in args and not unified.valid_preview_chars(args["preview_chars"]):
            size = args["preview_chars"]
            reason = ("preview_type" if type(size) is not int else
                      "preview_below_min" if size < unified.MIN_PREVIEW_CHARS else "preview_above_max")
            return self._reject(args, reason, f"preview_chars must be an integer from {unified.MIN_PREVIEW_CHARS} "
                                f"to {unified.MAX_PREVIEW_CHARS}. Command not run.")
        command = args["command"]
        snapshot = ShellFiles(self.files)
        if self.lean_rules and not scheduled:
            from . import lean
            detail = lean.current_details(self)
            if detail:
                snapshot["_runs/rules.txt"] = detail.encode()
        if self._previous:
            snapshot["_runs/previous.sh"] = self._previous["command"].encode()
        if self.audit:
            history = "".join(f"# round {a['round']} call {a['call']} exit={a['exit_code']}\n{a['command']}\n\n"
                              for a in self.audit)
            snapshot["_runs/history.txt"] = history.encode()[-1024 * 1024:]
        for tag, run in zip(("last", "prev", "older"), reversed(self._runs)):
            for ext, text in run.items():
                snapshot[f"_runs/{tag}.{ext}"] = text.encode()
        try:
            result, updated = self.backend.run(command, snapshot, dict(self._inputs), dict(self._lib))
        except WorkspaceValidationError as exc:
            if not (self.unified_mode and scheduled):
                return self._reject(args, "workspace_validation", f"Workspace rejected, no changes saved: {exc}")
            # Persist the pause even when validation rejected the scheduled snapshot.
            result = ShellExecResult(command, "", "", None, False, False, 0, snapshot_error=str(exc) or "rejected")
            updated = self.files
        if result.sandbox_error:
            raise SandboxInfrastructureError(result.error_message or "Bash sandbox failed")
        run = {"sh": command, "out": result.stdout, "err": result.stderr}
        self._runs.append(run)
        before = self.files
        marker = None
        comparison = None
        warning = ""
        if result.timed_out:
            warning = "Timeout. Changes discarded."
        elif result.snapshot_error:
            warning = f"Private snapshot rejected, changes discarded: {result.snapshot_error[:320]}"
        else:
            changes = ShellFiles(updated)
            if self.v2:
                from .feedback import MARKER
                marker = changes.pop(MARKER, None)
                changes.executables.discard(MARKER)
                if self.compare_actions:
                    from . import branches
                    comparison = changes.pop(branches.MARKER, None)
                    changes.executables.discard(branches.MARKER)
            for name in list(changes):
                if name.startswith("_runs/"):
                    del changes[name]
            changes.directories.discard("_runs")
            try:
                # Reserve capacity for the next turn's diagnostic files.
                check_files(changes, max_files=480, max_bytes=12 * 1024 * 1024)
            except ValueError as exc:
                warning = f"Private snapshot rejected, changes discarded: {exc}"
            else:
                self.files = changes
        self.audit.append({
            "episode": self.episode, "seat": self.seat, "round": self.round, "call": self.calls,
            **({"preview_chars": args.get("preview_chars")} if adjustable else {}),
            "input_sha256": {k: digest(v) for k, v in self._inputs.items()},
            "command": command, "stdout": result.stdout, "stderr": result.stderr,
            "exit_code": result.exit_code, "elapsed_s": result.elapsed_s,
            "truncated": result.truncated, "timed_out": result.timed_out, "warning": warning,
            "changed": {guest_path(p): digest(v) for p, v in self.files.items() if before.get(p) != v},
            "deleted": sorted(map(guest_path, before.keys() - self.files.keys())),
        })
        if self.unified_mode:
            if self.compare_actions:
                from . import branches
                evidence = branches.receipt(self, before, comparison, scheduled, marker is not None)
                if evidence is not None:
                    return evidence
            if self.bind_rules:
                return self._rule_receipt(before, marker, scheduled, final_tool=final_tool)
            notice = unified.track_check(self.files, self.audit, scheduled=scheduled)
            if marker:
                from .feedback import register
                label = register(marker, self.audit[-1], self.files, self.forecast_benchmark, self.move_count,
                                 trials=self._inputs["trials.json"] if self.compare_forecasts else None,
                                 show_candidates=not scheduled or self.review_due)
                notice = "\n".join(filter(None, (notice, label)))
            return unified.receipt(self.audit[-1], notice, compact=self.compact_receipts)
        return legacy_receipt(self.audit[-1])

    def _rule_receipt(self, before, marker, scheduled, *, final_tool=False):
        from .feedback import register
        e = self.audit[-1]
        label = ""
        sequence = reversed(self.audit[:-1]) if self.parallel_rules else self.audit[:-1]
        prior = next((a["forecast"] for a in sequence if a["round"] == self.round
                      and a["seat"] == self.seat and "forecast" in a), None)
        if marker is not None:
            label = register(marker, e, self.files, self.forecast_benchmark, self.move_count,
                             trials=self._inputs["trials.json"], bind_rules=True, prior_rule=prior,
                             lean_rules=self.lean_rules)
        if self.parallel_rules:
            from . import parallel
            result = parallel.intercept(self, before, prior, scheduled, label)
            if result is not None:
                return result
        changed = unified.AUTO in e["changed"] or unified.AUTO in e["deleted"]
        invalid = marker is not None and "forecast" not in e
        protect = (unified.AUTO in e["changed"] and marker is None
                   and unified.check_ready(before, self.audit[:-1]))
        if changed and (invalid or not unified._complete(e) or protect):
            # A failed edit is atomic, including any helper files changed by the same command.
            e["rolled_back"] = {"changed": e["changed"], "deleted": e["deleted"]}
            e.update(changed={}, deleted=[])
            self.files = before
            label = "Edit rejected. Prior files restored. " + (
                "Use w.test to replace a working rule." if protect and unified._complete(e) else label)
        notice = unified.track_check(self.files, self.audit, scheduled=scheduled)
        if self.lean_rules and e.get("forecast"):
            from . import lean
            return lean.receipt(e, e["forecast"], expanded=not scheduled or self.review_due)
        if (invalid and not e.get("rolled_back")) or (unified.AUTO in e["changed"] and not e.get("forecast")):
            e.pop("armed_sha256", None)
            notice = "auto.py paused. Test with python auto.py."
        message = "\n".join(filter(None, (notice, label)))
        if e.get("forecast") and len(e["stdout"]) > 320:
            # Preserve the entire stdout in the audit and _runs/last.out. Avoid replaying
            # prints of nested histories when the verified comparison is already available.
            e["preview_clipped"] = True
            return unified.receipt({**e, "stdout":unified._excerpt(e["stdout"].strip(), 200, "out")},
                                   message, compact=self.compact_receipts)
        # With no reread available, use the standard 2k receipt for ordinary calculations.
        full = self.compare_actions and final_tool and not scheduled
        if full:
            e["final_tool_preview"] = True
        return unified.receipt(e, message, compact=self.compact_receipts and not full)


def legacy_receipt(entry):
    """Original v6 preview, also usable for read-only comparisons on archived results."""
    out, clipped = truncate_text(entry["stdout"], 1600)
    err, err_clipped = truncate_text(entry["stderr"], 960)
    note = (f"Preview. Omitted {max(0,len(entry['stdout'])-1600)} stdout and "
            f"{max(0,len(entry['stderr'])-960)} stderr chars. See _runs/last.out and _runs/last.err."
            if clipped or err_clipped else "")
    if entry["truncated"]:
        note = "Output cap reached. Logs retain head and tail. Redirect large results to a file."
    return "\n".join(x for x in (
        f"exit={entry['exit_code']}", entry["warning"], out.strip(), err.strip(), note,
    ) if x)


def smoke():
    """Run only fixed synthetic data in a real container. No API requests."""
    from .shell_views import chat_view

    ws = ShellWorkspace(episode="smoke", seat="Alex")
    messages = [{"seat": "Lee", "text": "Draft ready"}]
    ws.begin_turn(**chat_view(messages, round_no=1, seat=ws.seat))
    for command in (
        "cat > check.py <<'PY'\nfrom w import *\nprint(messages[-1]['body'])\nPY\npython check.py",
        "grep KeyError _runs/last.err && sed -i 's/body/text/' check.py && python check.py",
    ):
        print(ws.dispatch("bash", {"command": command}))
    messages.append({"seat": "Lee", "text": "Revised"})
    ws.begin_turn(**chat_view(messages, round_no=2, seat=ws.seat))
    print(ws.dispatch("bash", {"command": "python check.py"}))
    if ([r["exit_code"] for r in ws.audit] != [1, 0, 0]
            or "Draft ready" not in ws.audit[1]["stdout"] or ws.audit[2]["stdout"].strip() != "Revised"):
        raise RuntimeError("Expected failure, repair and updated replay")
    print("Bash smoke passed.")


if __name__ == "__main__":
    smoke()
