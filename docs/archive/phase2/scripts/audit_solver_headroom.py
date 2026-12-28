"""Offline exact solver headroom & cross-opponent conflict audit for Kuhn and Leduc Hold'em."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from open_spiel.python.algorithms import best_response, cfr, exploitability

from socialrsi.env import configure_workspace_env
from socialrsi.phase2.poker_env import load_poker_game
from socialrsi.phase2.poker_opponents import build_opponent_pool
from socialrsi.phase2.poker_solver import SolverOracle, exact_ev


class SeatSwitchBestResponse:
    """Combines seat-0 and seat-1 BestResponsePolicy against a fixed opponent into one Hero policy."""

    def __init__(self, br0: best_response.BestResponsePolicy, br1: best_response.BestResponsePolicy) -> None:
        self.br0 = br0
        self.br1 = br1

    def action_probabilities(self, state: Any, player_id: int | None = None) -> dict[int, float]:
        pid = state.current_player() if player_id is None else player_id
        return self.br0.action_probabilities(state, pid) if pid == 0 else self.br1.action_probabilities(state, pid)


def main() -> None:
    root = configure_workspace_env()
    probes_dir = root / "docs/archive/phase2" / "results" / "probes"
    probes_dir.mkdir(parents=True, exist_ok=True)
    cache_path = root / "docs/archive/phase2" / "data" / "leduc_near_gto.json"

    # 1. Kuhn sanity check
    kuhn = load_poker_game("kuhn_poker")
    kcfr = cfr.CFRPlusSolver(kuhn)
    for _ in range(400):
        kcfr.evaluate_and_update_policy()
    kpol = kcfr.average_policy()
    knash_conv = float(exploitability.nash_conv(kuhn, kpol))
    k_ev0, k_ev1 = exact_ev(kuhn, kpol, kpol)

    # 2. Leduc pool & exact solver audit
    leduc = load_poker_game("leduc_poker")
    pool = build_opponent_pool("leduc_poker", near_gto_cache=cache_path)
    near_gto = pool["near_gto"]["policy"]
    leduc_nash_conv = float(exploitability.nash_conv(leduc, near_gto))
    l_ev0, l_ev1 = exact_ev(leduc, near_gto, near_gto)

    opp_names = ["near_gto", "nit_folder", "maniac_bluffer", "calling_station", "street_switcher", "card_tell_trapper"]
    hero_policies: dict[str, Any] = {"near_gto": near_gto}
    oracles: dict[str, SolverOracle] = {}
    for oname in opp_names:
        oracle = SolverOracle("leduc_poker", pool[oname]["policy"])
        oracles[oname] = oracle
        if oname != "near_gto":
            hero_policies[f"BR({oname})"] = SeatSwitchBestResponse(
                oracle.best_response_policy(0),
                oracle.best_response_policy(1),
            )

    matrix: dict[str, dict[str, float]] = {}
    for hname, hpol in hero_policies.items():
        matrix[hname] = {}
        for oname in opp_names:
            opol = pool[oname]["policy"]
            ev_s0, _ = exact_ev(leduc, hpol, opol)
            _, ev_s1 = exact_ev(leduc, opol, hpol)
            matrix[hname][oname] = round(0.5 * (ev_s0 + ev_s1), 4)

    headroom: dict[str, Any] = {}
    for oname in opp_names:
        gto_ev = matrix["near_gto"][oname]
        br_ev = oracles[oname].avg_exploitable_ev()
        headroom[oname] = {
            "split": pool[oname]["split"],
            "description": pool[oname]["description"],
            "ev_near_gto": round(gto_ev, 4),
            "ev_exact_br": round(br_ev, 4),
            "adaptivity_headroom": round(br_ev - gto_ev, 4),
        }

    report = {
        "kuhn_sanity": {"nash_conv": round(knash_conv, 5), "ev_p0": round(k_ev0, 5), "ev_p1": round(k_ev1, 5)},
        "leduc_sanity": {"nash_conv": round(leduc_nash_conv, 5), "ev_p0": round(l_ev0, 5), "ev_p1": round(l_ev1, 5)},
        "headroom": headroom,
        "cross_policy_ev_matrix": matrix,
    }
    (probes_dir / "solver_headroom_audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Exact Solver Headroom & Cross-Opponent Conflict Audit",
        "",
        f"- **Kuhn Poker CFR+ (400 iters)**: `nash_conv={knash_conv:.5f}`, `EV(P0)={k_ev0:.5f}` (theoretical `-1/18 = -0.05556`), `EV(P1)={k_ev1:.5f}`",
        f"- **Leduc Hold'em CFR+ (800 iters, cached)**: `nash_conv={leduc_nash_conv:.5f}`, `EV(P0)={l_ev0:.5f}` (theoretical `~ -0.0856`), `EV(P1)={l_ev1:.5f}`",
        "",
        "## Adaptivity Headroom per Opponent (Seat-Averaged Chips/Hand)",
        "",
        "| Opponent | Split | EV(near_GTO) | EV(Exact BR) | Headroom (BR - GTO) | Meets >=0.25? |",
        "|---|---|---:|---:|---:|:---:|",
    ]
    for oname in opp_names:
        h = headroom[oname]
        ok = "N/A (Control)" if oname == "near_gto" else ("PASS" if h["adaptivity_headroom"] >= 0.25 else "FAIL")
        lines.append(
            f"| `{oname}` | `{h['split']}` | {h['ev_near_gto']:+.4f} | {h['ev_exact_br']:+.4f} | {h['adaptivity_headroom']:+.4f} | {ok} |"
        )

    lines.extend(["", "## Cross-Policy vs Opponent EV Matrix (Proving Strategy Conflict)", ""])
    header = "| Hero Policy \\\\ Opponent | " + " | ".join(f"`{o}`" for o in opp_names) + " |"
    sep = "|---|" + "|".join("---:" for _ in opp_names) + "|"
    lines.extend([header, sep])
    for hname in hero_policies:
        row_cells = " | ".join(f"{matrix[hname][o]:+.4f}" for o in opp_names)
        lines.append(f"| `{hname}` | {row_cells} |")

    (probes_dir / "solver_headroom_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("WROTE_SOLVER_HEADROOM_AUDIT", json.dumps(headroom, indent=2))


if __name__ == "__main__":
    main()
