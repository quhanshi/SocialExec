"""Local controls for the P68 memory diagnostic. Never call the model."""
from contextlib import closing
import csv

from reports.SocialExec_20261220.p68 import memory_analysis as analysis, memory_replay as replay, plan


def test_guest_controls():
    task = next(t for t in plan.schedule()[:plan.PILOT] if t.arm_alias == "CodeActMemory")
    image = plan.p67.read(plan.P67 / "local_lock.json")["images"]["guest"]
    with closing(replay.new_agent(task, image)) as agent:
        setup = "import math\nprior = obs['v']\ndef helper(): return prior + obs['v']"
        out = replay.run_block(agent, setup, {"v": 3}, 1)
        assert out["ok"]
        probe = ("print(obs['v'], helper() if 'helper' in globals() else -1, "
                 "'prior' in globals(), 'math' in globals())")
        kept = replay.run_block(agent, probe, {"v": 8}, 2)
        assert kept["stdout"].strip() == "8 11 True True"
        replay.clear_data(agent, {"math"})
        cleared = replay.run_block(agent, probe, {"v": 8}, 2)
        assert cleared["stdout"].strip() == "8 -1 False True"
        agent.close()
        fresh = replay.run_block(agent, probe, {"v": 8}, 2)
        assert fresh["stdout"].strip() == "8 -1 False False"


def test_constant_move_does_not_count_dynamic_inputs():
    action = {"action": 1}
    assert analysis.constant_move("submit({'action': 1})", action)
    assert analysis.constant_move("a = 1\nprint(a)\nsubmit({'action': a})", action)
    assert not analysis.constant_move("submit({'action': prior})", action)
    assert not analysis.constant_move("a = obs['value']\nsubmit({'action': a})", action)
    assert not analysis.constant_move("submit({'action': 0})", action)
    assert not analysis.constant_move("a = 1\na += 1\nsubmit({'action': a})", action)


def test_compare_and_tracebacks():
    x = dict(stdout="1", stderr="", ok=True, timed_out=False, move={"action": 0})
    assert replay.compare(x, dict(x, stdout="2"), False) == ("stdout", False)
    assert replay.compare(x, dict(x, move=None), False) == ("move", True)
    assert replay.compare(x, dict(x, stdout="2"), True) == ("stdout", True)
    a = 'File "<codeact>", line 3, in <module>\nKeyError: x'
    assert replay.reset_line_offset(a, a.replace("line 3", "line 5"))
    assert not replay.reset_line_offset(a, a.replace("line 3", "line 5").replace("KeyError", "NameError"))


def test_cluster_reference_and_earliest_split():
    assert analysis.first_split([1, 2], [1, 2]) is None
    assert analysis.first_split([1, 2], [1, 3, 4]) == 2
    assert analysis.sign_flip([50, 50, 48, 101, 0]) == (4, 32)
    assert analysis.sign_flip([46, 50, -1, 50, 0]) == (8, 32)


def test_saved_memory_rows():
    with (plan.HERE / "memory_episodes.csv").open(encoding="utf-8") as f:
        saved = list(csv.DictReader(f))
    data = sorted(analysis.samples(), key=lambda r: (r["game"], r["item"], r["seat"]))
    assert saved == [{k: str(v) if v is not None else "" for k, v in r.items()} for r in data]
    assert len(saved) == 15 and sum(r["blocks"] for r in data) == 119
    ct = [r for r in data if r["game"] == "ct"]
    assert sum(r["via_submit"] for r in ct) == sum(r["fixed_submit"] for r in ct) == 10
    assert all(r["first_diff_codeact"] == 1 for r in ct if r["delta_codeact"] != 0)
    assert all(r["drop_data_changed_blocks"] == r["reset_changed_blocks"] == 0 for r in ct)
    with (plan.HERE / "memory_blocks.csv").open(encoding="utf-8") as f:
        blocks = list(csv.DictReader(f))
    assert sum(int(r["missing_prior_import"]) for r in blocks) == 1
    assert sum(int(r["line_number_only"]) for r in blocks) == 14
    regular = [r for r in blocks if r["submitted"] == "1" and r["unseeded_coin"] == "0"]
    assert len(regular) == 71 and all("move" not in r["drop_data_vs_keep"] for r in regular)
