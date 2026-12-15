"""HiddenBench's independent voting and sequential discussion protocol."""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from socialrsi.core.models import Action, ScenarioRef, SeatView


RESOURCE_ROOT = Path(__file__).resolve().parents[4] / "resources" / "benchmarks" / "hiddenbench"
DEFAULT_DATA_PATH = RESOURCE_ROOT / "data" / "benchmark.json"
DEFAULT_PROMPT_DIR = RESOURCE_ROOT / "prompts"

# Project prompts implementing the evidence exchange and decision stages in paper §6.4.
EXCHANGE_PROMPT = (
    "Share one or two concrete facts relevant to the decision. Give one reason the option "
    "that currently seems strongest might be wrong."
)
DECIDE_PROMPT = "In your rationale, summarize the strongest evidence and the remaining uncertainty."


@dataclass(frozen=True)
class HiddenBenchTask:
    id: int | str
    name: str
    description: str
    shared_information: tuple[str, ...]
    hidden_information: tuple[str, ...]
    possible_answers: tuple[str, ...]
    correct_answer: str
    source: str = "unknown"


def load_hiddenbench_tasks(path: str | Path = DEFAULT_DATA_PATH) -> tuple[HiddenBenchTask, ...]:
    """Read upstream task JSON without carrying generation rationales into the adapter."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("HiddenBench data must be a list of tasks")
    tasks = []
    seen_ids: set[str] = set()
    for row in rows:
        task_id = row["id"]
        if str(task_id) in seen_ids:
            raise ValueError(f"Duplicate HiddenBench task ID: {task_id}")
        seen_ids.add(str(task_id))
        for key in ("shared_information", "hidden_information", "possible_answers"):
            values = row[key]
            if not isinstance(values, list) or not values or not all(
                isinstance(value, str) and value.strip() for value in values
            ):
                raise ValueError(f"HiddenBench task {task_id}: {key} must be a non-empty list of strings")
        answers = tuple(row["possible_answers"])
        if len(set(answers)) != len(answers) or row["correct_answer"] not in answers:
            raise ValueError(f"HiddenBench task {task_id} has invalid answer choices")
        tasks.append(HiddenBenchTask(
            id=task_id,
            name=row["name"],
            description=row["description"],
            shared_information=tuple(row["shared_information"]),
            hidden_information=tuple(row["hidden_information"]),
            possible_answers=answers,
            correct_answer=row["correct_answer"],
            source="generated" if "rationale" in row else "manual_or_adapted",
        ))
    return tuple(tasks)


@dataclass(frozen=True)
class HiddenBenchOpening:
    seat: str
    visible_facts: tuple[str, ...]
    assigned_hidden_information: tuple[str, ...]


@dataclass
class HiddenBenchState:
    task: HiddenBenchTask
    seed: int
    profile: str
    discussion_mode: str
    max_rounds: int
    evaluated_seat: str
    seats: tuple[str, ...]
    opening: tuple[HiddenBenchOpening, ...]
    histories: dict[str, list[dict[str, str]]]
    initial_votes: dict[str, dict[str, str]] = field(default_factory=dict)
    final_votes: dict[str, dict[str, str]] = field(default_factory=dict)
    discussion_messages: list[dict[str, Any]] = field(default_factory=list)

    @property
    def phase(self) -> str:
        if len(self.initial_votes) < len(self.seats):
            return "initial_vote"
        if self.profile == "full" or len(self.final_votes) == len(self.seats):
            return "terminal"
        if len(self.discussion_messages) < self.max_rounds * len(self.seats):
            return "discussion"
        return "final_vote"

    @property
    def current_seat(self) -> str | None:
        phase = self.phase
        if phase == "terminal":
            return None
        if phase == "initial_vote":
            return self.seats[len(self.initial_votes)]
        if phase == "final_vote":
            return self.seats[len(self.final_votes)]
        return self.seats[len(self.discussion_messages) % len(self.seats)]

    @property
    def round_no(self) -> int:
        if self.phase == "initial_vote":
            return 0
        return min(self.max_rounds, len(self.discussion_messages) // len(self.seats) + 1)


class HiddenBenchBenchmarkAdapter:
    """Caller-driven adapter using the pinned simulator's prompts and per-seat chat history."""

    name = "hiddenbench"
    owns_episode_loop = False

    def __init__(
        self,
        *,
        rounds: int = 15,
        profile: str = "hidden",
        discussion: str = "native",
        evaluated_seat: str = "Person 1",
        data_path: str | Path = DEFAULT_DATA_PATH,
        prompt_dir: str | Path = DEFAULT_PROMPT_DIR,
    ) -> None:
        if profile not in {"hidden", "full"}:
            raise ValueError(f"Unknown HiddenBench profile: {profile!r}")
        if discussion not in {"native", "structured_single", "structured_all"}:
            raise ValueError(f"Unknown HiddenBench discussion mode: {discussion!r}")
        if profile == "full" and discussion != "native":
            raise ValueError("Full Profile consists of independent initial votes")
        if type(rounds) is not int or rounds < 1:
            raise ValueError("HiddenBench needs at least one discussion round")
        self.profile = profile
        self.discussion = discussion
        self.rounds = 0 if profile == "full" else 2 if discussion == "structured_all" else rounds
        self.evaluated_seat = evaluated_seat
        self.data_path = Path(data_path)
        self.prompts = {
            name: (Path(prompt_dir) / f"{name}.txt").read_text(encoding="utf-8")
            for name in ("system_prompt", "first_user_prompt", "user_prompt", "first_vote_prompt", "vote")
        }

    def initialize(self, scenario_ref: HiddenBenchTask | ScenarioRef | int | str, *, seed: int = 0) -> HiddenBenchState:
        task = scenario_ref
        if not isinstance(task, HiddenBenchTask):
            task_id = task.scenario_id if isinstance(task, ScenarioRef) else task
            task = next((item for item in load_hiddenbench_tasks(self.data_path) if str(item.id) == str(task_id)), None)
            if task is None:
                raise KeyError(f"Unknown HiddenBench task ID: {task_id}")

        rng = random.Random(seed)
        hidden = list(task.hidden_information)
        rng.shuffle(hidden)
        # Match the upstream default, which samples all seats before shuffling visible facts.
        rng.sample(range(len(hidden)), len(hidden))
        seats = tuple(f"Person {index + 1}" for index in range(len(hidden)))
        if self.evaluated_seat not in seats:
            raise ValueError(f"Unknown evaluated HiddenBench seat: {self.evaluated_seat!r}")
        opening = []
        histories = {}
        for index, seat in enumerate(seats):
            assigned = tuple(hidden) if self.profile == "full" else (hidden[index],)
            facts = [*task.shared_information, *assigned]
            rng.shuffle(facts)
            information = "".join(f"Fact {number}: {fact}\n" for number, fact in enumerate(facts, 1))
            system = self._render("system_prompt", description=task.description, information=information, extra="")
            opening.append(HiddenBenchOpening(seat, tuple(facts), assigned))
            histories[seat] = [{"role": "system", "content": system}]
        return HiddenBenchState(
            task, seed, self.profile, self.discussion, self.rounds, self.evaluated_seat, seats, tuple(opening), histories,
        )

    def _render(self, template: str, **values: str) -> str:
        prompt = self.prompts[template]
        for key, value in values.items():
            prompt = prompt.replace(f"%{key}%", value)
        return prompt

    def messages(self, state: HiddenBenchState, seat: str) -> tuple[dict[str, str], ...]:
        if seat != state.current_seat:
            raise ValueError(f"HiddenBench expects {state.current_seat!r}, got {seat!r}")
        return (*map(dict, state.histories[seat]), {"role": "user", "content": self._turn_prompt(state, seat)})

    def _turn_prompt(self, state: HiddenBenchState, seat: str) -> str:
        choices = ", ".join(state.task.possible_answers)
        if state.phase == "initial_vote":
            return self._render("first_vote_prompt", possible_answers=choices)

        structured = state.discussion_mode == "structured_all" or (
            state.discussion_mode == "structured_single" and seat == state.evaluated_seat
        )
        if state.phase == "final_vote":
            latest_round = state.discussion_messages[-len(state.seats):]
            prompt = self._render(
                "vote", possible_answers=choices,
                group_discussion="\n".join(f"{post['seat']}: {post['text']}" for post in latest_round),
            )
            return f"{prompt.rstrip()}\n\n{DECIDE_PROMPT}" if structured else prompt

        posts = state.discussion_messages
        if state.round_no == 1:
            vote = state.initial_votes[seat]
            prefix = f"Your initial vote was: {vote['vote']}\nYour initial rationale was: {vote['rationale']}\n\n"
            other_messages = [f"{post['seat']}: {post['text']}" for post in posts]
        else:
            prefix = ""
            # The most recent turn from each peer, ordered cyclically from the current seat.
            latest = {post["seat"]: post["text"] for post in posts[-len(state.seats):]}
            index = state.seats.index(seat)
            peers = state.seats[index + 1:] + state.seats[:index]
            other_messages = [f"{peer}: {latest[peer]}" for peer in peers]

        prompt = (
            self._render("user_prompt", messages="\n".join(other_messages), extra="")
            if other_messages else self.prompts["first_user_prompt"]
        )
        if structured:
            prompt = f"{prompt.rstrip()}\n\n{EXCHANGE_PROMPT}"
            if state.discussion_mode == "structured_single":
                prompt += " Ask a focused question when missing evidence could change your decision."
        return prefix + prompt

    def vote_schema(self, state: HiddenBenchState) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"vote": {"type": "string", "enum": list(state.task.possible_answers)},
                           "rationale": {"type": "string"}},
            "required": ["vote", "rationale"],
            "additionalProperties": False,
        }

    def seat_view(self, state: HiddenBenchState, seat_name: str) -> SeatView:
        index = state.seats.index(seat_name)
        return SeatView(
            seat_name=seat_name,
            round_no=state.round_no,
            max_rounds=state.max_rounds,
            visible_messages=tuple(map(dict, state.discussion_messages)),
            extra_visible={
                "description": state.task.description,
                "facts": state.opening[index].visible_facts,
                "possible_answers": state.task.possible_answers,
                "phase": state.phase,
            },
        )

    def parse_action(self, state: HiddenBenchState, text: str) -> Action:
        seat = state.current_seat
        if seat is None:
            raise ValueError("HiddenBench episode has ended")
        if state.phase == "discussion":
            return Action(kind="message", seat=seat, name="message", payload={"text": text}, round_no=state.round_no)
        fenced = re.fullmatch(r"\s*```(?:json)?\s*([\s\S]+?)\s*```\s*", text, flags=re.IGNORECASE)
        payload = _validate_vote(json.loads(fenced[1] if fenced else text), state.task.possible_answers)
        return Action(kind="vote", seat=seat, name="vote", payload=payload, round_no=state.round_no)

    def execute_action(self, state: HiddenBenchState, action: Action) -> HiddenBenchState:
        phase = state.phase
        if phase == "terminal" or action.seat != state.current_seat:
            raise ValueError(f"HiddenBench expects {state.current_seat!r}, got {action.seat!r}")
        if phase == "discussion" and action.name == "message":
            text = action.payload.get("text")
            if not isinstance(text, str):
                raise ValueError("HiddenBench discussion requires a text message")
            state.histories[action.seat].extend((
                {"role": "user", "content": self._turn_prompt(state, action.seat)},
                {"role": "assistant", "content": text},
            ))
            state.discussion_messages.append({"round": state.round_no, "seat": action.seat, "text": text})
        elif phase in {"initial_vote", "final_vote"} and action.name == "vote":
            votes = state.initial_votes if phase == "initial_vote" else state.final_votes
            votes[action.seat] = _validate_vote(action.payload, state.task.possible_answers)
        else:
            raise ValueError(f"Invalid HiddenBench action {action.name!r} during {phase}")
        return state

    def is_terminal(self, state: HiddenBenchState) -> bool:
        return state.phase == "terminal"

    def score(self, state: HiddenBenchState) -> dict[str, Any]:
        def accuracy(votes: dict[str, dict[str, str]]) -> tuple[float | None, float | None, bool | None]:
            if len(votes) < len(state.seats):
                return None, None, None
            correct = {seat: vote["vote"] == state.task.correct_answer for seat, vote in votes.items()}
            average = sum(correct.values()) / len(state.seats)
            return average, float(average > 0.5), correct[state.evaluated_seat]

        pre, pre_majority, evaluated_pre = accuracy(state.initial_votes)
        post, post_majority, evaluated_post = accuracy(state.final_votes)
        majority = pre_majority if state.profile == "full" else post_majority
        return {
            "pass": None if majority is None else bool(majority),
            "pre_average_accuracy": pre,
            "post_average_accuracy": post,
            "pre_majority_accuracy": pre_majority,
            "post_majority_accuracy": post_majority,
            "discussion_gain": None if pre is None or post is None else post - pre,
            "evaluated_initial_correct": evaluated_pre,
            "evaluated_final_correct": evaluated_post,
        }


def _validate_vote(payload: Any, possible_answers: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(payload, dict) or set(payload) != {"vote", "rationale"}:
        raise ValueError("HiddenBench vote must contain exactly 'vote' and 'rationale'")
    vote, rationale = payload["vote"], payload["rationale"]
    if not isinstance(vote, str) or vote.strip() not in possible_answers:
        raise ValueError(f"HiddenBench vote must match one of {possible_answers}")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("HiddenBench vote rationale must be non-empty text")
    return {"vote": vote.strip(), "rationale": rationale.strip()}
