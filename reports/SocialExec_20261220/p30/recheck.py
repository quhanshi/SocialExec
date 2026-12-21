"""Three guided RHS replay checks after correcting the field and primary-function hints."""
from . import run as base

RUN = base.ROOT/"runs/prefix/socialexec_review_p30_recheck"
HERE = base.HERE/"recheck"
LIMITS = dict(max_tokens=90000, max_balance_drop="0.14")


def plan():
    tasks,original = base.plan()
    subset = [t for t in tasks if t.item_id in {"s03","s04","s05"}]
    m = base.p.frozen_with_transport(base.p.rhs.build_manifest(subset))
    m.update(experiment_id="workspace/review_p30_recheck",protocol_version="p30_two_turn")
    m["hashes"].update(original["hashes"])
    for f in (base.HERE/"recheck.py",HERE/"PLAN.md"):
        m["hashes"][f.relative_to(base.ROOT).as_posix()]=base.sha256_file(f)
    m["extra"].update(cases={t.item_id:original["extra"]["cases"][t.item_id] for t in subset},
                      openings={},limits=LIMITS)
    # Check the exact same task inputs. Only the workspace implementation and its guidance change.
    prior = base.read(base.RUN/"frozen_manifest.json")
    for t in subset:
        base.check(m["extra"]["cases"][t.item_id]==prior["extra"]["cases"][t.item_id],"case drift")
        _,first=base.play(t,m,{},lambda *a,**kw:base.prev.fake(0))
        base.check("opponent_choice" in first["system"] and base.GUIDE in first["system"],"guest hint")
        m["extra"]["openings"][t.item_id]={t.arm:base.p._digest(first)}
    return subset,m


def main():
    parser=base.argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    tasks,m=plan()
    preview=RUN/"preview_manifest.json"
    if not args.live:
        base.check(not (RUN/"frozen_manifest.json").exists(),"already frozen")
        base.p.save_snapshot(preview,m)
        print("Three unchanged public histories. No model calls.")
        return
    base.check(m==base.read(preview),"preflight drift")
    if (RUN/"episodes.jsonl").exists() and {r["record_key"] for r in base.p.read_jsonl(RUN/"episodes.jsonl")}==set(m["keys"]):
        print("Already complete.")
        return
    creds,profiles=base.p.load_gateway_credentials_checked(tasks)
    profile,=profiles
    billing=base.p.load_billing(base.ROOT,creds,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with base.p.ToolChat(profile) as chat:
            out=base.play(t,m,{},chat,scheduler.docker_semaphore,live=True,output_dir=RUN)[0]
        print(out["trace"],flush=True)
        return out
    status=base.p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
                prices=base.p.load_prices(base.ROOT),billing_provider=billing,initial_concurrency=3,max_concurrency=3,
                docker_concurrency=2,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
