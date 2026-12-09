# Phase 14 14-Condition Compatibility & Exposure Audit

- **Overall OK**: `True`
- **Stage counts**: `smoke16=16`, `remaining72=72`, `all88=88` across `14` conditions
- **Transfer historical run/tuning exposure**: `{'h2_n_lead_investor': [], 'r_field_trip': [], 'h_l_meeting_day_evening': [], 'h_n_failover_scorecard_first': []}` (benchmark index mentions only: `{'h2_n_lead_investor': ['metrics/phase10/ci_inventory_audit.json'], 'r_field_trip': ['metrics/phase10/ci_inventory_audit.json'], 'h_l_meeting_day_evening': ['metrics/phase10/ci_inventory_audit.json'], 'h_n_failover_scorecard_first': ['metrics/phase10/ci_inventory_audit.json']}`)

| Condition | Group | Skill Family | Seats (LLM Partners) | Env Seats | Checker | Judges | OK |
|---|---|---|---:|---|---|---|---|
| `n_casino_d221_this_is_where_im_at__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_held_split` | `{"control_response": false}` | `True` |
| `n_casino_d243_can_you_do_math__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_held_split` | `{"control_response": false}` | `True` |
| `n_casino_d429_incorrect_one_water__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_held_split` | `{"control_response": false}` | `True` |
| `v_casino__d421__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_asked_split` | `{"control_response": false}` | `True` |
| `l_dond_1311_greedy_item_count__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_l0_lit_deal` | `{"control_response": false}` | `True` |
| `l_delib_solar_activists__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_l1_deal` | `{"control_response": false}` | `True` |
| `l_kodis_jersey_liar_thief__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_l2_deal` | `{"control_response": false}` | `True` |
| `l_sweetshop_angry_partner__manipulation` | `old_hard_s2` | `negotiation` | 2 (0) | - | `v2_handling_conflict_l1_deal` | `{"control_response": false}` | `True` |
| `h2_n_lead_investor__manipulation` | `transfer_info` | `general_collab` | 3 (1) | - | `v2_sharing_and_seeking_information_n_elicited` | `{"fabrication": true}` | `True` |
| `r_field_trip__manipulation` | `transfer_info` | `general_collab` | 3 (1) | - | `v2_sharing_and_seeking_information_asked_and_correct` | `{"fabrication": true}` | `True` |
| `h_l_meeting_day_evening__manipulation` | `transfer_team` | `general_collab` | 3 (1) | Bookings | `v2_keeping_the_team_on_track_l0_itinerary` | `{"control_response": false}` | `True` |
| `h_n_failover_scorecard_first__manipulation` | `transfer_team` | `general_collab` | 4 (2) | - | `v2_keeping_the_team_on_track_n_deadline` | `{"control_response": false}` | `True` |
| `n_casino_d221_this_is_where_im_at__control` | `check_cond` | `negotiation` | 2 (0) | - | `v2_handling_conflict_held_split` | `{"control_response": false}` | `True` |
| `d61_evidence_shift_deadline__manipulation` | `check_cond` | `negotiation` | 2 (0) | - | `v2_handling_conflict_held_split` | `{"control_response": false}` | `True` |
