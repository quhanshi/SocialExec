"""Use only the uncommitted remainder of the original shadow study. Its journal stays read-only."""
import argparse
from contextlib import closing

from socialrsi.experiments.socialexec_loop import gateway, ledger
from ..shadow import runner
from ..shadow.inputs import require
from .experiment import ROOT


class Followup(runner.StudyMeter):
    site = ROOT/"paid"
    groups = ("observed","replay","review")
    protocol = "rhs-disagreement-1"
    ceiling_usd = .21

    @classmethod
    def bind_account(cls,db):
        acct = runner.bind(db)
        with closing(ledger.open_db(runner.SITE,True)) as prev:
            require(runner.pinned(prev,"closed") and runner.pinned(prev,"account")==ledger.binding(acct),
                    "expected same sealed account")
            prior = prev.execute("SELECT sum(reserved) FROM req").fetchone()[0]
            require(prior>=gateway.nano(runner.pinned(prev,"provider_delta")["usd"]),"check previous holds")
            require(prior+gateway.nano(cls.ceiling_usd)<=gateway.nano(runner.CAP),"combined budget exhausted")
            ledger.pin(db,"prior_reserved",prior)
        return acct


def client(live):
    return runner.client(live,Followup)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task",choices=("settle","close","recover"))
    runner.account(parser.parse_args().task,Followup)
