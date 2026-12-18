"""Finish a single interrupted game using the original batch baseline and at most $1 of additional balance drop."""
from argparse import ArgumentParser
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import avalon_follow as follow
from avalon_follow import run
from measure_social import check, read


def main():
    parser = ArgumentParser()
    parser.add_argument("--stop-at", required=True, type=datetime.fromisoformat)
    stop = parser.parse_args().stop_at
    folder = follow.DIRECTORY
    tasks, pairs = follow.design()
    done = {r["record_key"] for r in read(folder/"episodes.jsonl") if not r.get("error")}
    missing = [t.record_key for t in tasks if t.record_key not in done]
    if not missing:
        print("No missing games")
        return
    check(missing == ["avalon_av_holdout_003_r10_A"], "Unexpected recovery list")
    image = run.image_id("socialexec-ci:py312")
    old = json.loads((folder/"balance.json").read_bytes())
    check(old["unit"] == "USD" and stop.tzinfo is not None and datetime.now().timestamp() < stop.timestamp(),
          "Wrong billing unit or deadline")
    default, creds = run.hb.resolve_role_credentials(run.MODEL, run.ROOT)
    provider = run.hb.load_billing(run.ROOT, default, evaluated_credentials=[creds])
    initial = Decimal(old["initial"])
    available = provider.read().remaining
    check(available > 0, "No active balance")
    limit = min(initial, initial - available + Decimal("1"))
    check(limit > 0 and limit > Decimal(old["drawdown"]), "New budget unavailable")

    def play(t, scheduler):
        check(t.record_key in missing, "Unplanned game")
        with run.ToolChat(creds) as chat:
            def timed(*args, **kwargs):
                if datetime.now().timestamp() >= stop.timestamp():
                    raise run.BudgetStop("stop_at")
                return chat(*args, **kwargs)
            r, tr = run.play(t, timed, scheduler.docker_semaphore, image, {})
            r["trace"] = f"transcripts/{t.record_key}.json"
            run.save_snapshot(folder/r["trace"], tr)
            return r

    result = run.hb.execute_batch(tasks=tasks, run_dir=folder, frozen=follow.manifest(tasks,pairs,image),
                                  prepare=lambda _:None, worker=play, prices=run.hb.load_prices(run.ROOT),
                                  billing_provider=provider, max_balance_drop=limit,
                                  initial_concurrency=1, max_concurrency=1, docker_concurrency=1,
                                  show_progress=False, secrets=(default.api_key,creds.api_key))
    print({k:result[k] for k in ("state","stop_reason","completed_now","pending")})
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
