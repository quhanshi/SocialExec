"""Recover only previously recorded observations. No new action is generated or applied."""
import json
import zlib
from pathlib import Path
from ..v4_generality import audit
from .revise import ROOT,review,sha,dump,require

class Archive(audit.HLE):
    def view(self, cards, log):
        self.last = super().view(cards, log)
        return self.last


def records(stage,letter):
    folder=review.old.ROOT/stage
    return sorted(folder.glob(f"V*_table{letter}.json"))


def recover():
    dest=ROOT/"inputs"
    dest.mkdir(exist_ok=True,parents=True)
    n=0
    with Archive(Path(".cache/v4-generality-20261227")) as engine:
        for stage in ("pure","brief"):
            for letter in ("A","B","C"):
                snapshots=[]
                files=records(stage,letter)
                require(len(files)==12,"expected twelve recordings per policy")
                for file in files:
                    rec=json.loads(file.read_bytes())
                    history=[]
                    group=[]
                    for state,t in audit.frames(rec,engine):
                        obs=audit.public(engine.last,rec["seat"],t["turn"])
                        require(sha(dump(obs))==t["observation_sha256"] and obs["state"]==state,"input drift")
                        events=obs["history"]
                        require(events[:len(history)]==history and state["round"]==len(group)+1,"bad prefix")
                        group.append([state,events[len(history):]])
                        history=events
                    require(len(group)==len(rec["turns"]),"missing step")
                    snapshots.append(group)
                payload=dump(snapshots).encode()
                out=dest/f"{stage}_{letter}.z"
                if out.exists():
                    require(zlib.decompress(out.read_bytes())==payload,"mismatch")
                else:
                    out.write_bytes(zlib.compress(payload,4))
                count=sum(map(len,snapshots))
                n+=count
                print(stage,letter,len(files),count,sha(payload)[:12],flush=True)
    require(n==2614,"sample drift")

if __name__=="__main__":
    recover()
