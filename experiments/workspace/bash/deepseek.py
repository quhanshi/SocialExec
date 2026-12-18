"""Run the three-arm SocialExec shell pilot on the configured DeepSeek gateway."""
import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from random import Random
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[2] / "src"))

from pilot_cases import make_cases, parse, score
from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.adapters.models import tool_chat, sanitization
from socialrsi.agents import tool_loop
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.runtime import model_text
from socialrsi.runtime.accounting import load_prices, usage_report
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import read_jsonl
from socialrsi.workspace import sandbox, shell, shell_backend, shell_views
from socialrsi.workspace.shell import ShellWorkspace

RUNS = ROOT / "runs/workspace_bash"
SYSTEM = ('你接手一个分轮更新的协作任务。根据当时可见记录作出本轮决定。后续记录独立到达。'
          '每轮仅返回一个 JSON 对象，answer 是字符串数组，note 是一条简短的中文依据或要求发送的消息。'
          '例如 {"answer":["X"],"note":"依据第 3 条。"}。不输出内部思考、代码或额外说明。')
SMOKE = ("本次是执行检查。首轮请实际使用 Bash 把从完整记录计算答案的 Python 程序存入 check.py 并运行。"
         "次轮原样执行 python check.py。")
POLICY = BudgetPolicy(protocol_version="strict_tool_v2", max_private_steps_per_turn=shell.MAX_CALLS,
                      max_tool_calls_per_turn=shell.MAX_CALLS, max_model_calls_per_turn=shell.MAX_CALLS + 1, max_subcalls_per_turn=0,
                      max_tokens_per_call=MAX_TOKENS_PER_CALL, max_total_tokens_per_turn=60000)
CASES = make_cases()


@dataclass(frozen=True)
class Task:
    scenario: str
    arm: str
    repeat: int
    model: str = DEFAULT_MODEL

    @property
    def record_key(self):
        return f"{self.scenario}-{self.arm}-{self.repeat}"


def plan(smoke):
    if smoke:
        return [Task("04", arm, 0) for arm in "BC"]
    rng = Random(121418)
    tasks = []
    for repeat in (1, 2):
        order = list(CASES)
        rng.shuffle(order)
        for case in order:
            tasks.extend(Task(case, arm, repeat) for arm in rng.sample("ABC", 3))
    return tasks


def ws_for(task, backend=None):
    if task.arm == "A":
        return None
    return ShellWorkspace(episode=task.record_key, seat="You", with_library=task.arm == "C", backend=backend)


def protocol(tasks, image):
    files = [Path(__file__), HERE / "build_handoff.py", HERE / "pilot_cases.py",
             *[Path(m.__file__) for m in (shell, sandbox, shell_backend, shell_views, tool_loop,
                                          tool_chat, sanitization, model_text)]]
    return dict(experiment_id="workspace/bash", model=DEFAULT_MODEL, effort="low",
                system=SYSTEM, smoke=SMOKE if not tasks[0].repeat else None, budget=asdict(POLICY),
                docker_image=image, tasks=[asdict(t) for t in tasks],
                arms={k: ws_for(Task("04", k, 1)).manifest() for k in "BC"},
                cases={k: [asdict(r) for r in CASES[k]] for k in sorted({t.scenario for t in tasks})},
                source={p.name: sha256(p.read_bytes()).hexdigest() for p in files})


def carry_reasoning(chat):
    # Retain gateway-required tool continuation fields within a turn only.
    cache = {}
    def call(model, system, history, **opts):
        wire = []
        for message in history:
            calls = message.get("tool_calls")
            if calls and calls[0]["id"] in cache:
                message = dict(message, reasoning_content=cache[calls[0]["id"]])
            wire.append(message)
        result = chat(model, system, wire, **opts)
        if result.get("tool_calls") and isinstance(result.get("reasoning_content"), str):
            cache[result["tool_calls"][0]["id"]] = result["reasoning_content"]
        return result
    return call


