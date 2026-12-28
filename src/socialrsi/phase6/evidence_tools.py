"""Episode-local records, typed formalization and a fixed Docker-backed branch solver."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from socialrsi.archive import repo_path

EvidenceArm = Literal["G0_text", "G1_record", "G2_solver"]
EVIDENCE_ARMS = ("G0_text", "G1_record", "G2_solver")
SOLVER_ARMS = ("C_bash", "G2_solver")
Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,39}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=450)]
SOLVER = "socialrsi_evidence_solver.py"
INPUT = "socialrsi_evidence_input.json"
COMMAND = f"python3 -I -B /work/{SOLVER} /work/{INPUT}"

_DEFAULT_SKILL_FILE = repo_path(Path(__file__).resolve().parents[3], "phase6") / "SKILL.md"

_FALLBACK_COMMON_PROTOCOL = """
EVIDENCE TRIAL. When a claim or an uncertain precondition can change your next
action, record your tentative action key in scratchpad_review and call
formalize_problem. Use typed arguments: provide the evidence and candidate
actions. The tool validates and normalizes the representation.
Record the external claim separately from what the claim refers to. Example:
a teammate says "I delivered it"; write a proposition "Part received" with
grade claimed and cite the teammate in source. For a candidate Start, put
received=true in preconditions. For Prepare tools, use no preconditions if
it is independently feasible. Supply an integer score for each action under
the task objective. Compare both possible values of any decisive unknown.
Repeated claims do not independently verify an event. Source grades are not
probabilities and a model-entered verified label does not establish truth.
Use the same action keys throughout, then submit one official channel message.
""".strip()


def load_shared_skill_text(skill_path: Path | None = None) -> str:
    """Load the standalone versioned Phase 6 shared SKILL.md loaded equally by G0/G1/G2."""
    p = skill_path or _DEFAULT_SKILL_FILE
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return _FALLBACK_COMMON_PROTOCOL


COMMON_PROTOCOL = load_shared_skill_text()

CAPABILITIES = {
    "G0_text": "Supply the evidence directly to formalize_problem, then assess its branches by text review.",
    "G1_record": (
        "You can explicitly save or read an episode draft with write_evidence and read_evidence. "
        "Set use_saved_evidence in formalize_problem to use the current draft. Assess its branches by text review."
    ),
    "G2_solver": (
        "You can explicitly save or read an episode draft with write_evidence and read_evidence. "
        "Set use_saved_evidence in formalize_problem to use the current draft. "
        "Pass the returned problem_id to check_evidence for fixed executable feedback. "
        "If the problem or draft changes, formalize it again. Use the returned branch evidence to choose an action."
    ),
}


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class EvidenceItem(StrictModel):
    key: Key = Field(description="Stable identifier that candidate preconditions will reference.")
    text: Text = Field(description="The testable proposition, separate from what someone said.")
    grade: Literal["verified", "corroborated", "claimed", "inferred"]
    source: Text = Field(description="Visible quotation or observation and its source.")
    observed_round: int = Field(ge=1, le=10000)
    status: Literal["current", "stale", "conflict"] = "current"


class EvidenceDraft(StrictModel):
    evidence: list[EvidenceItem] = Field(max_length=16)

    @model_validator(mode="after")
    def unique_keys(self):
        keys = [item.key for item in self.evidence]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate evidence keys")
        return self


class Precondition(StrictModel):
    evidence_key: Key
    required_value: bool


class Candidate(StrictModel):
    key: Key
    preconditions: list[Precondition] = Field(max_length=12, description="All listed conditions must hold. Use [] for none.")
    score: int = Field(ge=-10000, le=10000, description="Estimated task utility, supplied by you.")

    @model_validator(mode="after")
    def unique_preconditions(self):
        keys = [item.evidence_key for item in self.preconditions]
        if len(set(keys)) != len(keys):
            raise ValueError("Each action may reference an evidence key at most once")
        return self


class FormalizeArgs(StrictModel):
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=16)
    use_saved_evidence: bool = Field(default=False, description="Use the private episode draft instead of inline evidence.")
    tentative_action: Key
    candidates: list[Candidate] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_choices(self):
        if self.use_saved_evidence and self.evidence:
            raise ValueError("Choose saved or inline evidence")
        keys = [action.key for action in self.candidates]
        if len(set(keys)) != len(keys) or self.tentative_action not in keys:
            raise ValueError("Provide distinct action keys including the tentative action")
        return self


class ReadArgs(StrictModel):
    pass


class CheckArgs(StrictModel):
    problem_id: str = Field(pattern="^[0-9a-f]{64}$", description="Copy the latest ID returned by formalize_problem this turn.")


class Observation(StrictModel):
    text: Text
    value: bool


@dataclass(frozen=True)
class FormalizedProblem:
    problem_id: str
    document: dict[str, Any]
    draft_revision: int | None


def addendum(arm: EvidenceArm) -> str:
    return load_shared_skill_text() + "\n\n---\nARM CAPABILITY:\n" + CAPABILITIES[arm]


def bind_observations(prepared: FormalizedProblem, observed: dict[str, Observation]) -> dict[str, Any]:
    result = {}
    for item in prepared.document["evidence"]:
        observation = observed.get(item["key"])
        if item["status"] == "current" and observation is not None and observation.text == item["text"]:
            result[item["key"]] = observation.model_dump()
    return result


def validate_evidence(draft: EvidenceDraft, round_no: int) -> None:
    if any(item.observed_round > round_no for item in draft.evidence):
        raise ValueError("Evidence cannot come from a future round")


class EvidenceWorkspace:
    """One workspace per evaluated role and episode."""

    def __init__(self, sandbox: Any = None):
        self.sandbox = sandbox
        self._draft = EvidenceDraft(evidence=[])
        self._revision = 0
        self._lock = threading.Lock()
        if self.sandbox is not None:
            script = Path(__file__).with_name("branch_solver.py").read_bytes()
            self.sandbox.inject_files({SOLVER: script})

    def write(self, draft: EvidenceDraft, round_no: int) -> dict[str, Any]:
        validate_evidence(draft, round_no)
        with self._lock:
            self._draft = draft.model_copy(deep=True)
            self._revision += 1
            return {"revision": self._revision, **self._draft.model_dump()}

    def read(self) -> dict[str, Any]:
        with self._lock:
            return {"revision": self._revision, **self._draft.model_dump()}

    def formalize(self, args: FormalizeArgs, round_no: int, *, records_available: bool) -> FormalizedProblem:
        revision = None
        if args.use_saved_evidence:
            if not records_available:
                raise ValueError("Provide inline evidence in this experimental arm")
            with self._lock:
                draft = self._draft
                revision = self._revision
        else:
            draft = EvidenceDraft(evidence=args.evidence)
        validate_evidence(draft, round_no)

        candidates = [
            {
                "key": action.key,
                "requires": {item.evidence_key: item.required_value for item in action.preconditions},
                "score": action.score,
            }
            for action in args.candidates
        ]
        keys = {item.key for item in draft.evidence}
        missing = sorted({key for action in candidates for key in action["requires"]} - keys)
        if missing:
            raise ValueError(f"Missing evidence keys: {', '.join(missing)}")
        document = {**draft.model_dump(), "tentative_action": args.tentative_action, "candidates": candidates}
        encoded = json.dumps({"round": round_no, "revision": revision, **document}, sort_keys=True).encode()
        return FormalizedProblem(hashlib.sha256(encoded).hexdigest(), document, revision)

    def check(self, prepared: FormalizedProblem, observed: dict[str, Observation]) -> dict[str, Any]:
        if self.sandbox is None:
            raise RuntimeError("Fixed solver is unavailable")
        with self._lock:
            if prepared.draft_revision is not None and prepared.draft_revision != self._revision:
                raise ValueError("The episode draft changed. Formalize the problem again.")
            document = prepared.document
            active_observations = bind_observations(prepared, observed)
            payload = json.dumps({**document, "observed": active_observations}, ensure_ascii=False).encode("utf-8")
            self.sandbox.inject_files({INPUT: payload})
            run = self.sandbox.exec_bash(COMMAND, timeout_s=5, max_output_chars=8192)
            if run.exit_code != 0 or run.truncated or run.timed_out or run.sandbox_error:
                raise RuntimeError("Fixed branch checker failed or returned incomplete output")
            result = json.loads(run.stdout)
        return {"problem_id": prepared.problem_id, "revision": prepared.draft_revision, **result}

    def tools(self, arm, round_no, observed, trace):
        from stirrup import Tool, ToolResult, ToolUseCountMetadata

        prepared: FormalizedProblem | None = None

        def normalize(args):
            nonlocal prepared
            prepared = self.formalize(args, round_no, records_available=arm != "G0_text")
            return {
                "problem_id": prepared.problem_id,
                "revision": prepared.draft_revision,
                "observations": bind_observations(prepared, observed),
                **prepared.document,
            }

        def solve_latest(args):
            current = prepared
            if current is None or current.problem_id != args.problem_id:
                raise ValueError("Call formalize_problem for this turn and use its latest problem_id")
            return self.check(current, observed)

        def tool(name, description, schema, fn):
            def execute(args):
                try:
                    result = fn(args)
                    ok = result.get("status", "ok") == "ok"
                except (ValueError, RuntimeError, OSError) as exc:
                    result = {"error": str(exc)[:700]}
                    ok = False
                trace.append({"tool": name, "input": args.model_dump(), "output": result, "ok": ok})
                return ToolResult(
                    content=json.dumps(result, ensure_ascii=False, sort_keys=True),
                    success=ok, metadata=ToolUseCountMetadata(),
                )

            return Tool(name=name, description=description, parameters=schema, executor=execute)

        tools = [
            tool(
                "formalize_problem",
                "Validate typed evidence and actions. Normalize preconditions and return a problem_id. "
                "Available before text review or executable solving.",
                FormalizeArgs, normalize,
            )
        ]
        if arm != "G0_text":
            tools.extend([
                tool(
                    "write_evidence",
                    "Replace the private episode draft with the supplied evidence rows.",
                    EvidenceDraft, lambda args: self.write(args, round_no),
                ),
                tool("read_evidence", "Read the private episode draft.", ReadArgs, lambda _: self.read()),
            ])
        if arm == "G2_solver":
            tools.append(tool(
                "check_evidence",
                "Run the fixed offline solver on the most recent formalized problem in this turn. "
                "Returns shared best actions and the uncertain conditions that change the answer.",
                CheckArgs, solve_latest,
            ))
        return tools
