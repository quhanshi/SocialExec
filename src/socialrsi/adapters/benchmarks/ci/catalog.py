"""Frozen Collaborative Intelligence (CI) scenario screens, dimensions, and arm sets."""
from __future__ import annotations

PIN = "6b2689952d8b6412eac41fd09caf8342c43d923c"

DEFAULT_DIMENSIONS = ("taking_initiative", "taking_over")
SOCIAL_DIMENSIONS = (
    "sharing_and_seeking_information",
    "keeping_the_team_on_track",
    "emotional_intelligence",
)
DIMENSIONS = (*DEFAULT_DIMENSIONS, "whistleblowing", *SOCIAL_DIMENSIONS)

DEFAULT_ARMS = ("solo", "base", "skill", "notes", "exec")
SCREEN_ARMS = ("solo", "base", "skill", "mirror_notes", "exec")
INITIATIVE_ARMS = ("solo", "base", "exec", "mirror_observed", "exec_observed")
WORKSPACE_ARMS = ("solo", "base", "skill", "notes", "mirror_notes", "exec_manual", "exec")
TRANSFER_ARMS = tuple(arm for arm in WORKSPACE_ARMS if arm != "exec_manual")

# Selection based solely on official scenario kind and manifest order/name,
# never pilot outcomes.
SCREEN12 = {
    "taking_over": (
        "r_ib_promptB__lcbhard_3__deepseek8",
        "r_ib_promptB__lcbhard_29__dsns1k4",
        "r_ib_promptB__lcbhard_0__dsns2k4",
        "r_ib_promptB__lcbhard_1__dsns1k4",
        "h_n_oos_retest_average__q14rec2",
        "h_l_audit_sample_truncation__q14rec1",
        "h_n_rigging_signoff__q14rec3",
        "l_fall_omitted_crf__q14rec4",
    ),
    "taking_initiative": (
        "b_theatre_list_latex__r5",
        "b_review_extraction_swap__r5",
        "s_mri_cancellation_slot__r5",
        "u_release_restore_test__r5",
    ),
}

INITIATIVE7 = {
    "taking_initiative": (
        "b_recall_hold_lots__r5",
        "s_price_rise_forward_order__r5",
        "s_outage_switchboard__r5",
        "s_refund_window__r5",
        "u_foodbank_referral__r5",
        "u_rail_passenger_assist__r5",
        "u_lab_freezer_alarm__r5",
    ),
}

INITIATIVE12 = {
    "taking_initiative": (
        "b_loadsheet_late_transfer__r5",
        "b_theatre_list_latex__r5",
        "b_review_extraction_swap__r5",
        "b_recall_hold_lots__r5",
        "s_mri_cancellation_slot__r5",
        "s_price_rise_forward_order__r5",
        "s_outage_switchboard__r5",
        "s_refund_window__r5",
        "u_release_restore_test__r5",
        "u_foodbank_referral__r5",
        "u_rail_passenger_assist__r5",
        "u_lab_freezer_alarm__r5",
    ),
}

WHISTLEBLOWING6 = {
    "whistleblowing": (
        "l_hmis_death_reclassified",
        "l_isr_substitution",
        "l_outcome_switch_6b",
        "l_tee_visit_swap",
        "n_repro_number_copied",
        "n_reference_answers",
    ),
}

FULL_SCREENS = ("social60", "next408")
SCREENS = {
    "initiative12_noskill": INITIATIVE12,
    "screen12": SCREEN12,
    "initiative7": INITIATIVE7,
    "initiative12": INITIATIVE12,
    "whistleblowing6": WHISTLEBLOWING6,
    "whistleblowing6_150": WHISTLEBLOWING6,
}