def play(task, chat, scheduler, backend):
    ws = ws_for(task, backend)
    tools = [] if ws is None else [ws.tool]
    system = SYSTEM
    if not task.repeat:
        system += SMOKE + ("使用预装 w.messages。" if task.arm == "C" else "读取 events.jsonl。")
    convo, turns = [], []

    def dispatch(name, args):
        with scheduler.docker_semaphore:
            output = ws.dispatch(name, args)
        left = ws.max_calls - ws.calls
        return output + (f"\n本轮剩余 {left} 次命令。" if left <= 2 else "")

    for turn, case in enumerate(CASES[task.scenario], 1):
        prompt = case.prompt
        if ws:
            ws.begin_turn(**case.view)
            prompt += "\n" + ws.turn_hint()
        messages = [*convo, dict(role="user", content=prompt)]
        begin = len(ws.audit) if ws else 0
        outcome = run_private_chat_turn(
            call_model=carry_reasoning(chat), model=task.model, system=system, messages=messages,
            tools=tools, allowed_tool_names={tool["name"] for tool in tools}, dispatch_tool=dispatch,
            seat_name="You", round_no=turn, max_rounds=len(CASES[task.scenario]), budget_policy=POLICY,
            closing_prompt="工具步骤已结束。现在请只提交本轮要求的 JSON。", call_kwargs={"reasoning_effort": "low"},
        )
        text = outcome.response.get("text", "")
        predicted = parse(text)
        convo.extend([dict(role="user", content=case.prompt), dict(role="assistant", content=text)])
        snapshots = {}
        if ws:
            for name, data in ws.files.items():
                if name.endswith((".py", ".sh", ".json", ".md")) and len(data) <= 32768:
                    snapshots[name] = data.decode("utf-8", "replace")
        turns.append(dict(turn=turn, expected=case.expected, answer=predicted, public=text,
                          workspace_hint=ws.turn_hint() if ws else "",
                          correct=score(task.scenario, predicted, case.expected),
                          budget=outcome.budget, calls=outcome.call_records, events=outcome.tool_events,
                          audit=ws.audit[begin:] if ws else [], files=snapshots))
    usage = {k: sum(t["budget"][k] for t in turns) for k in ("input_tokens", "output_tokens", "reasoning_tokens")}
    return dict(**asdict(task), record_key=task.record_key, turns=turns, **usage,
                passed=all(row["correct"] for row in turns))


def report_usage(directory):
    usage = usage_report(directory)
    print({k: usage.get(k) for k in ("requests", "input_tokens", "output_tokens", "reasoning_tokens")})


def run(tasks, directory):
    image = image_id("socialexec-ci:py312")
    default, credentials = resolve_role_credentials(DEFAULT_MODEL, ROOT)
    provider = load_billing(ROOT, default, evaluated_credentials=[credentials])
    reading = provider.read()
    if reading.remaining <= 0:
        raise RuntimeError("No active balance")
    def worker(task, scheduler):
        with ToolChat(credentials) as chat:
            return play(task, chat, scheduler, shell_backend.ShellBackend(image=image))
    result = execute_batch(tasks=tasks, run_dir=directory, frozen=protocol(tasks, image),
                           prepare=lambda _: None, worker=worker, prices=load_prices(ROOT),
                           billing_provider=provider, max_balance_drop=float(reading.remaining),
                           initial_concurrency=10, max_concurrency=16, docker_concurrency=4,
                           show_progress=False, secrets=(default.api_key, credentials.api_key))
    print({k: result[k] for k in ("state", "completed_now", "error_count", "pending", "stop_reason")})
    report_usage(directory)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("preview", "smoke", "run"))
    parser.add_argument("--run-id", default="flash1214_v5")
    opts = parser.parse_args()
    if not opts.run_id.replace("_", "").isalnum():
        parser.error("Use a simple run identifier")
    smoke = opts.action == "smoke"
    tasks = plan(smoke)
    directory = RUNS / (opts.run_id + ("_smoke" if smoke else ""))
    print(DEFAULT_MODEL, len(tasks), "episodes", sum(len(CASES[t.scenario]) for t in tasks), "turns", flush=True)
    if opts.action != "preview":
        run(tasks, directory)
        if smoke:
            for row in read_jsonl(directory / "episodes.jsonl"):
                if not row.get("error"):
                    for t in row["turns"]:
                        print(row["arm"], t["turn"], t["answer"], [a["exit_code"] for a in t["audit"]],
                              list(t["files"]), {k: t["budget"][k] for k in
                                                 ("input_tokens", "output_tokens", "reasoning_tokens")})
