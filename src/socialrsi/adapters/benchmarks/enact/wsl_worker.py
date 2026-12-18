"""One native BenchmarkRunner per process. Only the host has model credentials.

Keep the upstream joint turn, message buffer, postconditions and evaluator intact.
A planner call yields its own prompt, then blocks until the host replies for that
same seat. Simulator output, including C++ logging, never shares the RPC pipe.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

_wire = None
_inbox = {}


def _write(data):
    print(json.dumps(data, ensure_ascii=False, allow_nan=False), file=_wire, flush=True)


def _read():
    line = sys.stdin.readline()
    if not line:
        raise SystemExit()
    req = json.loads(line)
    if req["cmd"] == "close":
        raise SystemExit()
    return req


class SeatLLM:
    """Hydra's partial LLM target for the pinned text planner and its perception tools."""

    def __init__(self, config, uid):
        self.uid = int(uid)
        self.llm_conf = config

    def generate(self, prompt, stop=None, **kwargs):
        if not isinstance(prompt, str):
            raise ValueError("Only native text mode is supported")
        seat = f"agent_{self.uid}"
        if stop == "Assigned!":
            kind = "decision"
        elif stop == "<Done>":
            kind = "perception"
        elif "The episode is over." in prompt:
            kind = "probe"
        else:
            raise RuntimeError("Unexpected upstream model request")
        _write({"ok": True, "kind": kind, "seat": seat, "prompt": prompt,
                "messages": _inbox.pop(self.uid, []) if kind == "decision" else []})
        request = _read()
        params = request["params"]
        if request["cmd"] != "step" or params["seat"] != seat or params["kind"] != kind:
            raise RuntimeError("Mismatched host response")
        text = params["response"]
        if kind == "decision":
            return f"Selected action.\nAgent_{self.uid}_Action: {text}"
        return text


def _run(params, root, output):
    from hydra import compose, initialize_config_dir
    from omegaconf import open_dict
    from habitat_llm.agent.env import register_actions, register_measures, register_sensors, remove_visual_sensors
    from habitat_llm.agent.env.dataset import EnactToMDatasetV0
    from habitat_llm.agent.env.environment_interface import EnvironmentInterface
    from habitat_llm.utils import fix_config, setup_config
    from enacttom.runner import BenchmarkRunner
    from enacttom.runner.benchmark import task_to_instruction
    from enacttom.task_gen import GeneratedTask
    from enacttom.task_gen.scene_loader import apply_agent_spawns

    row = params["task_row"]
    task = GeneratedTask.from_dict(row)
    with initialize_config_dir(config_dir=str(root / "habitat_llm" / "conf"), version_base=None):
        cfg = compose(config_name=f"examples/enacttom_{task.num_agents}_robots")
    with open_dict(cfg):
        cfg.benchmark_run_mode = "standard"
        cfg.benchmark_observation_mode = "text"
        cfg.world_model.partial_obs = True
        cfg.agent_asymmetry = True
        cfg.evaluation.output_dir = output
        cfg.paths.results_dir = f"{output}/results"
        cfg.paths.epi_result_file_path = f"{output}/results/episode.csv"
        cfg.paths.run_result_file_path = f"{output}/results/run.csv"
        cfg.paths.end_result_file_path = f"{output}/results/end.csv"
        for agent in cfg.evaluation.agents.values():
            agent.planner.plan_config.llm.llm = {
                "_target_": "__main__.SeatLLM", "_partial_": True, "uid": agent.uid,
            }
    fix_config(cfg)
    cfg = setup_config(cfg, seed=int(params["seed"]))
    for setup in (remove_visual_sensors, register_sensors, register_actions, register_measures):
        setup(cfg)
    env = EnvironmentInterface(cfg, dataset=EnactToMDatasetV0(cfg.habitat.dataset), init_wg=False)
    env.reset_environment(episode_id=task.episode_id)
    apply_agent_spawns(env, row.get("agent_spawns", {}))
    consume = env.consume_agent_messages

    def receive(uid):
        messages = consume(uid)
        for msg in messages or []:
            _inbox.setdefault(int(uid), []).append({"from": str(msg["from"]), "text": str(msg["message"])})
        return messages

    env.consume_agent_messages = receive
    runner = BenchmarkRunner(cfg)
    runner.setup(env_interface=env, task=task, output_dir=output, save_video=False)
    try:
        if len(runner.planners) != task.num_agents or not all(
            isinstance(p.llm, SeatLLM) and p.llm.uid == uid for uid, p in runner.planners.items()
        ):
            raise RuntimeError("Native planner seat mapping failed")
        # The optional paid communication judge is outside this protocol.
        # The upstream runner catches judge failures and omits its optional metrics.
        with patch("enacttom.evaluation_comms.evaluate_communication",
                   side_effect=RuntimeError("Optional communication judge disabled")):
            result = runner.run(instruction=task_to_instruction(task, run_mode="standard"),
                                max_steps=cfg.habitat.environment.get("max_episode_steps", 20000),
                                max_turns=int(params["max_steps"]))
        evaluation = result["evaluation"]
        _write({"ok": True, "kind": "terminal", "turns": result["turns"],
                "functional_success": bool(evaluation["functional_success"]),
                "literal_tom_probe_score": evaluation.get("literal_tom_probe_score")})
    finally:
        runner.cleanup()


def main():
    global _wire
    _wire = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    try:
        root = Path(os.environ["ENACTTOM_REPO_ROOT"]).resolve()
        os.chdir(root)
        sys.path.insert(0, str(root))
        import habitat_sim
        _write({"ok": True, "ready": True, "habitat_sim": getattr(habitat_sim, "__version__", "unknown")})
        request = _read()
        if request["cmd"] != "reset":
            raise ValueError("Expected reset")
        with tempfile.TemporaryDirectory(prefix="socialexec_enact_") as output:
            _run(request["params"], root, output)
        return 0
    except Exception:
        _write({"ok": False, "error": traceback.format_exc()[-3000:]})
        return 1


if __name__ == "__main__":
    sys.exit(main())
