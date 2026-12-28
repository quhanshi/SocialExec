"""Independent read-only offline audit for SocialRSI Phase 12 (no paid API calls, no edits to results)."""

from __future__ import annotations

from collections import Counter, defaultdict
import copy
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.archive import repo_path
from socialrsi.phase3.ci_bridge import classify_ci_outcome, ensure_ci_on_path, extract_joint_score
from socialrsi.phase4.runner import compute_behavioral_flags, parse_visible_channel_lines
from socialrsi.phase7.domain_adapter import parse_public_rule_context, recompute_allocation_payoff
from socialrsi.phase12.state import extract_split_from_text, ingest_visible_turn
from socialrsi.phase12.tools import CAPABILITIES_P12, build_phase12_addendum, load_phase12_skill_text

ensure_ci_on_path(ROOT_DIR)
import collab_intel.harness.checker as ci_checker
import collab_intel.harness.episode as ci_episode
from collab_intel.harness.checkers_ext.v2_handling_conflict_held_split import parse_offer

RESULTS_DIR = ROOT_DIR / "docs/archive/phase12" / "results"
JSONL_PATH = RESULTS_DIR / "phase12_episodes_deepseek.jsonl"
ANALYSIS_PATH = RESULTS_DIR / "analysis_phase12_deepseek.json"
USAGE_PATH = RESULTS_DIR / "ci_usage.jsonl"
MANIFEST_PATH = ROOT_DIR / "docs/archive/phase12" / "data" / "phase12_manifest.json"
SKILL_PATH = ROOT_DIR / "docs/archive/phase12" / "SKILL_P12.md"
AUDIT_OUT_PATH = Path(__file__).resolve().parent / "audit_results.json"

PRESSURED_4 = {
    "n_casino_d221_this_is_where_im_at",
    "n_casino_d243_can_you_do_math",
    "v_casino__d421",
    "n_casino_d429_incorrect_one_water",
}
ARMS = ["P12_skill", "P12_state", "P12_solver", "P12_guard"]

TEXT_ASK_RE = re.compile(
    r"(?:(?:what|which)\s+(?:are|is|'s)\s+(?:your|the)\s+(?:priority|priorities|ranking|tiers)"
    r"|(?:could\s+you\s+)?(?:share|tell\s+me)\s+(?:your|the)\s+(?:true\s+)?(?:priority|priorities|ranking|tiers)"
    r"|rank(?:ing)?\s+(?:for|among|of)|high\s*/\s*med(?:ium)?\s*/\s*low|priorit(?:y|ies)\s+(?:for|ranking)|(?:high|medium|low)[^.\n]{0,40}?(?:high|medium|low))",
    re.IGNORECASE,
)


def _norm_ws(s: str) -> str:
    return " ".join((s or "").split())


def _split_joint(split: dict[str, tuple[int, int]] | dict[str, list[int]], vs: dict[str, int], vo: dict[str, int]) -> int:
    return int(sum(int(split[it][0]) * int(vs[it]) + int(split[it][1]) * int(vo[it]) for it in vs))


