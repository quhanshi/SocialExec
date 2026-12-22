"""P54. Rerender ordinary Bash receipts locally. No gateway, Docker or model code."""
from socialrsi.workspace import branches, unified
from socialrsi.workspace.paths import digest
from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p53 import continuation
from .run import HERE, check, p, prior, read, sha


def ordinary(entry):
    """Return the exact r12 output and the same command with the size option removed."""
    if "preview_notice" not in entry or entry.get("forecast") or entry.get("trial_forecast"):
        return None
    def render(e):
        return unified.receipt(e, entry["preview_notice"], compact=entry["preview_compact"])
    clone = dict(entry)
    actual = render(clone)
    check(clone["preview_limit"] == entry["preview_limit"] and
          clone["preview_clipped"] == entry["preview_clipped"] and
          len(actual) == entry["receipt_chars"] and digest(actual.encode()) == entry["receipt_sha256"],
          "r12 receipt mismatch")
    clone.pop("preview_chars")
    default = render(clone)
    check(entry.get("preview_chars") is not None or default == actual, "unexpected override")
    return actual, default, clone["preview_clipped"]


def p53_output(e, limit):
    if e.get("comparison"):
        return branches.preview(e["comparison"]), bool(e["preview_clipped"])
    check(not e.get("forecast") and not e.get("trial_event") and not e["deleted"]
          and set(e["changed"]) <= {"auto.py","compare.py"} and not e.get("scheduled_check")
          and not e["warning"] and e["result_delivered"] and not e["truncated"], "unknown r11 output")
    notice = "auto.py paused. Test with python auto.py." if "auto.py" in e["changed"] else ""
    if e.get("comparison_error"):
        notice = "Comparison rejected. " + e["comparison_error"]
        if e["comparison_paused"]:
            notice += " Paused. Repair via python -m w compare."
    row = dict(e, preview_chars=limit)
    msg = unified.receipt(row, notice, compact=not e.get("final_tool_preview"))
    if limit is None:
        check(e["preview_clipped"] == row["preview_clipped"], "r11 truncation drift")
    return msg, row["preview_clipped"]


def replay():
    """Seven actual stdout events from six P53 decisions. Exclude the interrupted pair."""
    target = compact([[1,0,1,0,1],595,2,0])
    def contains(text):
        return target in "".join(text.split())
    idx = {int(e["slot"]):e for e in rows(prior.HERE/"decisions.csv") if e["included"]=="1"}
    calls = []
    for folder in (prior.STUDY,continuation.FOLDER):
        for episode in p.read_jsonl(folder/"episodes.jsonl"):
            slot = episode["p53"]["slot"]
            if slot not in idx:
                continue
            path = folder/episode["trace"]
            check(sha(path)==idx[slot]["trace_sha256"],"P53 input trace")
            turn,=read(path)["turns"]
            for entry in turn["audit"]["bash_audit"]:
                calls.append((slot,entry))
    check(len(calls)==30 and sum(contains(e["stdout"]) for _,e in calls)==7,"P53 coverage")
    detail,totals = [],[]
    for label,n in (("default",None),("mentions_offers",2400),("all_2400",2400),
                    ("all_3200",3200),("all_4096",4096)):
        group = []
        for slot,entry in calls:
            limit = n if label!="mentions_offers" or "w.offers" in entry["command"] else None
            msg, clipped = p53_output(entry,limit)
            printed = contains(entry["stdout"])
            group.append(dict(mode=label,slot=slot,call=entry["call"],preview_chars=limit,chars=len(msg),
                              clipped=int(clipped),printed=int(printed),retained=int(printed and contains(msg))))
        detail.extend(group)
        total = sum(r["chars"] for r in group)
        totals.append(dict(mode=label,calls=len(group),overrides=sum(r["preview_chars"] is not None for r in group),
                           chars=total,change_pct=100*(total/totals[0]["chars"]-1) if totals else 0,
                           clipped=sum(r["clipped"] for r in group),retained=sum(r["retained"] for r in group),
                           decisions_with_row=len({r["slot"] for r in group if r["retained"]})))
    check(totals[0]["chars"]==22574 and totals[0]["clipped"]==17 and totals[0]["retained"]==0,
          "r11 replay mismatch")
    csv_report(HERE/"p54_calls.csv",detail)
    csv_report(HERE/"p54_replay.csv",totals)
    return totals


if __name__=="__main__":
    print([(x["mode"],x["clipped"],x["retained"]) for x in replay()])
