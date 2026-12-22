"""Inspect the preflight inputs without using a gateway or running the guest scripts."""
from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p47.select import rows
from socialrsi.agents.social_tom.methods import _estimate_messages_tokens
from socialrsi.workspace.reference import render
from .run import GAMES, HERE, LIMITS, SD, base, check, folder, p, read, sha, sources


def inspect(game):
    root = folder(game)
    m = read(root/"preview_manifest.json")
    first = read(root/"openings.json")
    old = read(base.folder(game)/"frozen_manifest.json")
    cases = read(HERE/"selection.json")[game]
    check(cases==m["extra"]["selection"] and m["extra"]["limits"] == LIMITS[game], "changed plan")
    check(all(m[k]==old[k] for k in ("model","effort","docker_image_id","transport_streaming","budget",
                                      "upstream","domain_tools")), "historical settings")
    check(len(first)==len(m["tasks"])==len(cases)*2 and
          m["extra"]["opening_hashes"]=={k:p._digest(v) for k,v in first.items()}, "opening hashes")
    n = sources(root, m)
    historic = rows(base.HERE/"turns.csv")
    costs = rows(HERE.parent/"reference/prompts.csv")
    for spec in cases:
        pair = spec["pair"]
        group = [r for r in m["tasks"] if r["pair"]==pair]
        check([r["revision"] for r in group] == [spec["first_revision"], 25-spec["first_revision"]], "order")
        a, b = sorted(group,key=lambda r:r["revision"])
        check({k:v for k,v in a.items() if k not in ("revision","record_key")} ==
              {k:v for k,v in b.items() if k not in ("revision","record_key")}, "different scenario")
        x, y = first[a["record_key"]], first[b["record_key"]]
        check(x["user"]==y["user"] and x["tools"]==y["tools"] and x["system"]!=y["system"], "pairing")
        guide = render(game,domain=spec["arm"]==SD)
        check(y["system"].count(guide)==1 and y["system"].endswith(guide) and
              "Private workspace reference" not in x["system"] + y["user"], "wrong guide")
        check(("w.offers" in guide) == (game=="ct" and spec["arm"]==SD)
              and ("## RHS" in guide) == (game=="rhs") and ("## CT" in guide)==(game=="ct")
              and ("domain" in guide) == (spec["arm"]==SD), "scope")
        def match(records):
            r, = [v for v in records if v["game"]==game and int(v["slot"])==spec["p55_slot"]
                  and int(v["turn"])==spec["decision"]]
            return r
        orig = match(historic)
        cost = match(costs)
        extra = _estimate_messages_tokens(y["system"],[]) - _estimate_messages_tokens(x["system"],[])
        check(p._digest(x)==spec["opening"]==orig["opening_sha256"] and
              spec["visible"]==orig["visible_sha256"] and cost["arm"]==spec["arm"] and
              int(cost["r12_inspect_calls"])==spec["r12_inspections"] and
              extra==int(cost["estimated_extra_first"]) and int(cost["guide_chars"])==len(guide),
              "P55 matching")
        yield dict(game=game,pair=pair,case=spec["case"],decision=spec["decision"],arm=spec["arm"],
                   first_revision=spec["first_revision"],p55_inspections=spec["r12_inspections"],
                   p55_requests=int(cost["workspace_requests"]),guide_chars=len(guide),
                   added_system_chars=len(y["system"])-len(x["system"]),estimated_extra_first=extra,
                   estimated_extra_if_same_calls=int(cost["estimated_extra_input"]),
                   user_sha256=p._digest(x["user"]),tools_sha256=p._digest(x["tools"]),
                   r12_sha256=p._digest(x),r13_sha256=p._digest(y),source_files=n,
                   preview_manifest_sha256=sha(root/"preview_manifest.json"))


def main():
    report = [r for game in GAMES for r in inspect(game)]
    check(len(report)==6 and sum(bool(r["p55_inspections"]) for r in report)==3, "sample mix")
    csv_report(HERE/"preflight.csv",report)
    for key in ("p55_inspections","p55_requests","estimated_extra_first","estimated_extra_if_same_calls"):
        print(key,sum(r[key] for r in report))


if __name__ == "__main__":
    main()