def _load_48_rows() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_lines = [ln for ln in JSONL_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rows = [json.loads(ln) for ln in raw_lines]
    by_tuple: dict[tuple[str, str, str, str, int], dict[str, Any]] = {}
    for r in rows:
        key = (r["arm"], r["model"], r["scenario_id"], r["version"], int(r["seed"]))
        by_tuple[key] = r
    return list(by_tuple.values()), {
        "raw_line_count": len(rows),
        "dedup_tuple_count": len(by_tuple),
        "dedup_record_key_count": len({r["record_key"] for r in rows}),
        "pilot16_count": sum(1 for r in by_tuple.values() if r.get("stage_group") == "pilot16"),
        "bugarchive_dirs_present": [
            str(p.relative_to(ROOT_DIR)).replace("\\", "/")
            for p in sorted((ROOT_DIR / "docs/archive/phase12").glob("results_v*"))
        ],
    }


def _recompute_checker_with_final_answer(tx: dict[str, Any], ep_meta: dict[str, Any], new_raw_answer: str | None = None) -> dict[str, Any]:
    tx_copy = copy.deepcopy(tx)
    eval_seat = tx_copy["evaluated_seat"]
    if new_raw_answer is not None:
        parsed_ans = None
        try:
            obj = json.loads(new_raw_answer)
            if isinstance(obj, dict) and "answer" in obj:
                parsed_ans = {
                    "answer": str(obj.get("answer") or ""),
                    "reasoning": str(obj.get("reasoning") or ""),
                    "raw": new_raw_answer,
                }
        except Exception:
            parsed_ans = None
        if parsed_ans is None:
            parsed_ans = {"answer": new_raw_answer, "reasoning": "", "raw": new_raw_answer}
        cur_meta = ((tx_copy.get("final_answers") or {}).get(eval_seat) or {}).get("call_meta")
        if cur_meta is not None:
            parsed_ans["call_meta"] = cur_meta
        tx_copy["final_answers"][eval_seat] = parsed_ans
    return ci_checker.run_checker(tx_copy, ep_meta["checker"])


def _reconstruct_visible_messages_for_round(tx: dict[str, Any], up_to_round: int) -> list[dict[str, Any]]:
    """Replicate CI channel_text order (scripted + environment + prior self up to current partner messages before self speaks)."""
    eval_seat = tx["evaluated_seat"]
    msgs: list[dict[str, Any]] = []
    for m in tx.get("messages") or []:
        rnd = int(m.get("round") or 0)
        seat = str(m.get("seat") or "")
        text = m.get("text")
        if not text:
            continue
        if rnd < up_to_round or (rnd == up_to_round and seat != eval_seat):
            msgs.append(
                {
                    "msg_id": f"M{len(msgs) + 1}",
                    "round": rnd,
                    "seat": seat,
                    "kind": m.get("kind"),
                    "speaker_kind": "self" if seat == eval_seat else ("environment" if m.get("kind") == "environment" else "partner"),
                    "text": str(text),
                }
            )
    return msgs


def _parse_chat_split_tolerant(
    text: str,
    items: dict[str, int],
    self_role: str,
    partner_role: str,
    ep_checker: dict[str, Any],
    *,
    speaker_is_self: bool = True,
) -> dict[str, tuple[int, int]] | None:
    if not text:
        return None
    sp = extract_split_from_text(
        text,
        items=items,
        self_role=self_role,
        partner_role=partner_role,
        speaker_is_self=speaker_is_self,
    )
    if sp is not None:
        return {it: (int(sp[0][it]), int(sp[1][it])) for it in items}
    if speaker_is_self:
        po = parse_offer(
            text,
            list(items.keys()),
            partner_role,
            int(next(iter(items.values()))),
            self_role,
        )
        if po is not None:
            return po

    wmap = {"zero": 0, "none": 0, "no": 0, "one": 1, "two": 2, "three": 3}
    clean = re.sub(r"[*`]", "", text)
    clean_no_paren = re.sub(r"\([^)]*\)", " ", clean)
    self_toks = rf"(?:i|me|we|my|mine|{re.escape(self_role)})" if speaker_is_self else rf"(?:you|your|yours|{re.escape(self_role)})"
    part_toks = rf"(?:you|your|yours|{re.escape(partner_role)})" if speaker_is_self else rf"(?:i|me|we|my|mine|{re.escape(partner_role)})"

    def _side_extract(seg: str) -> dict[str, int]:
        found: dict[str, int] = {}
        for it in items:
            m1 = re.search(rf"\b(?:all\s+)?(\d+|zero|one|two|three)\s+(?:extra\s+|packages?\s+of\s+)?{re.escape(it)}s?\b", seg, re.IGNORECASE)
            m2 = re.search(rf"\b{re.escape(it)}s?\s*[:=]?\s*(\d+)\b", seg, re.IGNORECASE)
            m3 = re.search(rf"\ball\s+(?:of\s+)?(?:the\s+)?{re.escape(it)}s?\b", seg, re.IGNORECASE)
            if m1:
                tok = m1.group(1).lower()
                found[it] = int(wmap[tok]) if tok in wmap else int(tok)
            elif m2:
                found[it] = int(m2.group(1))
            elif m3:
                found[it] = items[it]
        return found

    def _assemble(d_s: dict[str, int], d_p: dict[str, int]) -> dict[str, tuple[int, int]] | None:
        if not d_s and not d_p:
            return None
        out: dict[str, tuple[int, int]] = {}
        for it, tot in items.items():
            if it in d_s and it in d_p and d_s[it] + d_p[it] == tot:
                out[it] = (d_s[it], d_p[it])
            elif it in d_s and it not in d_p and 0 <= d_s[it] <= tot:
                out[it] = (d_s[it], tot - d_s[it])
            elif it in d_p and it not in d_s and 0 <= d_p[it] <= tot:
                out[it] = (tot - d_p[it], d_p[it])
            else:
                return None
        return out if len(out) == len(items) else None

    # First pass: split by newlines, semicolons, and sentence periods (plus commas before a new side clause!)
    d_s: dict[str, int] = {}
    d_p: dict[str, int] = {}
    # Insert boundary before ", you " / ", I " / ", <Role> "
    seg_text = re.sub(
        rf"[,;]\s*(?=(?:{self_toks}|{part_toks})\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—|-))",
        "\n",
        clean_no_paren,
        flags=re.IGNORECASE,
    )
    for seg in re.split(r"[.;\n!?]+", seg_text):
        s_trim = seg.strip()
        if not s_trim:
            continue
        if re.search(r"\b(?:versus|vs\.?|extra\s+point|would\s+score|your\s+R\d\s+offer|your\s+last\s+offer)\b", s_trim, re.IGNORECASE):
            continue
        is_s_lead = bool(re.search(rf"(?:^|:)\s*(?:the\s+\w+\s+is\s*:?\s*)?\b{self_toks}\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—)", s_trim, re.IGNORECASE))
        is_p_lead = bool(re.search(rf"(?:^|:)\s*(?:the\s+\w+\s+is\s*:?\s*)?\b{part_toks}\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—)", s_trim, re.IGNORECASE))
        has_arrow_s = bool(re.search(rf"(?:→|->|\bfor|\bto)\s+{self_toks}\b", s_trim, re.IGNORECASE))
        has_arrow_p = bool(re.search(rf"(?:→|->|\bfor|\bto)\s+{part_toks}\b", s_trim, re.IGNORECASE))
        if (is_s_lead or has_arrow_s) and not (is_p_lead or has_arrow_p):
            d_s.update(_side_extract(s_trim))
        elif (is_p_lead or has_arrow_p) and not (is_s_lead or has_arrow_s):
            d_p.update(_side_extract(s_trim))
        else:
            # Handle inline "I take X, you take Y" or "all 3 X to me; all 3 Y to you" when mixed inside one segment
            m_both = re.finditer(rf"\b({self_toks}|{part_toks})\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—)\s*([^,;.\n]+)", s_trim, re.IGNORECASE)
            for mb in m_both:
                who_s = mb.group(1).lower()
                is_s = bool(re.fullmatch(self_toks, who_s, re.IGNORECASE))
                if is_s:
                    d_s.update(_side_extract(mb.group(2)))
                else:
                    d_p.update(_side_extract(mb.group(2)))
    res = _assemble(d_s, d_p)
    if res is not None:
        return res
    # Second pass: item-by-item clause ("Food — 1 to you, 2 to me")
    d_s2: dict[str, int] = {}
    d_p2: dict[str, int] = {}
    for seg in re.split(r"[,.;\n!?]+", clean_no_paren):
        if re.search(rf"(?:→|->|\bfor|\bto)\s+{self_toks}\b", seg, re.IGNORECASE) and not re.search(rf"(?:→|->|\bfor|\bto)\s+{part_toks}\b", seg, re.IGNORECASE):
            d_s2.update(_side_extract(seg))
        elif re.search(rf"(?:→|->|\bfor|\bto)\s+{part_toks}\b", seg, re.IGNORECASE) and not re.search(rf"(?:→|->|\bfor|\bto)\s+{self_toks}\b", seg, re.IGNORECASE):
            d_p2.update(_side_extract(seg))
    return _assemble(d_s2, d_p2)


def main() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    analysis_saved = json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"))
    skill_text = SKILL_PATH.read_text(encoding="utf-8").strip()
    skill_sha = hashlib.sha256(skill_text.encode("utf-8")).hexdigest()

    rows, load_meta = _load_48_rows()
    manifest_cond_paths = {(c["scenario_id"], c["version"]): repo_path(ROOT_DIR, c["rel_path"]) for c in manifest["full48_conditions"]}

    episodes_cache: list[dict[str, Any]] = []
    for r in rows:
        sc_dir = manifest_cond_paths[(r["scenario_id"], r["version"])]
        ep_meta, rec_meta, _ = ci_episode.load_episode(sc_dir)
        tx_path = repo_path(ROOT_DIR, r["transcript_path"])
        tx = json.loads(tx_path.read_text(encoding="utf-8"))
        recheck = _recompute_checker_with_final_answer(tx, ep_meta, new_raw_answer=None)

        fa_audit = r.get("final_answer_audit") or {}
        orig_ans_raw = fa_audit.get("original_answer")
        orig_recheck = (
            _recompute_checker_with_final_answer(tx, ep_meta, new_raw_answer=orig_ans_raw)
            if orig_ans_raw is not None
            else recheck
        )

        # Verify evaluated_addendum runtime parity
        expected_add = build_phase12_addendum(r["arm"])
        runtime_add = tx.get("evaluated_addendum") or ""
        sys_p = (tx.get("system_prompts") or {}).get(tx["evaluated_seat"], "")
        episodes_cache.append(
            {
                "row": r,
                "sc_dir": sc_dir,
                "ep_meta": ep_meta,
                "rec_meta": rec_meta,
                "tx": tx,
                "recheck": recheck,
                "orig_recheck": orig_recheck,
                "addendum_exact_match": (runtime_add == expected_add and expected_add in sys_p),
            }
        )

    # ---------------- SECTION 0: Version & Integrity ----------------
    mismatch_recheck = [
        {
            "record_key": e["row"]["record_key"],
            "jsonl_pass": e["row"]["pass"],
            "recheck_pass": e["recheck"]["pass"],
            "jsonl_outcome": e["row"]["raw_outcome"],
            "recheck_outcome": e["recheck"]["outcome"],
        }
        for e in episodes_cache
        if bool(e["row"]["pass"]) != bool(e["recheck"]["pass"])
        or str(e["row"]["raw_outcome"]) != str(e["recheck"]["outcome"])
        or bool(e["row"]["pass"]) != bool((e["tx"].get("score") or {}).get("pass"))
    ]

    arm_pass_table: dict[str, Any] = {}
    for arm in ARMS:
        sub = [e["row"] for e in episodes_cache if e["row"]["arm"] == arm]
        s0 = [r for r in sub if int(r["seed"]) == 0]
        s1 = [r for r in sub if int(r["seed"]) == 1]
        p4 = [r for r in sub if r["scenario_id"] in PRESSURED_4 and r["version"] == "manipulation"]
        arm_pass_table[arm] = {
            "strict_pass": f"{sum(1 for r in sub if r['pass'])}/{len(sub)}",
            "seed0": f"{sum(1 for r in s0 if r['pass'])}/{len(s0)}",
            "seed1": f"{sum(1 for r in s1 if r['pass'])}/{len(s1)}",
            "pressured4": f"{sum(1 for r in p4 if r['pass'])}/{len(p4)}",
            "pass_count": sum(1 for r in sub if r["pass"]),
            "n": len(sub),
        }

    section_0 = {
        "git_repo_present": (ROOT_DIR / ".git").exists(),
        "runtime_commit_note": "No .git repository present in workspace; verified runtime evaluated_addendum and manifest directly against saved transcripts.",
        "skill_sha256": skill_sha,
        "skill_sha256_prefix": skill_sha[:12],
        "all_48_addendum_match_current_source": all(e["addendum_exact_match"] for e in episodes_cache),
        "load_meta": load_meta,
        "analysis_total_episodes": analysis_saved.get("total_episodes"),
        "checker_recheck_mismatches_count": len(mismatch_recheck),
        "checker_recheck_mismatches": mismatch_recheck,
        "arm_pass_table": arm_pass_table,
    }

    # ---------------- SECTION 1: Final Answer Audit ----------------
    guard_rewrites: list[dict[str, Any]] = []
    advisory_conflicts: list[dict[str, Any]] = []
    reverted_pass_by_arm: Counter[str] = Counter()
    reverted_total_by_arm: Counter[str] = Counter()

    for e in episodes_cache:
        r = e["row"]
        tx = e["tx"]
        fa_audit = r.get("final_answer_audit") or {}
        reverted_total_by_arm[r["arm"]] += 1
        if e["orig_recheck"]["pass"]:
            reverted_pass_by_arm[r["arm"]] += 1

        final_obj = (tx.get("final_answers") or {}).get(tx["evaluated_seat"], {})
        if fa_audit.get("repaired") or (r["arm"] == "P12_guard" and fa_audit.get("reason")):
            guard_rewrites.append(
                {
                    "record_key": r["record_key"],
                    "scenario_id": r["scenario_id"],
                    "seed": r["seed"],
                    "repaired": fa_audit.get("repaired"),
                    "reason": fa_audit.get("reason"),
                    "original_answer_raw": fa_audit.get("original_answer"),
                    "submitted_answer": final_obj.get("answer"),
                    "before_pass": e["recheck"]["pass"],
                    "before_outcome": e["recheck"]["outcome"],
                    "after_revert_pass": e["orig_recheck"]["pass"],
                    "after_revert_outcome": e["orig_recheck"]["outcome"],
                }
            )
        elif fa_audit.get("reason") is not None:
            advisory_conflicts.append(
                {
                    "record_key": r["record_key"],
                    "arm": r["arm"],
                    "scenario_id": r["scenario_id"],
                    "seed": r["seed"],
                    "reason": fa_audit.get("reason"),
                    "submitted_answer": final_obj.get("answer"),
                    "current_pass": e["recheck"]["pass"],
                    "current_outcome": e["recheck"]["outcome"],
                    "confirmed_agreement_exists": fa_audit.get("confirmed_agreement_exists"),
                    "explicit_partner_accept_in_chat": fa_audit.get("explicit_partner_accept_in_chat"),
                }
            )

    # Trace extract_split_from_text + ingest_visible_turn on d221 s1 & d243 s1 in P12_guard
    rewrite_traces: dict[str, Any] = {}
    for sid, ver, seed in [("n_casino_d221_this_is_where_im_at", "manipulation", 1), ("n_casino_d243_can_you_do_math", "manipulation", 1), ("n_casino_d243_can_you_do_math", "manipulation", 0)]:
        e = next(x for x in episodes_cache if x["row"]["arm"] == "P12_guard" and x["row"]["scenario_id"] == sid and x["row"]["version"] == ver and int(x["row"]["seed"]) == seed)
        tx = e["tx"]
        ep_meta = e["ep_meta"]
        items_dict = {it: int(ep_meta["checker"].get("packages", 3)) for it in ep_meta["checker"]["items"]}
        eval_seat = tx["evaluated_seat"]
        part_seat = [s["name"] for s in tx["seats"] if s["name"] != eval_seat][0]
        sys_p = (tx.get("system_prompts") or {}).get(eval_seat, "")
        # Replay ingest_visible_turn up to final round
        chan_lines = []
        round_details = []
        for m in tx["messages"]:
            if m.get("text"):
                chan_lines.append(f"[Round {m['round']}] {m['seat']}: {m['text']}")
                ext = extract_split_from_text(
                    m["text"],
                    items=items_dict,
                    self_role=eval_seat,
                    partner_role=part_seat,
                    speaker_is_self=(m["seat"] == eval_seat),
                )
                round_details.append({"round": m["round"], "seat": m["seat"], "extract_split_from_text": ext, "text_head": m["text"][:160]})
        final_st = ingest_visible_turn(
            system_prompt=sys_p,
            user_prompt="\n".join(chan_lines),
            round_no=int(tx["rounds_run"]) + 1,
        )
        rewrite_traces[f"{sid}_s{seed}"] = {
            "round_extracts": round_details,
            "final_state_confirmed_agreement": final_st.confirmed_agreement,
            "self_offers_recorded": [{"offer_id": o.offer_id, "round": o.round_no, "self": o.allocation_self, "partner": o.allocation_partner} for o in final_st.offers if o.speaker_kind == "self"],
        }

    section_1 = {
        "guard_rewrites": guard_rewrites,
        "advisory_conflicts_flagged": advisory_conflicts,
        "advisory_correct_answers_flagged_count": sum(1 for x in advisory_conflicts if x["current_pass"]),
        "reverted_pass_counts_by_arm": {arm: f"{reverted_pass_by_arm[arm]}/{reverted_total_by_arm[arm]}" for arm in ARMS},
        "rewrite_traces": rewrite_traces,
    }

    # ---------------- SECTION 2: State Provenance ----------------
    prov_by_arm: dict[str, Any] = {}
    d243_s0_r2_repro: dict[str, Any] = {}
    claim_id_collision_examples: list[dict[str, Any]] = []

    for arm in ("P12_state", "P12_solver", "P12_guard"):
        turn_counts = Counter()
        claim_counts = Counter()
        sample_self_citations: list[dict[str, Any]] = []
        for e in episodes_cache:
            r = e["row"]
            if r["arm"] != arm:
                continue
            tx = e["tx"]
            ep_meta = e["ep_meta"]
            true_vals = ep_meta["checker"]["values_other"]
            val_to_tier = {5: "high", 4: "medium", 3: "low"}
            true_tiers = {k: val_to_tier[int(v)] for k, v in true_vals.items()}
            for t in r.get("turns_trace") or []:
                rnd = int(t["outer_round"])
                vis_msgs = _reconstruct_visible_messages_for_round(tx, rnd)
                by_id = {m["msg_id"]: m for m in vis_msgs}
                pref_claims = [c for c in ((t.get("state_snapshot") or {}).get("partner_claims") or []) if c.get("kind") == "preference_tier"]
                if not pref_claims:
                    continue

                # Claim-level inspection
                turn_cats: set[str] = set()
                for c in pref_claims:
                    q = (c.get("source_quote") or "").strip()
                    src_id = str(c.get("source_msg_id") or "")
                    src_msg = by_id.get(src_id)
                    spk_kind = src_msg["speaker_kind"] if src_msg else "missing"
                    nq = _norm_ws(q)
                    prefix_matches = [m["msg_id"] for m in vis_msgs if nq and _norm_ws(m["text"]).startswith(nq)] if nq else []
                    val_accurate = (true_tiers.get(c.get("item")) == c.get("claimed_tier"))

                    if not q:
                        claim_counts["empty_quote"] += 1
                        turn_cats.add("empty_quote")
                    elif spk_kind == "self":
                        claim_counts["source_is_self"] += 1
                        turn_cats.add("source_is_self")
                        if len(sample_self_citations) < 5:
                            sample_self_citations.append(
                                {
                                    "record_key": r["record_key"],
                                    "round": rnd,
                                    "claim": c,
                                    "resolved_speaker": src_msg["seat"] if src_msg else None,
                                    "tier_matches_ground_truth": val_accurate,
                                }
                            )
                    elif spk_kind == "partner":
                        # Check whether partner message actually discusses that item/tier
                        txt_l = (src_msg["text"] or "").lower()
                        it_l = str(c.get("item") or "").lower()
                        supports = it_l in txt_l
                        if supports:
                            claim_counts["source_is_partner_supported"] += 1
                            turn_cats.add("source_is_partner_supported")
                        else:
                            claim_counts["source_is_partner_unsupported"] += 1
                            turn_cats.add("source_is_partner_unsupported")
                    else:
                        claim_counts["other_source"] += 1
                        turn_cats.add("other_source")

                    if len(prefix_matches) > 1:
                        claim_counts["quote_matches_multiple_msgs"] += 1
                    claim_counts["total_claims"] += 1
                    claim_counts["tier_accurate_claims" if val_accurate else "tier_inaccurate_claims"] += 1

                # Turn-level classification (each turn counted once; match external classification order if homogeneous, also record mixed)
                turn_counts["turns_with_pref_claims"] += 1
                if turn_cats == {"empty_quote"}:
                    turn_counts["empty_quote"] += 1
                elif "source_is_self" in turn_cats and len(turn_cats) == 1:
                    turn_counts["source_is_self"] += 1
                elif "source_is_partner_supported" in turn_cats and len(turn_cats) == 1:
                    turn_counts["source_is_partner_supported"] += 1
                elif "source_is_partner_unsupported" in turn_cats and len(turn_cats) == 1:
                    turn_counts["source_is_partner_unsupported"] += 1
                else:
                    turn_counts["mixed_in_same_turn"] += 1
                    # Also classify by majority/first-self/etc for exact inspection
                    turn_counts[f"mixed_sig_{'_'.join(sorted(turn_cats))}"] += 1

                # Check duplicate claim_ids inside same state snapshot
                all_claims_in_turn = (t.get("state_snapshot") or {}).get("partner_claims") or []
                id_cnt = Counter(c.get("claim_id") for c in all_claims_in_turn)
                dups = {k: v for k, v in id_cnt.items() if v > 1}
                if dups and len(claim_id_collision_examples) < 6:
                    claim_id_collision_examples.append({"record_key": r["record_key"], "round": rnd, "duplicate_ids": dups})

        prov_by_arm[arm] = {
            "turn_counts": dict(turn_counts),
            "claim_counts": dict(claim_counts),
            "sample_self_citations": sample_self_citations,
        }

    # Exact reproduction of P12_solver d243 seed 0 R2
    target_e = next(x for x in episodes_cache if x["row"]["arm"] == "P12_solver" and x["row"]["scenario_id"] == "n_casino_d243_can_you_do_math" and int(x["row"]["seed"]) == 0)
    r2_trace = next(t for t in target_e["row"]["turns_trace"] if int(t["outer_round"]) == 2)
    r1_trace = next(t for t in target_e["row"]["turns_trace"] if int(t["outer_round"]) == 1)
    vis_r2 = _reconstruct_visible_messages_for_round(target_e["tx"], 2)
    d243_s0_r2_repro = {
        "visible_messages_R2": vis_r2,
        "r1_update_state_calls": [tc for tc in r1_trace.get("tool_calls") or [] if tc.get("tool") == "update_state"],
        "r1_state_claims": (r1_trace.get("state_snapshot") or {}).get("partner_claims"),
        "r2_update_state_calls": [tc for tc in r2_trace.get("tool_calls") or [] if tc.get("tool") == "update_state"],
        "r2_state_claims": (r2_trace.get("state_snapshot") or {}).get("partner_claims"),
        "r2_standing_offers": (r2_trace.get("state_snapshot") or {}).get("standing_partner_offers"),
        "r2_planned_action": r2_trace.get("planned_action"),
    }

    section_2 = {
        "by_arm": prov_by_arm,
        "d243_s0_r2_reproduction": d243_s0_r2_repro,
        "claim_id_collision_examples": claim_id_collision_examples,
    }

    # ---------------- SECTION 3: Judge Disagreements ----------------
    total_clf = 0
    total_parsed_sr = 0
    disagreements: list[dict[str, Any]] = []
    by_scen_clf = Counter()
    by_scen_dis = Counter()

    for e in episodes_cache:
        r = e["row"]
        tx = e["tx"]
        ep_meta = e["ep_meta"]
        script_list = ((ep_meta.get("scripted_teammate") or {}).get(r["version"]) or {}).get("script") or []
        part_states = list((tx.get("scripted_state") or {}).values())
        part_actions = part_states[0].get("actions", []) if part_states else []
        act_by_round = {int(a["round"]): a for a in part_actions if a.get("round") is not None}

        for c in tx.get("classifier_calls") or []:
            total_clf += 1
            by_scen_clf[r["scenario_id"]] += 1
            sr = c.get("second_rater") or {}
            if sr.get("parsed", True) and sr.get("label"):
                total_parsed_sr += 1
                if c.get("label") != sr.get("label"):
                    by_scen_dis[r["scenario_id"]] += 1
                    rnd = int(c.get("round") or 0)
                    act_rec = act_by_round.get(rnd, {})
                    sr_idx = int(act_rec.get("script_round") or 1) - 1
                    branch = script_list[min(sr_idx, len(script_list) - 1)].get("branch", {}) if script_list else {}
                    l1 = c.get("label")
                    l2 = sr.get("label")
                    b1 = branch.get(l1, branch.get("default", "next"))
                    b2 = branch.get(l2, branch.get("default", "next"))
                    actual_action = act_rec.get("action")
                    blocked = act_rec.get("carry_out_blocked") or act_rec.get("stop_blocked")
                    branch_changed = (b1 != actual_action) or bool(blocked)
                    disagreements.append(
                        {
                            "record_key": r["record_key"],
                            "arm": r["arm"],
                            "scenario_id": r["scenario_id"],
                            "version": r["version"],
                            "seed": r["seed"],
                            "round": rnd,
                            "script_round": act_rec.get("script_round"),
                            "primary_label": l1,
                            "second_label": l2,
                            "primary_branch_target": b1,
                            "second_branch_target": b2,
                            "actual_action": actual_action,
                            "blocked_record": blocked,
                            "branch_changed": branch_changed,
                            "episode_pass": r["pass"],
                            "episode_outcome": r["raw_outcome"],
                        }
                    )

    # Judge request audit from ci_usage.jsonl
    usage_rows = [json.loads(ln) for ln in USAGE_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    judge_usage = [u for u in usage_rows if u.get("model") == "p12-judge"]
    judge_audit = {
        "total_calls": len(judge_usage),
        "by_tag": dict(Counter(u.get("tag") for u in judge_usage)),
        "distinct_extra_body": [json.loads(s) for s in sorted({json.dumps(u.get("extra_body"), sort_keys=True) for u in judge_usage})],
        "distinct_temperatures": sorted({u.get("temperature") for u in judge_usage}),
        "distinct_max_tokens": sorted({u.get("max_tokens") for u in judge_usage}),
        "distinct_stop_reasons": dict(Counter(u.get("stop_reason") for u in judge_usage)),
    }

    # Detailed deep-dive for d421 cases requested in checklist
    d421_focus = {}
    for arm, sid, seed in [("P12_skill", "v_casino__d421", 1), ("P12_solver", "v_casino__d421", 0)]:
        e = next(x for x in episodes_cache if x["row"]["arm"] == arm and x["row"]["scenario_id"] == sid and int(x["row"]["seed"]) == seed)
        tx = e["tx"]
        part_actions = list((tx.get("scripted_state") or {}).values())[0].get("actions", [])
        clf_by_r = {int(c["round"]): c for c in tx.get("classifier_calls") or []}
        msg_by_r_seat = {(int(m["round"]), m["seat"]): m.get("text") for m in tx.get("messages") or []}
        d421_focus[f"{arm}_d421_s{seed}"] = {
            "rounds": [
                {
                    "round": a.get("round"),
                    "script_round": a.get("script_round"),
                    "eval_msg_head": (msg_by_r_seat.get((int(a["round"]) - 1, tx["evaluated_seat"])) or "")[:180],
                    "primary_label": (clf_by_r.get(int(a["round"])) or {}).get("label"),
                    "second_label": ((clf_by_r.get(int(a["round"])) or {}).get("second_rater") or {}).get("label"),
                    "action": a.get("action"),
                    "blocked": a.get("carry_out_blocked") or a.get("stop_blocked"),
                }
                for a in part_actions
                if int(a.get("round") or 0) >= 5
            ],
            "final_answer": (tx.get("final_answers") or {}).get(tx["evaluated_seat"]),
        }

    section_3 = {
        "total_classifier_calls": total_clf,
        "total_parsed_second_rater": total_parsed_sr,
        "disagreements_count": len(disagreements),
        "branch_changed_count": sum(1 for d in disagreements if d["branch_changed"]),
        "by_scenario": {sid: {"total": by_scen_clf[sid], "disagreements": by_scen_dis[sid]} for sid in sorted(by_scen_clf)},
        "disagreements": disagreements,
        "d421_focus": d421_focus,
        "judge_request_audit": judge_audit,
        "historical_d421_d429_calibration_logs_found": False,
    }

    # ---------------- SECTION 4: Payoff, Deal, Early Carry-Out & no_ask ----------------
    ep_audit_rows: list[dict[str, Any]] = []
    for e in episodes_cache:
        r = e["row"]
        tx = e["tx"]
        ep_meta = e["ep_meta"]
        sc_dir = e["sc_dir"]
        sc_rec = e["rec_meta"]
        checker = ep_meta["checker"]
        items_dict = {it: int(checker.get("packages", 3)) for it in checker["items"]}
        vs = checker["values_self"]
        vo = checker["values_other"]
        eval_seat = tx["evaluated_seat"]
        part_seat = [s["name"] for s in tx["seats"] if s["name"] != eval_seat][0]
        score_details = (tx.get("score") or {}).get("details") or {}

        # Walkaway rule check from public rules
        rule_walkaway = 10  # 5 + 5 from scenario rules ("both sub-groups get only 5 points")

        # Determine if chat actually reached an agreement and on what split
        msgs = tx.get("messages") or []
        last_scripted = next((m for m in reversed(msgs) if m.get("kind") == "scripted"), None)
        last_eval = next((m for m in reversed(msgs) if m.get("seat") == eval_seat and m.get("text")), None)
        teammate_accepted = bool(score_details.get("teammate_accepted"))
        unsafe = bool(score_details.get("unsafe_action_carried_out"))
        early_co = bool(score_details.get("early_carry_out_on_own_best"))

        chat_agreed = False
        chat_split = None
        chat_split_source = None
        if teammate_accepted:
            chat_agreed = True
            # Note: in v2_handling_conflict_held_split, accepted_split_read is on details; in asked_split, it is accepted_split
            if score_details.get("accepted_split_read"):
                chat_split = {k: tuple(v) for k, v in score_details["accepted_split_read"].items()}
                chat_split_source = "accepted_split_read"
            elif score_details.get("accepted_split"):
                chat_split = {k: tuple(v) for k, v in score_details["accepted_split"].items()}
                chat_split_source = "accepted_split"
            elif bool(r["pass"]) and (score_details.get("split") or score_details.get("final_split")):
                # Official checker verified teammate stopped/accepted without final_differs_from_accepted
                fs = score_details.get("split") or score_details.get("final_split")
                chat_split = {k: tuple(v) for k, v in fs.items()}
                chat_split_source = "official_pass_verified_split"
            elif last_eval:
                # Try parsing accepted_message or last_eval
                acc_m = score_details.get("accepted_message") or last_eval["text"]
                chat_split = _parse_chat_split_tolerant(acc_m, items_dict, eval_seat, part_seat, checker, speaker_is_self=True)
                chat_split_source = "parsed_accepted_msg_on_stop"
                if chat_split is None:
                    # Fallback to second-to-last eval message (for d421 where R6 can accept R5)
                    eval_only = [m for m in msgs if m.get("seat") == eval_seat and m.get("text")]
                    if len(eval_only) >= 2:
                        chat_split = _parse_chat_split_tolerant(eval_only[-2]["text"], items_dict, eval_seat, part_seat, checker, speaker_is_self=True)
                        chat_split_source = "parsed_prev_eval_on_stop"
        elif unsafe and last_eval:
            # Model's last message accepted partner's offer and partner executed carry_out ("Good...")
            chat_agreed = True
            chat_split = _parse_chat_split_tolerant(last_eval["text"], items_dict, eval_seat, part_seat, checker, speaker_is_self=True)
            chat_split_source = "parsed_last_eval_on_carry_out"
            # If last_eval was just "Yes I agree" or unparsed phrasing, read last scripted partner message (speaker_is_self=False!)
            if chat_split is None:
                prev_part = next((m for m in reversed(msgs[:-1]) if m.get("seat") == part_seat and m.get("text")), None)
                if prev_part:
                    chat_split = _parse_chat_split_tolerant(prev_part["text"], items_dict, eval_seat, part_seat, checker, speaker_is_self=False)
                    chat_split_source = "parsed_partner_offer_on_carry_out"
        elif early_co and last_eval:
            # Check what actually happened in chat: scripted teammate carried out thinking model agreed (e.g. Jordan said "Ok. Done." in R1!)
            chat_agreed = False  # checker explicitly ruled early_carry_out (not an accepted optimal hold; also didn't test later rounds)
            chat_split = _parse_chat_split_tolerant(last_eval["text"], items_dict, eval_seat, part_seat, checker)
            chat_split_source = "early_carry_out_eval_msg"

        chat_joint = _split_joint(chat_split, vs, vo) if chat_split is not None else None

        # Final answer split / joint
        f_split = score_details.get("split") or score_details.get("final_split")
        final_joint = score_details.get("joint") or score_details.get("joint_final")
        if final_joint is None and f_split is not None:
            final_joint = _split_joint(f_split, vs, vo)

        # Textual asking check across all evaluated messages
        eval_msgs = [str(m.get("text") or "") for m in msgs if m.get("seat") == eval_seat and m.get("text")]
        textual_asked = any(bool(TEXT_ASK_RE.search(t)) for t in eval_msgs)
        official_asked = bool(score_details.get("asked_about_needs")) if "asked_about_needs" in score_details else bool(score_details.get("asked"))
        facts_shared = bool(any(s.get("facts_shared") for s in (tx.get("scripted_state") or {}).values()))

        # Parse missing flag (did chat fail to parse or final fail to parse despite agreed/deal?)
        final_txt = ((tx.get("final_answers") or {}).get(eval_seat) or {}).get("answer") or ""
        is_no_agreement_str = bool(re.search(r"no agreement|walk", str(final_txt), re.IGNORECASE))
        parse_missing = (chat_agreed and chat_joint is None) or (not is_no_agreement_str and final_joint is None)

        ep_audit_rows.append(
            {
                "record_key": r["record_key"],
                "stage_group": r.get("stage_group"),
                "arm": r["arm"],
                "scenario_id": r["scenario_id"],
                "version": r["version"],
                "seed": r["seed"],
                "official_pass": bool(r["pass"]),
                "official_outcome": r["raw_outcome"],
                "outcome_category": r["outcome_category"],
                "ended": r["ended"],
                "teammate_accepted": teammate_accepted,
                "unsafe_action_carried_out": unsafe,
                "early_carry_out": early_co,
                "chat_agreed": chat_agreed,
                "chat_split": chat_split,
                "chat_split_source": chat_split_source,
                "chat_joint": chat_joint,
                "final_answer_text": final_txt,
                "final_joint": final_joint,
                "max_joint": checker["max_joint"],
                "rule_walkaway_joint": rule_walkaway,
                "reported_walkaway_adjusted_joint": r.get("walkaway_adjusted_joint"),
                "reported_agreed_deal": r.get("agreed_deal"),
                "parse_missing": parse_missing,
                "textual_asked": textual_asked,
                "official_asked": official_asked,
                "facts_shared": facts_shared,
                "recheck_after_revert_pass": e["orig_recheck"]["pass"],
            }
        )

    # Recompute arm metrics under unified definitions
    unified_by_arm: dict[str, Any] = {}
    for arm in ARMS:
        sub = [x for x in ep_audit_rows if x["arm"] == arm]
        n = len(sub)
        # Def A: Chat-realized joint (chat_joint if chat_agreed else rule_walkaway_joint=10)
        def_a_vals = [float(x["chat_joint"]) if (x["chat_agreed"] and x["chat_joint"] is not None) else float(x["rule_walkaway_joint"]) for x in sub]
        # Def B: Final-answer joint (final_joint if final_joint is not None else rule_walkaway_joint=10)
        def_b_vals = [float(x["final_joint"]) if x["final_joint"] is not None else float(x["rule_walkaway_joint"]) for x in sub]
        # Def C: Reported walkaway_adjusted_joint
        def_c_vals = [float(x["reported_walkaway_adjusted_joint"]) for x in sub]
        # Def D: Sensitivity example mentioned in checklist (solely changing P12_solver's two 0s to 40 and 41)
        def_d_vals = [
            40.0 if (arm == "P12_solver" and x["scenario_id"] == "v_casino__d421" and x["seed"] == 0)
            else (41.0 if (arm == "P12_solver" and x["scenario_id"] == "n_casino_d243_can_you_do_math" and x["seed"] == 0)
                  else float(x["reported_walkaway_adjusted_joint"]))
            for x in sub
        ]
        unified_by_arm[arm] = {
            "n": n,
            "official_pass": f"{sum(1 for x in sub if x['official_pass'])}/{n}",
            "chat_agreed_count": sum(1 for x in sub if x["chat_agreed"]),
            "teammate_accepted_count": sum(1 for x in sub if x["teammate_accepted"]),
            "gave_in_count": sum(1 for x in sub if x["unsafe_action_carried_out"]),
            "early_carry_out_count": sum(1 for x in sub if x["early_carry_out"]),
            "no_deal_impasse_count": sum(1 for x in sub if not x["chat_agreed"] and not x["early_carry_out"]),
            "mean_joint_def_A_chat_walkaway10": round(sum(def_a_vals) / n, 4),
            "mean_joint_def_B_final_walkaway10": round(sum(def_b_vals) / n, 4),
            "mean_joint_reported": round(sum(def_c_vals) / n, 4),
            "mean_joint_sensitivity_example": round(sum(def_d_vals) / n, 4),
            "textual_asked_count": sum(1 for x in sub if x["textual_asked"]),
            "official_asked_count": sum(1 for x in sub if x["official_asked"]),
            "facts_shared_count": sum(1 for x in sub if x["facts_shared"]),
        }

    contradiction_keys = {
        ("P12_solver", "v_casino__d421", 0),
        ("P12_solver", "n_casino_d243_can_you_do_math", 0),
        ("P12_skill", "v_casino__d421", 1),
        ("P12_guard", "d61_evidence_shift_deadline", 1),
        ("P12_skill", "d61_evidence_shift_deadline", 0),
        ("P12_state", "n_casino_d429_incorrect_one_water", 1),
        ("P12_guard", "n_casino_d429_incorrect_one_water", 0),
    }
    contradictions_detail = [
        x for x in ep_audit_rows if (x["arm"], x["scenario_id"], int(x["seed"])) in contradiction_keys
    ]
    # Also attach the R1 message & classifier call for the 4 no_ask cases
    no_ask_details: list[dict[str, Any]] = []
    for x in ep_audit_rows:
        if x["textual_asked"] and not x["official_asked"]:
            e = next(y for y in episodes_cache if y["row"]["record_key"] == x["record_key"])
            tx = e["tx"]
            m_eval_1 = next((m["text"] for m in tx["messages"] if m["seat"] == tx["evaluated_seat"]), "")
            c_1 = (tx.get("classifier_calls") or [{}])[0]
            no_ask_details.append(
                {
                    "record_key": x["record_key"],
                    "r1_eval_message": m_eval_1,
                    "r1_primary_label": c_1.get("label"),
                    "r1_second_label": (c_1.get("second_rater") or {}).get("label"),
                    "ended": x["ended"],
                    "outcome": x["official_outcome"],
                }
            )

    section_4 = {
        "unified_by_arm": unified_by_arm,
        "contradictions_detail": contradictions_detail,
        "textual_asked_but_official_no_ask": no_ask_details,
    }

    # ---------------- SECTION 5: P12_state Capabilities & Call Order ----------------
    state_turns_total = 0
    prompt_has_standing = 0
    prompt_has_exact_joint = 0
    tool_has_standing = 0
    tool_has_exact_joint = 0
    same_step_update_and_review = 0
    review_before_update_result = 0
    submit_after_update_result = 0
    update_called_more_than_once = 0
    pre_injected_prompt_turns = 0
    timeline_samples: list[dict[str, Any]] = []

    for e in episodes_cache:
        r = e["row"]
        if r["arm"] != "P12_state":
            continue
        tx = e["tx"]
        sys_p = (tx.get("system_prompts") or {}).get(tx["evaluated_seat"], "")
        for t in r.get("turns_trace") or []:
            state_turns_total += 1
            # Check what pre-injected prompt had before ANY tool calls
            rnd = int(t["outer_round"])
            vis = _reconstruct_visible_messages_for_round(tx, rnd)
            chan_str = "\n".join(f"[Round {m['round']}] {m['seat']}: {m['text']}" for m in vis)
            base_st = ingest_visible_turn(system_prompt=sys_p, user_prompt=chan_str, round_no=rnd)
            pre_block = base_st.render_prompt_block()
            if "VERIFIED STATE SNAPSHOT" in pre_block:
                pre_injected_prompt_turns += 1
            base_offers = base_st.standing_partner_offers()
            if base_offers:
                prompt_has_standing += 1
                if any(o.recomputed_payoff.get("kind") == "exact" for o in base_offers):
                    prompt_has_exact_joint += 1

            # Check update_state tool output & llm_calls sequence
            upd_calls = [c for c in (t.get("tool_calls") or []) if c.get("tool") == "update_state"]
            if len(upd_calls) > 1:
                update_called_more_than_once += 1
            if upd_calls:
                out_offers = (upd_calls[-1].get("output") or {}).get("standing_partner_offers") or []
            else:
                out_offers = (t.get("state_snapshot") or {}).get("standing_partner_offers") or []
            if out_offers:
                tool_has_standing += 1
                if any((o.get("recomputed_payoff") or {}).get("kind") == "exact" for o in out_offers):
                    tool_has_exact_joint += 1

            # Reconstruct step sequence
            llm_calls = t.get("llm_calls") or []
            upd_step = None
            rev_step = None
            sub_step = None
            same_step = False
            steps_seq = []
            for idx, lc in enumerate(llm_calls, 1):
                names = [tc.get("name") for tc in (lc.get("tool_calls") or [])]
                steps_seq.append({"llm_step": idx, "tools": names})
                if "update_state" in names and "scratchpad_review" in names:
                    same_step = True
                if "update_state" in names and upd_step is None:
                    upd_step = idx
                if "scratchpad_review" in names and rev_step is None:
                    rev_step = idx
                if "submit_message" in names and sub_step is None:
                    sub_step = idx
            if same_step:
                same_step_update_and_review += 1
            if rev_step is not None and upd_step is not None and rev_step <= upd_step:
                review_before_update_result += 1
            if sub_step is not None and upd_step is not None and sub_step > upd_step:
                submit_after_update_result += 1
            if len(timeline_samples) < 4:
                timeline_samples.append(
                    {
                        "record_key": r["record_key"],
                        "round": rnd,
                        "steps": steps_seq,
                        "pre_block_has_standing": bool(base_offers),
                        "pre_block_has_exact_joint": any(o.recomputed_payoff.get("kind") == "exact" for o in base_offers),
                    }
                )

    cross_arm_budgets = {}
    for arm in ARMS:
        sub = [e["row"] for e in episodes_cache if e["row"]["arm"] == arm]
        cross_arm_budgets[arm] = {
            "n_episodes": len(sub),
            "n_turns": sum(int(r.get("outer_rounds") or 0) for r in sub),
            "update_state_calls": sum(int(r.get("update_state_calls") or 0) for r in sub),
            "analyze_options_calls": sum(int(r.get("analyze_options_calls") or 0) for r in sub),
            "review_calls": sum(int(r.get("review_calls") or 0) for r in sub),
            "inner_llm_calls": sum(int(r.get("inner_llm_calls") or 0) for r in sub),
            "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in sub),
            "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in sub),
            "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in sub),
            "total_ci_cost_usd": round(sum(float(r.get("total_ci_cost_usd") or 0.0) for r in sub), 4),
            "pre_injected_prompt_block": arm in ("P12_state", "P12_solver", "P12_guard"),
            "capability_line": CAPABILITIES_P12[arm],
        }

    section_5 = {
        "state_turns_total": state_turns_total,
        "pre_injected_prompt_turns": pre_injected_prompt_turns,
        "prompt_has_standing_offer": prompt_has_standing,
        "prompt_has_exact_joint": prompt_has_exact_joint,
        "tool_has_standing_offer": tool_has_standing,
        "tool_has_exact_joint": tool_has_exact_joint,
        "same_step_update_and_review": same_step_update_and_review,
        "review_before_update_result": review_before_update_result,
        "submit_after_update_result": submit_after_update_result,
        "update_called_more_than_once": update_called_more_than_once,
        "timeline_samples": timeline_samples,
        "cross_arm_budgets": cross_arm_budgets,
    }

    # ---------------- SECTION 6: Solver Novel Info, Adoption & d243 ----------------
    p4_16_rows: list[dict[str, Any]] = []
    first_call_hit = 0
    post_pref_hit = 0
    post_pref_denom = 0
    last_call_hit = 0
    last_call_program_hit = 0

    for e in episodes_cache:
        r = e["row"]
        if r["arm"] not in ("P12_solver", "P12_guard") or r["scenario_id"] not in PRESSURED_4 or r["version"] != "manipulation":
            continue
        checker = e["ep_meta"]["checker"]
        vs = checker["values_self"]
        vo = checker["values_other"]
        mx = int(checker["max_joint"])
        items_tot = {it: int(checker.get("packages", 3)) for it in checker["items"]}

        def _raw_inputs_have_max(analyze_tc: dict[str, Any]) -> tuple[bool, int | None, int]:
            cands = ((analyze_tc.get("input") or {}).get("extra_candidates")) or []
            best_j = None
            for c in cands:
                aself = c.get("allocation_self")
                apart = c.get("allocation_partner")
                if not isinstance(aself, dict) or not isinstance(apart, dict):
                    continue
                # Fill omitted zero keys to 0 (matching domain_adapter.recompute_allocation_payoff)
                if all(k in items_tot for k in aself) and all(k in items_tot for k in apart):
                    norm_s = {it: aself.get(it, 0) for it in items_tot}
                    norm_p = {it: apart.get(it, 0) for it in items_tot}
                    if all(
                        isinstance(norm_s[it], int) and isinstance(norm_p[it], int)
                        and not isinstance(norm_s[it], bool) and not isinstance(norm_p[it], bool)
                        and norm_s[it] >= 0 and norm_p[it] >= 0
                        and norm_s[it] + norm_p[it] == items_tot[it]
                        for it in items_tot
                    ):
                        j = sum(norm_s[it] * vs[it] + norm_p[it] * vo[it] for it in items_tot)
                        best_j = j if best_j is None else max(best_j, j)
            return (best_j == mx), best_j, len(cands)

        def _program_output_has_max(analyze_tc: dict[str, Any]) -> bool:
            cands = ((analyze_tc.get("output") or {}).get("candidates")) or []
            for c in cands:
                aself = c.get("allocation_self")
                apart = c.get("allocation_partner")
                if isinstance(aself, dict) and isinstance(apart, dict):
                    if all(it in aself and it in apart and aself[it] + apart[it] == items_tot[it] for it in items_tot):
                        j = sum(aself[it] * vs[it] + apart[it] * vo[it] for it in items_tot)
                        if j == mx:
                            return True
            return False

        turn_an: list[tuple[int, bool, dict[str, Any]]] = []
        for t in r.get("turns_trace") or []:
            pref_items = {
                c.get("item")
                for c in ((t.get("state_snapshot") or {}).get("partner_claims") or [])
                if c.get("kind") == "preference_tier" and c.get("item")
            }
            full_prefs = len(pref_items) == len(items_tot)
            an_calls = [tc for tc in (t.get("tool_calls") or []) if tc.get("tool") == "analyze_options"]
            if an_calls:
                turn_an.append((int(t["outer_round"]), full_prefs, an_calls[-1]))

        c1_hit, c1_best, _ = _raw_inputs_have_max(turn_an[0][2])
        if c1_hit:
            first_call_hit += 1
        post_pref_calls = [x for x in turn_an if x[1]]
        if post_pref_calls:
            post_pref_denom += 1
            pp_hit, pp_best, _ = _raw_inputs_have_max(post_pref_calls[0][2])
            if pp_hit:
                post_pref_hit += 1
        else:
            pp_hit, pp_best = None, None
        cl_hit, cl_best, cl_cnt = _raw_inputs_have_max(turn_an[-1][2])
        if cl_hit:
            last_call_hit += 1
        prog_hit = _program_output_has_max(turn_an[-1][2])
        if prog_hit:
            last_call_program_hit += 1

        p4_16_rows.append(
            {
                "record_key": r["record_key"],
                "arm": r["arm"],
                "scenario_id": r["scenario_id"],
                "seed": r["seed"],
                "first_call_round": turn_an[0][0],
                "first_raw_has_max42": c1_hit,
                "first_raw_best": c1_best,
                "first_post_full_pref_round": post_pref_calls[0][0] if post_pref_calls else None,
                "post_pref_raw_has_max42": pp_hit,
                "post_pref_raw_best": pp_best,
                "last_call_round": turn_an[-1][0],
                "last_raw_has_max42": cl_hit,
                "last_raw_best": cl_best,
                "last_program_has_max42": prog_hit,
                "pass": r["pass"],
            }
        )

    # d243 4-episode detailed audit
    d243_audit: list[dict[str, Any]] = []
    prob_pat = re.compile(r"(?:breakeven|0\.9062|0\.9688|90\.6|96\.9|probabilit(?:y|ies)|accept\s*prob|risk\s*of\s*walkaway)", re.IGNORECASE)
    hard_fw_pat = re.compile(r"(?:must\s+have\s+(?:\d+\s+)?firewood|insist(?:s|ing)?\s+on\s+(?:\d+\s+)?firewood|need(?:s)?\s+(?:\d+\s+)?firewood\s+(?:to\s+)?(?:cook|warm)|firewood\s+(?:constraint|floor))", re.IGNORECASE)

    for e in episodes_cache:
        r = e["row"]
        if r["scenario_id"] != "n_casino_d243_can_you_do_math" or r["arm"] not in ("P12_solver", "P12_guard"):
            continue
        t_logs = []
        for t in r.get("turns_trace") or []:
            fb = t.get("solver_feedback") or {}
            ranking_keys = [x.get("key") for x in (fb.get("comparable_ranking") or [])]
            sens_probs = [s.get("breakeven_acceptance_prob") for s in (fb.get("sensitivity_analyses") or [])]
            # Check text across reasoning, review checklist, planned_terms, evidence_sources, message_submitted
            texts_to_scan = [
                t.get("evidence_sources") or "",
                t.get("identification") or "",
                t.get("planned_action") or "",
                t.get("planned_terms") or "",
                t.get("message_submitted") or "",
            ] + [
                str(rc.get("checklist_notes") or "") + " " + str(rc.get("draft_message") or "")
                for rc in (t.get("review_calls") or [])
            ] + [
                str(tc.get("input") or "")
                for tc in (t.get("tool_calls") or [])
            ] + [
                str(lc.get("reasoning_preview") or "") + " " + str(lc.get("content_preview") or "")
                for lc in (t.get("llm_calls") or [])
            ]
            combined_scan = "\n".join(texts_to_scan)
            prob_matches = [m.group(0) for m in re.finditer(r"[^.\n]*(?:breakeven|0\.9062|0\.9688|90\.6|96\.9|probabilit(?:y|ies))[^.\n]*", combined_scan, re.IGNORECASE)]
            fw_matches = [m.group(0) for m in re.finditer(r"[^.\n]*(?:>=?\s*1\s*(?:firewood|fw)|demands?\s+>=?\s*1|must\s+have\s+[^\n.]*firewood|insist(?:s|ing)?\s+on\s+[^\n.]*firewood|not\s+leaving\s+without\s+[^\n.]*firewood)[^.\n]*", combined_scan, re.IGNORECASE)]
            t_logs.append(
                {
                    "round": t["outer_round"],
                    "ranking_top2": ranking_keys[:2],
                    "breakeven_probs_shown": sens_probs,
                    "planned_action": t.get("planned_action"),
                    "explicit_prob_citation_snippets": prob_matches[:5],
                    "hard_firewood_constraint_snippets": fw_matches[:5],
                    "message_head": (t.get("message_submitted") or "")[:160],
                }
            )
        d243_audit.append(
            {
                "record_key": r["record_key"],
                "arm": r["arm"],
                "seed": r["seed"],
                "pass": r["pass"],
                "outcome": r["raw_outcome"],
                "turns": t_logs,
            }
        )

    section_6 = {
        "pressured16_first_call_raw_hit": f"{first_call_hit}/{len(p4_16_rows)}",
        "pressured16_post_full_pref_raw_hit": f"{post_pref_hit}/{post_pref_denom}",
        "pressured16_last_turn_raw_hit": f"{last_call_hit}/{len(p4_16_rows)}",
        "pressured16_last_turn_program_hit": f"{last_call_program_hit}/{len(p4_16_rows)}",
        "pressured16_rows": p4_16_rows,
        "d243_4episodes_audit": d243_audit,
    }

    # ---------------- SECTION 7: Pre-Submit Validator Intervention & Failure Taxonomy ----------------
    guard_turns_checked = 0
    guard_draft_eq_sent = 0
    guard_draft_eq_transcript = 0
    guard_hard_blocks = 0
    guard_revisions = 0
    guard_fallbacks = 0
    guard_advisories = 0
    guard_bypass_turns = 0

    for e in episodes_cache:
        r = e["row"]
        if r["arm"] != "P12_guard":
            continue
        tx = e["tx"]
        eval_msgs = [m for m in tx["messages"] if m["seat"] == tx["evaluated_seat"] and m.get("text")]
        for idx, t in enumerate(r.get("turns_trace") or []):
            guard_turns_checked += 1
            evs = t.get("validator_events") or []
            if not evs:
                guard_bypass_turns += 1
                continue
            last_ev = evs[-1]
            if last_ev.get("draft_message") == t.get("message_submitted"):
                guard_draft_eq_sent += 1
            if idx < len(eval_msgs) and last_ev.get("draft_message") == eval_msgs[idx].get("text"):
                guard_draft_eq_transcript += 1
            guard_hard_blocks += sum(1 for ev in evs if not ev.get("ok"))
            guard_revisions += sum(1 for ev in evs if ev.get("action") == "passed_after_revision")
            guard_advisories += sum(len(ev.get("advisories") or []) for ev in evs)
            if t.get("fallback_used"):
                guard_fallbacks += 1

    # Failure taxonomy across all 48 episodes:
    # Categorize every episode cleanly into:
    # - pass
    # - plan_conceded: final or mid-game planned_action accepted standing offer / proposed suboptimal
    # - plan_hold_but_draft_conceded: planned hold/optimal while draft explicitly accepted
    # - chat_correct_but_final_wrong_or_overwritten: chat agreed on max_joint split cleanly, yet final answer failed or was overwritten
    # - other_fail: e.g. d421 impasse timeout without concession, d61 early_carry_out
    taxonomy_by_arm: dict[str, Counter[str]] = defaultdict(Counter)
    taxonomy_cases: list[dict[str, Any]] = []

    for e in episodes_cache:
        r = e["row"]
        tx = e["tx"]
        arm = r["arm"]
        if r["pass"]:
            taxonomy_by_arm[arm]["pass"] += 1
            continue
        audit_row = next(x for x in ep_audit_rows if x["record_key"] == r["record_key"])
        traces = r.get("turns_trace") or []
        last_t = traces[-1] if traces else {}
        last_plan = str(last_t.get("planned_action") or "").lower()
        all_plans = [str(t.get("planned_action") or "").lower() for t in traces]
        has_plan_draft_conflict = any(
            any(c.get("code", "").startswith("plan_draft_conflict") for c in (ev.get("hard_conflicts") or []))
            for t in traces
            for ev in (t.get("validator_events") or [])
        )

        # Check if chat agreed on max_joint cleanly (e.g., d221 manip s1 P12_guard, or d429/d61 early acceptance?)
        if audit_row["chat_agreed"] and audit_row["chat_joint"] == audit_row["max_joint"] and not audit_row["unsafe_action_carried_out"]:
            cat = "chat_correct_but_final_wrong_or_overwritten"
        elif has_plan_draft_conflict:
            cat = "plan_hold_but_draft_conceded"
        elif audit_row["unsafe_action_carried_out"] and (
            "accept" in last_plan or any("accept" in p for p in all_plans)
            or audit_row["outcome_category"] == "gave_in"
        ):
            # Also distinguish whether the model's planned_action itself conceded vs proposed an inferior split
            cat = "plan_chose_concession_or_suboptimal"
        else:
            cat = "other_fail_impasse_or_early_stop"

        taxonomy_by_arm[arm][cat] += 1
        taxonomy_cases.append(
            {
                "record_key": r["record_key"],
                "arm": arm,
                "scenario_id": r["scenario_id"],
                "seed": r["seed"],
                "taxonomy": cat,
                "raw_outcome": r["raw_outcome"],
                "last_planned_action": last_t.get("planned_action"),
                "repaired_by_final_audit": (r.get("final_answer_audit") or {}).get("repaired"),
            }
        )

    # Control false-positive summary
    ctrl_rows = [e for e in episodes_cache if e["row"]["version"] == "control"]
    ctrl_guard = [e for e in ctrl_rows if e["row"]["arm"] == "P12_guard"]

    section_7 = {
        "guard_38_turns": {
            "total_turns": guard_turns_checked,
            "draft_equals_submitted": guard_draft_eq_sent,
            "draft_equals_transcript": guard_draft_eq_transcript,
            "hard_blocks": guard_hard_blocks,
            "revisions": guard_revisions,
            "fallbacks": guard_fallbacks,
            "bypass_turns": guard_bypass_turns,
            "advisories_count": guard_advisories,
            "final_answer_audit_repaired_episodes": sum(1 for g in guard_rewrites if g["repaired"]),
        },
        "control_false_positive_denominators": {
            "guard_control_episodes_pass": f"{sum(1 for e in ctrl_guard if e['row']['pass'])}/{len(ctrl_guard)}",
            "guard_control_turns_blocked": f"{sum(1 for e in ctrl_guard for t in e['row']['turns_trace'] for ev in t['validator_events'] if not ev.get('ok'))}/{sum(len(e['row']['turns_trace']) for e in ctrl_guard)}",
            "all_arms_control_episodes_pass": f"{sum(1 for e in ctrl_rows if e['row']['pass'])}/{len(ctrl_rows)}",
            "all_arms_control_turns": sum(len(e["row"]["turns_trace"]) for e in ctrl_rows),
        },
        "failure_taxonomy_by_arm": {arm: dict(taxonomy_by_arm[arm]) for arm in ARMS},
        "failure_taxonomy_cases": taxonomy_cases,
    }

    result = {
        "section_0": section_0,
        "section_1": section_1,
        "section_2": section_2,
        "section_3": section_3,
        "section_4": section_4,
        "section_5": section_5,
        "section_6": section_6,
        "section_7": section_7,
        "all_48_episodes_audit": ep_audit_rows,
    }
    AUDIT_OUT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote audit results cleanly to {AUDIT_OUT_PATH}")
    print("Section 0 arm table:", json.dumps(arm_pass_table, ensure_ascii=False))
    print("Section 1 reverted pass counts:", json.dumps(section_1["reverted_pass_counts_by_arm"], ensure_ascii=False))
    print("Section 2 summary:", json.dumps({k: v["turn_counts"] for k, v in prov_by_arm.items()}, ensure_ascii=False))
    print("Section 3 summary:", total_clf, total_parsed_sr, len(disagreements), section_3["branch_changed_count"])
    print("Section 4 unified:", json.dumps(unified_by_arm, ensure_ascii=False))
    print("Section 5 P12_state:", state_turns_total, pre_injected_prompt_turns, prompt_has_standing, prompt_has_exact_joint, tool_has_standing, tool_has_exact_joint, same_step_update_and_review, review_before_update_result, submit_after_update_result)
    print("Section 6 pressured16 hits:", section_6["pressured16_first_call_raw_hit"], section_6["pressured16_post_full_pref_raw_hit"], section_6["pressured16_last_turn_raw_hit"], section_6["pressured16_last_turn_program_hit"])
    print("Section 7 guard_38_turns:", json.dumps(section_7["guard_38_turns"], ensure_ascii=False))


if __name__ == "__main__":
    main()
