"""CT initial action comparison. Separate $3 follow-up with the same pinned account."""
import argparse
from contextlib import closing
from pathlib import Path
import json
import time

from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_main import action_comparison, author, batch, native
from socialrsi.runtime.billing import _TemporaryBalanceFailure
from ..shadow import runner
from ..disagreement.meter import Followup

ROOT = Path("runs/socialexec_ct_compare_20261228")
HERE = Path(__file__).resolve().parent
BASE = native.OUT
require,save,dump,sha = native.require,native.save,native.dump,native.sha
ARMS = ("hint","computed","ordinary")


class Meter(runner.StudyMeter):
    site = ROOT/"paid"
    groups = ("evaluator",*ARMS,"repeat","tool")
    protocol = "ct-visible-action-comparison-1"
    ceiling_usd = 3

    def __init__(self,db,route):
        super().__init__(db,route)
        # Leave the response deadline above the slowest observed completion.
        import httpx
        self.client.timeout = httpx.Timeout(720,connect=20)

    def refresh(self):
        # Retry a transient read of the balance only. Never retry a paid
        # completion or allow a new dispatch with a missing balance.
        for delay in (2,5,None):
            try:
                return super().refresh()
            except _TemporaryBalanceFailure:
                if delay is None:
                    raise
                time.sleep(delay)

    @staticmethod
    def bind_account(db):
        acct = runner.bind(db)
        with closing(ledger.open_db(Followup.site,True)) as prior:
            require(runner.pinned(prior,"closed") and runner.pinned(prior,"account")==ledger.binding(acct),
                    "the previous experiment must be sealed on the same account")
        return acct


def load(path):
    return json.loads(path.read_bytes())


def client(live):
    return runner.client(live,Meter)


def generate(live,attempt):
    files = batch.selected("ct")
    data = {**author.docs("ct"),"rules.py":files["rules.py"]}
    if attempt:
        data["previous_attempt"] = load(ROOT/f"issue{attempt-1}.json")
    msg = author.messages(action_comparison.AUTHOR,data)
    with client(live) as ask:
        raw = ask("evaluator/ct",attempt,msg)
    result = action_comparison.extend(files,raw)
    for name,text in result.items():
        save(ROOT/f"workspace{attempt}"/name,text)
    if not live:
        save(HERE/f"generated_method_{attempt}.txt",result["rules.py"][len(files["rules.py"]):])
    print("program",sha(dump(result)),"method added",len(result["rules.py"])-len(files["rules.py"]))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("author","verify","settle","close","recover"))
    p.add_argument("--attempt",type=int,choices=range(3),default=0)
    args = p.parse_args()
    if args.task in ("author","verify"):
        generate(args.task=="author",args.attempt)
    else:
        runner.account(args.task,Meter)


if __name__=="__main__":
    main()
