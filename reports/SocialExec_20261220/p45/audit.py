"""Use the P44 native-action and token checks, with the P45 reference and prompt pair."""
from reports.SocialExec_20261220.p44.audit import audit
from .run import ARMS, HERE, RUN, check, original, p, read, receipts, window


def main():
    m = read(RUN / "frozen_manifest.json")
    ref = original.RUN / "frozen_manifest.json"
    check(m["extra"]["p44_manifest_sha256"] == window.sha(ref), "P44 reference changed")
    check(m["extra"]["prompt_hashes"]["History"] == read(ref)["extra"]["prompt_hashes"]["TableHistory"],
          "baseline prompt drift")
    current, prior = [{r["request_id"] for r in p.read_jsonl(root / "requests.jsonl")}
                      for root in (RUN, original.RUN)]
    check(current.isdisjoint(prior) and len(current) == len(prior) == original.REQUESTS, "reused calls")
    audit(run_dir=RUN, here=HERE, arms=ARMS, receipts=receipts())


if __name__ == "__main__":
    main()
