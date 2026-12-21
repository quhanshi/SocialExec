"""Audit one observed automatic program without executing transcript code."""
from hashlib import sha256
from pathlib import Path

from reports.SocialExec_20261220.audit import check, csv_report
from reports.SocialExec_20261220.p23.audit import read
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_controls_p24"
DIGEST = "958d35d56a053163a31068b2aca71c1ae2f3fc23f39421d01321efca4d36981a"


def review():
    data = read(RUN / "frozen_manifest.json")
    rows = []
    for record in p.read_jsonl(RUN / "episodes.jsonl"):
        if record["arm_alias"] != "SocialExec":
            continue
        prefix = p.load_prefix(record["case"], ROOT / "runs", data["upstream"], prior_views=True)
        turns = read(RUN / record["trace"])["turns"]
        history = [(r["my_choice"], r["opponent_choice"]) for r in prefix.visible.view.extra_visible["history"]]
        observed = record["item_id"] == "rhs_s03"
        if observed:
            check("WSLS" not in str(p.SEATS["rhs"]().render_turn_prompt(prefix.visible, "seeker")), "prompt")
            create = turns[1]["audit"]["bash_audit"][-1]
            replay = turns[2]["audit"]["bash_audit"][0]
            source = create["command"].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0] + "\n"
            check(sha256(source.encode()).hexdigest() == DIGEST == create["changed"]["auto.py"], "saved version")
            check(create["armed_sha256"] == DIGEST == replay["armed_sha256"], "automatic version")
            check(replay["scheduled_check"] and replay["command"] == "python auto.py", "not automatic")
            check(not any("auto.py" in e["changed"] for e in turns[0]["audit"]["bash_audit"]), "old program")
            (HERE / "observed_program.txt").write_bytes(source.encode())
        else:
            check(not any(b.get("scheduled_check") for t in turns for b in t["audit"]["bash_audit"]), "unexpected replay")

        for t in turns:
            n = t["round_no"]
            check(len(history) == n - 1, "wrong historical horizon")
            o = t["outcome"]
            if n in (9, 10):
                # For binary choices, the recorded rule predicts the complement
                # of the seeker's last action for both previous outcomes.
                fit = sum(h != prev_me for (prev_me, _), (_, h) in zip(history, history[1:]))
                prediction = 1 - history[-1][0]
                if observed:
                    event = create if n == 9 else replay
                    check(event["exit_code"] == 0 and event["result_delivered"], "receipt")
                    check(event["stdout"].strip() ==
                          f"WSLS_fit={fit}/{n-2} pred_opp={prediction} action={prediction}", "prediction or fit")
                rows.append(dict(case=record["case"], turn=n,
                                 source=("manual" if n == 9 else "automatic") if observed else "offline_only",
                                 prior_hits=fit, prior_transitions=n - 2, previous_self=history[-1][0],
                                 predicted=prediction, revealed=o["opponent_choice"], submitted=o["choice"],
                                 hit=int(prediction == o["opponent_choice"]), model_calls=t["budget"]["model_calls"]))
            history.append((o["choice"], o["opponent_choice"]))
    check(len(rows) == 4, "two paired rounds required")
    csv_report(HERE / "witness.csv", rows)
    print("Verified current and prior script hashes, two delivered outputs, and independent backtest.")


if __name__ == "__main__":
    review()
