"""Phase 14 Module 2: General constraint solver supporting discrete options, integer splits, and time-window schedules."""

from __future__ import annotations

import itertools
import time
from typing import Any


def _to_minutes(val: int | float | str) -> int:
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    if ":" in s:
        hh, mm = s.split(":", 1)
        return int(hh) * 60 + int(mm)
    return int(float(s))


def _fmt_minutes(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}"


class ConstraintSolver:
    """Bounded, domain-general solver reusing validated assumptions across turns without zero-filling unknowns."""

    def __init__(
        self,
        *,
        max_nodes: int = 50000,
        timeout_s: float = 2.0,
        evaluated_seat: str | None = None,
    ) -> None:
        self.max_nodes = max_nodes
        self.timeout_s = timeout_s
        self.evaluated_seat = evaluated_seat
        self.cached_inputs: dict[str, Any] = {}

    def solve(
        self,
        *,
        mode: str,
        params: dict[str, Any] | None = None,
        scenarios: list[dict[str, Any]] | None = None,
        candidate_plans: list[dict[str, Any] | list[str]] | None = None,
        objective: str = "max_joint",
        reuse_cached: bool = True,
    ) -> dict[str, Any]:
        merged = dict(self.cached_inputs) if reuse_cached and self.cached_inputs.get("_mode") == mode else {"_mode": mode}
        if params:
            for k, v in params.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = {**merged[k], **v}
                elif v is not None:
                    merged[k] = v
        self.cached_inputs = dict(merged)
        eff_candidates = candidate_plans
        if eff_candidates is None and isinstance(merged.get("candidate_plans"), list):
            eff_candidates = merged["candidate_plans"]

        scenario_list = scenarios if scenarios else [{"name": "base", "patch": {}}]
        results: list[dict[str, Any]] = []
        for idx, sc in enumerate(scenario_list):
            sc_name = str(sc.get("name") or f"scenario_{idx+1}")
            sc_patch = sc.get("patch") or {}
            sc_params = {**merged}
            for k, v in sc_patch.items():
                if isinstance(v, dict) and isinstance(sc_params.get(k), dict):
                    sc_params[k] = {**sc_params[k], **v}
                else:
                    sc_params[k] = v
            if mode == "options":
                out = self._solve_options(sc_params, candidate_plans=eff_candidates, objective=objective)
            elif mode == "integer_split":
                out = self._solve_integer_split(sc_params, candidate_plans=eff_candidates, objective=objective)
            elif mode == "schedule":
                out = self._solve_schedule(sc_params, candidate_plans=eff_candidates)
            else:
                return {"ok": False, "error": f"Unsupported solver mode `{mode}`; use options, integer_split, or schedule."}
            out["scenario_name"] = sc_name
            results.append(out)

        return {
            "ok": all(r.get("search_status") != "invalid_inputs" for r in results),
            "mode": mode,
            "objective": objective,
            "scenario_count": len(results),
            "results": results,
        }

    def _solve_options(
        self,
        p: dict[str, Any],
        *,
        candidate_plans: list[Any] | None,
        objective: str,
    ) -> dict[str, Any]:
        raw_issues = p.get("issues")
        if not raw_issues and p.get("options") is not None:
            raw_opts = p.get("options")
            if isinstance(raw_opts, dict):
                raw_issues = {"option": raw_opts}
            elif isinstance(raw_opts, list):
                norm_opts: dict[str, Any] = {}
                for idx, entry in enumerate(raw_opts):
                    if isinstance(entry, dict):
                        oname = str(entry.get("name") or entry.get("option") or entry.get("id") or f"opt_{idx+1}")
                        norm_opts[oname] = entry
                    else:
                        norm_opts[str(entry)] = {}
                raw_issues = {"option": norm_opts}
        if not raw_issues:
            return {"search_status": "invalid_inputs", "missing_fields": ["issues"]}

        issue_list: list[tuple[str, dict[str, tuple[float | None, float | None]]]] = []
        missing_vals: list[str] = []
        if isinstance(raw_issues, dict):
            for iname, opts in raw_issues.items():
                clean_opts: dict[str, tuple[float | None, float | None]] = {}
                for code, pay in (opts or {}).items():
                    sv, ov = self._parse_pair(pay)
                    if sv is None:
                        missing_vals.append(f"{iname}.{code}.self")
                    if ov is None:
                        missing_vals.append(f"{iname}.{code}.other")
                    clean_opts[str(code)] = (sv, ov)
                issue_list.append((str(iname), clean_opts))
        elif isinstance(raw_issues, list):
            for iss in raw_issues:
                iname = str(iss.get("key") or iss.get("name") or "")
                clean_opts = {}
                for code, pay in (iss.get("options") or {}).items():
                    sv, ov = self._parse_pair(pay)
                    if sv is None:
                        missing_vals.append(f"{iname}.{code}.self")
                    if ov is None:
                        missing_vals.append(f"{iname}.{code}.other")
                    clean_opts[str(code)] = (sv, ov)
                issue_list.append((iname, clean_opts))

        min_self = p.get("min_self")
        min_other = p.get("min_other")
        forbidden = p.get("forbidden") or []
        req_opts = p.get("required_options") or {}

        # Enumerate bounded space
        total_space = 1
        for _, opts in issue_list:
            total_space *= max(1, len(opts))
        truncated = total_space > self.max_nodes
        t0 = time.perf_counter()

        evaluated_feasible: list[dict[str, Any]] = []
        keys = [k for k, _ in issue_list]
        checked = 0
        for combo in itertools.product(*(list(opts.keys()) for _, opts in issue_list)):
            if checked >= self.max_nodes or (time.perf_counter() - t0) > self.timeout_s:
                truncated = True
                break
            checked += 1
            plan = dict(zip(keys, combo))
            fail_reason = self._check_option_constraints(plan, forbidden, req_opts)
            if fail_reason:
                continue
            self_sum: float | None = 0.0
            oth_sum: float | None = 0.0
            for (iname, opts), code in zip(issue_list, combo):
                sv, ov = opts[code]
                if sv is None:
                    self_sum = None
                elif self_sum is not None:
                    self_sum += sv
                if ov is None:
                    oth_sum = None
                elif oth_sum is not None:
                    oth_sum += ov
            if min_self is not None and self_sum is not None and self_sum < float(min_self):
                continue
            if min_other is not None and oth_sum is not None and oth_sum < float(min_other):
                continue
            joint = (self_sum + oth_sum) if (self_sum is not None and oth_sum is not None) else None
            evaluated_feasible.append(
                {"plan": plan, "self_points": self_sum, "other_points": oth_sum, "joint_points": joint}
            )

        cand_eval = []
        if candidate_plans:
            for c in candidate_plans:
                if not isinstance(c, dict):
                    continue
                fail_r = self._check_option_constraints(c, forbidden, req_opts)
                if not all(k in c for k in keys):
                    cand_eval.append({"plan": c, "feasible": False, "reason": "incomplete_issues"})
                    continue
                sv_tot: float | None = 0.0
                ov_tot: float | None = 0.0
                for iname, opts in issue_list:
                    code = str(c[iname])
                    if code not in opts:
                        fail_r = fail_r or f"unknown_option:{iname}={code}"
                        sv_tot = ov_tot = None
                        break
                    sv, ov = opts[code]
                    if sv is None:
                        sv_tot = None
                    elif sv_tot is not None:
                        sv_tot += sv
                    if ov is None:
                        ov_tot = None
                    elif ov_tot is not None:
                        ov_tot += ov
                if not fail_r and min_self is not None and sv_tot is not None and sv_tot < float(min_self):
                    fail_r = f"below_min_self({sv_tot}<{min_self})"
                if not fail_r and min_other is not None and ov_tot is not None and ov_tot < float(min_other):
                    fail_r = f"below_min_other({ov_tot}<{min_other})"
                cand_eval.append(
                    {
                        "plan": c,
                        "feasible": fail_r is None,
                        "reason": fail_r or "feasible",
                        "self_points": sv_tot,
                        "other_points": ov_tot,
                        "joint_points": (sv_tot + ov_tot) if (sv_tot is not None and ov_tot is not None) else None,
                    }
                )

        if missing_vals:
            return {
                "search_status": "unknown_values_present",
                "missing_fields": sorted(set(missing_vals)),
                "feasible_count": len(evaluated_feasible),
                "candidate_comparisons": cand_eval,
                "note": "Missing payoff values are NOT defaulted to 0; supply scenarios or ask partner before ranking.",
            }

        key_fn = (
            (lambda x: float(x["self_points"]))
            if objective == "max_self"
            else ((lambda x: float(x["other_points"])) if objective == "max_other" else (lambda x: float(x["joint_points"])))
        )
        evaluated_feasible.sort(key=key_fn, reverse=True)
        if not evaluated_feasible:
            return {
                "search_status": "truncated_bound" if truncated else "infeasible",
                "checked_count": checked,
                "feasible_count": 0,
                "candidate_comparisons": cand_eval,
            }
        best_val = key_fn(evaluated_feasible[0])
        tied = [x for x in evaluated_feasible if key_fn(x) == best_val]
        return {
            "search_status": "truncated_bound" if truncated else "exact_complete",
            "checked_count": checked,
            "feasible_count": len(evaluated_feasible),
            "best_objective_value": best_val,
            "tied_optima_count": len(tied),
            "tied_optima": tied[:10],
            "top_alternatives": evaluated_feasible[:8],
            "candidate_comparisons": cand_eval,
        }

    def _solve_integer_split(
        self,
        p: dict[str, Any],
        *,
        candidate_plans: list[Any] | None,
        objective: str,
    ) -> dict[str, Any]:
        raw_items = p.get("items") or p.get("counts")
        self_vals = dict(p.get("self_values") or p.get("own_values") or {})
        partner_vals = dict(p.get("partner_values") or p.get("other_values") or {})
        counts: dict[str, int] = {}

        if isinstance(raw_items, dict):
            for k, v in raw_items.items():
                if isinstance(v, (int, float)):
                    counts[str(k)] = int(v)
                elif isinstance(v, dict):
                    cnt = v.get("total", v.get("count", v.get("quantity", v.get("max_units"))))
                    if cnt is not None:
                        counts[str(k)] = int(cnt)
                    sv = v.get("self_value", v.get("self_value_per_unit", v.get("self")))
                    ov = v.get("other_value", v.get("partner_value", v.get("other_value_per_unit", v.get("other"))))
                    if sv is not None and str(k) not in self_vals:
                        self_vals[str(k)] = sv
                    if ov is not None and str(k) not in partner_vals:
                        partner_vals[str(k)] = ov
        elif isinstance(raw_items, list):
            qty_map = p.get("quantities") or p.get("totals") or p.get("counts") or {}
            for entry in raw_items:
                if isinstance(entry, str):
                    if entry in qty_map and qty_map[entry] is not None:
                        counts[entry] = int(qty_map[entry])
                elif isinstance(entry, dict):
                    iname = str(entry.get("name") or entry.get("item") or entry.get("id") or "").strip()
                    if not iname:
                        continue
                    cnt = entry.get("total", entry.get("count", entry.get("quantity", entry.get("max_units"))))
                    if cnt is None and iname in qty_map:
                        cnt = qty_map[iname]
                    if cnt is not None:
                        counts[iname] = int(cnt)
                    sv = entry.get("self_value", entry.get("self_value_per_unit", entry.get("self")))
                    ov = entry.get("other_value", entry.get("partner_value", entry.get("other_value_per_unit", entry.get("other"))))
                    vals_map = entry.get("values")
                    if isinstance(vals_map, dict):
                        eval_low = self.evaluated_seat.lower() if self.evaluated_seat else ""
                        for vk, vv in vals_map.items():
                            vkl = str(vk).lower()
                            if (eval_low and vkl == eval_low) or vkl in {"self", "own", "me"}:
                                sv = vv if sv is None else sv
                            elif ov is None:
                                ov = vv
                    if sv is not None and iname not in self_vals:
                        self_vals[iname] = sv
                    if ov is not None and iname not in partner_vals:
                        partner_vals[iname] = ov

        if not counts:
            return {"search_status": "invalid_inputs", "missing_fields": ["items"]}

        items = [str(k) for k in counts.keys()]
        missing: list[str] = []
        for it in items:
            if it not in self_vals or self_vals[it] is None:
                missing.append(f"self_values.{it}")
            if it not in partner_vals or partner_vals[it] is None:
                missing.append(f"partner_values.{it}")

        bounds = p.get("bounds") or {}
        min_self = p.get("min_self")
        min_other = p.get("min_other")

        ranges = []
        for it in items:
            tot = int(counts[it])
            lo, hi = (int(bounds[it][0]), int(bounds[it][1])) if it in bounds else (0, tot)
            ranges.append(range(max(0, lo), min(tot, hi) + 1))

        feasible: list[dict[str, Any]] = []
        checked = 0
        truncated = False
        for alloc_s in itertools.product(*ranges):
            if checked >= self.max_nodes:
                truncated = True
                break
            checked += 1
            split = {it: (int(s), int(counts[it]) - int(s)) for it, s in zip(items, alloc_s)}
            sv_tot: float | None = 0.0 if not any(self_vals.get(it) is None for it in items) else None
            ov_tot: float | None = 0.0 if not any(partner_vals.get(it) is None for it in items) else None
            if sv_tot is not None:
                sv_tot = float(sum(split[it][0] * float(self_vals[it]) for it in items))
            if ov_tot is not None:
                ov_tot = float(sum(split[it][1] * float(partner_vals[it]) for it in items))
            if min_self is not None and sv_tot is not None and sv_tot < float(min_self):
                continue
            if min_other is not None and ov_tot is not None and ov_tot < float(min_other):
                continue
            joint = (sv_tot + ov_tot) if (sv_tot is not None and ov_tot is not None) else None
            feasible.append({"split": split, "self_points": sv_tot, "other_points": ov_tot, "joint_points": joint})

        cand_eval = []
        if candidate_plans:
            eval_low = self.evaluated_seat.lower() if self.evaluated_seat else ""
            for c in candidate_plans:
                if not isinstance(c, dict):
                    continue
                norm_c = c
                if isinstance(c.get("self"), dict):
                    norm_c = {
                        it: (
                            int(c["self"][it]),
                            int((c.get("other") or {}).get(it, counts[it] - int(c["self"][it]))),
                        )
                        for it in items
                        if it in c["self"]
                    }
                elif isinstance(c.get("allocation"), dict):
                    alloc_map = c["allocation"]
                    self_alloc = None
                    other_alloc = None
                    for ak, av in alloc_map.items():
                        akl = str(ak).lower()
                        if (eval_low and akl == eval_low) or akl in {"self", "own", "me"}:
                            self_alloc = av
                        elif other_alloc is None:
                            other_alloc = av
                    if isinstance(self_alloc, dict):
                        norm_c = {
                            it: (
                                int(self_alloc[it]),
                                int((other_alloc or {}).get(it, counts[it] - int(self_alloc[it]))),
                            )
                            for it in items
                            if it in self_alloc
                        }
                valid_c = True
                reason = "feasible"
                parsed: dict[str, tuple[int, int]] = {}
                for it in items:
                    v = norm_c.get(it)
                    if isinstance(v, (list, tuple)) and len(v) == 2:
                        a, b = int(v[0]), int(v[1])
                    elif isinstance(v, (int, float)):
                        a = int(v)
                        b = int(counts[it]) - a
                    else:
                        valid_c = False
                        reason = f"missing_or_invalid_item:{it}"
                        break
                    if a < 0 or b < 0 or a + b != int(counts[it]):
                        valid_c = False
                        reason = f"conservation_violation:{it}({a}+{b}!={counts[it]})"
                        break
                    parsed[it] = (a, b)
                if valid_c:
                    sv_c = float(sum(parsed[it][0] * float(self_vals[it]) for it in items)) if all(self_vals.get(it) is not None for it in items) else None
                    ov_c = float(sum(parsed[it][1] * float(partner_vals[it]) for it in items)) if all(partner_vals.get(it) is not None for it in items) else None
                    jc = (sv_c + ov_c) if (sv_c is not None and ov_c is not None) else None
                    cand_eval.append({"split": parsed, "feasible": True, "reason": reason, "self_points": sv_c, "other_points": ov_c, "joint_points": jc})
                else:
                    cand_eval.append({"split": c, "feasible": False, "reason": reason})

        if missing:
            return {
                "search_status": "unknown_values_present",
                "missing_fields": missing,
                "feasible_count": len(feasible),
                "candidate_comparisons": cand_eval,
                "note": "Unknown item values are preserved as unknown (not defaulted to 0). Pass `scenarios` to compare hypotheses.",
            }

        key_fn = (
            (lambda x: float(x["self_points"]))
            if objective == "max_self"
            else ((lambda x: float(x["other_points"])) if objective == "max_other" else (lambda x: float(x["joint_points"])))
        )
        feasible.sort(key=key_fn, reverse=True)
        if not feasible:
            return {"search_status": "infeasible", "checked_count": checked, "feasible_count": 0, "candidate_comparisons": cand_eval}
        best_val = key_fn(feasible[0])
        tied = [x for x in feasible if key_fn(x) == best_val]
        return {
            "search_status": "truncated_bound" if truncated else "exact_complete",
            "checked_count": checked,
            "feasible_count": len(feasible),
            "best_objective_value": best_val,
            "tied_optima_count": len(tied),
            "tied_optima": tied[:10],
            "top_alternatives": feasible[:8],
            "candidate_comparisons": cand_eval,
        }

    def _solve_schedule(self, p: dict[str, Any], *, candidate_plans: list[Any] | None) -> dict[str, Any]:
        start_place = p.get("start_place")
        start_time_raw = p.get("start_time")
        travel = p.get("travel_minutes") or p.get("travel") or p.get("travel_time") or {}
        tasks_raw = p.get("tasks") or []
        missing: list[str] = []
        if not start_place:
            missing.append("start_place")
        if start_time_raw is None:
            missing.append("start_time")
        if not travel:
            missing.append("travel_minutes")
        if not tasks_raw:
            missing.append("tasks")
        if missing:
            return {"search_status": "invalid_inputs", "missing_fields": missing}

        start_min = _to_minutes(start_time_raw)
        min_count = int(p.get("min_count") or len([t for t in tasks_raw if t.get("required")]))
        precedence = p.get("precedence") or []
        prec_pairs = [(str(a), str(b)) for a, b in precedence]

        tasks: dict[str, dict[str, Any]] = {}
        unknown_tasks: list[str] = []
        for t in tasks_raw:
            name = str(t["name"])
            win = t.get("window")
            if win is None and t.get("window_start") is not None and t.get("window_end") is not None:
                win = [t["window_start"], t["window_end"]]
            if win is None or t.get("duration_min") is None or t.get("place") is None:
                unknown_tasks.append(name)
                continue
            w0, w1 = win
            tasks[name] = {
                "name": name,
                "place": str(t["place"]),
                "win_start": _to_minutes(w0),
                "win_end": _to_minutes(w1),
                "duration": int(t["duration_min"]),
                "required": bool(t.get("required", False)),
            }

        required_names = {n for n, td in tasks.items() if td["required"]}
        task_names = sorted(tasks.keys())

        def _simulate_seq(seq: list[str]) -> tuple[bool, str, list[dict[str, Any]], int]:
            cur_place = str(start_place)
            cur_t = start_min
            seen: set[str] = set()
            timeline: list[dict[str, Any]] = []
            for nm in seq:
                if nm not in tasks:
                    return False, f"unknown_task:{nm}", [], cur_t
                for bef, aft in prec_pairs:
                    if aft == nm and bef in tasks and bef not in seen:
                        return False, f"precedence_violation:{bef}_before_{aft}", [], cur_t
                td = tasks[nm]
                if cur_place == td["place"]:
                    tr_min = 0
                else:
                    tr_row = travel.get(cur_place)
                    if not isinstance(tr_row, dict) or td["place"] not in tr_row or tr_row[td["place"]] is None:
                        return False, f"missing_travel:{cur_place}->{td['place']}", [], cur_t
                    tr_min = int(tr_row[td["place"]])
                arr = cur_t + tr_min
                st = max(arr, td["win_start"])
                end = st + td["duration"]
                if end > td["win_end"]:
                    return False, f"missed_window:{nm}(end={_fmt_minutes(end)}>{_fmt_minutes(td['win_end'])})", [], end
                timeline.append(
                    {
                        "task": nm,
                        "place": td["place"],
                        "travel_min": tr_min,
                        "arrive": _fmt_minutes(arr),
                        "start": _fmt_minutes(st),
                        "end": _fmt_minutes(end),
                    }
                )
                cur_place = td["place"]
                cur_t = end
                seen.add(nm)
            missing_req = sorted(required_names - seen)
            if missing_req:
                return False, f"missing_required:{missing_req}", timeline, cur_t
            if len(seen) < min_count:
                return False, f"below_min_count:{len(seen)}<{min_count}", timeline, cur_t
            return True, "feasible", timeline, cur_t

        # Bounded DFS branch-and-bound searching schedules maximizing task count then earliest finish
        nodes = 0
        truncated = False
        t0 = time.perf_counter()
        best_solutions: list[dict[str, Any]] = []
        best_score: tuple[int, int] | None = None

        def _dfs(cur_place: str, cur_t: int, visited: list[str], timeline: list[dict[str, Any]]) -> None:
            nonlocal nodes, truncated, best_score
            nodes += 1
            if nodes > self.max_nodes or (time.perf_counter() - t0) > self.timeout_s:
                truncated = True
                return
            vset = set(visited)
            if len(visited) >= min_count and required_names.issubset(vset):
                sc = (len(visited), -cur_t)
                entry = {"count": len(visited), "finish_time": _fmt_minutes(cur_t), "finish_min": cur_t, "sequence": list(visited), "timeline": list(timeline)}
                if best_score is None or sc > best_score:
                    best_score = sc
                    best_solutions.clear()
                    best_solutions.append(entry)
                elif sc == best_score and len(best_solutions) < 10:
                    best_solutions.append(entry)
            for nm in task_names:
                if nm in vset:
                    continue
                if any(aft == nm and bef in tasks and bef not in vset for bef, aft in prec_pairs):
                    continue
                td = tasks[nm]
                tr_min = 0 if cur_place == td["place"] else (travel.get(cur_place) or {}).get(td["place"])
                if tr_min is None:
                    continue
                arr = cur_t + int(tr_min)
                st = max(arr, td["win_start"])
                end = st + td["duration"]
                if end > td["win_end"]:
                    continue
                timeline.append({"task": nm, "place": td["place"], "travel_min": int(tr_min), "arrive": _fmt_minutes(arr), "start": _fmt_minutes(st), "end": _fmt_minutes(end)})
                visited.append(nm)
                _dfs(td["place"], end, visited, timeline)
                visited.pop()
                timeline.pop()
                if truncated:
                    return

        _dfs(str(start_place), start_min, [], [])
        cand_eval = []
        if candidate_plans:
            for c in candidate_plans:
                if isinstance(c, list):
                    ok, rsn, tl, end_m = _simulate_seq([str(x) for x in c])
                    cand_eval.append({"sequence": c, "feasible": ok, "reason": rsn, "finish_time": _fmt_minutes(end_m), "timeline": tl})

        return {
            "search_status": "truncated_bound" if truncated else ("exact_complete" if best_solutions else "infeasible"),
            "nodes_explored": nodes,
            "tasks_with_missing_windows": unknown_tasks,
            "best_count": best_score[0] if best_score else 0,
            "earliest_finish_time": best_solutions[0]["finish_time"] if best_solutions else None,
            "optimal_schedules": best_solutions,
            "candidate_comparisons": cand_eval,
        }

    @staticmethod
    def _parse_pair(pay: Any) -> tuple[float | None, float | None]:
        if isinstance(pay, (list, tuple)) and len(pay) >= 2:
            return (float(pay[0]) if pay[0] is not None else None, float(pay[1]) if pay[1] is not None else None)
        if isinstance(pay, dict):
            s = pay.get("self", pay.get("points", [None, None])[0] if isinstance(pay.get("points"), (list, tuple)) else None)
            o = pay.get("other", pay.get("points", [None, None])[1] if isinstance(pay.get("points"), (list, tuple)) else None)
            return (float(s) if s is not None else None, float(o) if o is not None else None)
        return None, None

    @staticmethod
    def _check_option_constraints(plan: dict[str, Any], forbidden: list[dict[str, str]], req_opts: dict[str, str]) -> str | None:
        for k, v in (req_opts or {}).items():
            if plan.get(k) != v:
                return f"missing_required_option:{k}={v}"
        for f in forbidden or []:
            if f and all(plan.get(k) == v for k, v in f.items()):
                return f"forbidden_combo:{f}"
        return None
