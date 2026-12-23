"""Measure this process's memory and replay completed RHS histories using the frozen TomSup worker."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import time


def profile():
    if os.name != "nt":
        return {}
    # Query only the running probe, after loading NumPy, SciPy and the opponent.
    command = (
        f"$p=Get-Process -Id {os.getpid()}; "
        "@{private_bytes=$p.PrivateMemorySize64; threads=$p.Threads.Count; "
        "working_set=$p.WorkingSet64} | ConvertTo-Json -Compress"
    )
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


def replay(folder, new):
    games, n = set(), 0
    for line in (folder / "episodes.jsonl").read_bytes().splitlines():
        e = json.loads(line)
        if e.get("error") is not None or e.get("parse_failed"):
            continue
        game = e["record_key"]
        assert game not in games
        games.add(game)
        trace = json.loads((folder / e["trace"]).read_bytes())
        assert trace["record_key"] == game
        role = e["evaluated_seat"]
        other = "hider" if role == "seeker" else "seeker"
        session = new()
        session.reset(opponent_name=e["other_roles"], opp_agent_index=int(role == "seeker"), seed=e["env_seed"])
        rounds = [ev for ev in trace["events"] if ev["kind"] == "rhs_round"]
        assert len(rounds) == 50
        for event in rounds:
            result = session.step_round(event[role+"_action"])
            assert result["opp_choice"] == event[other+"_action"], (game, event["round"])
            for k in ("q_truth", "b_truth", "eval_payoff", "opp_payoff"):
                assert event[k] == result[k], (game, event["round"], k)
            n += 1
    return dict(games=len(games), rounds=n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    ap.add_argument("--runs", type=Path, nargs="*", default=[])
    args = ap.parse_args()
    begin = time.monotonic()
    module = runpy.run_path("src/socialrsi/adapters/benchmarks/rhs/tomsup_worker.py")
    assert module["ts"].__version__ == "1.4.1"
    result = {"load_s": round(time.monotonic() - begin, 2), "version": "1.4.1",
              "limits": {k: os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS")},
              **profile()}
    result["checked"] = {run.name: replay(run, module["_RHSSession"]) for run in args.runs}
    result["end"] = profile()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text+"\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
