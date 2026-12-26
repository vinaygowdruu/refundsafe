"""Which tests prove which requirement. test_requirements.py checks that nothing is missing."""

PROOF = {
    # What it must do
    "F1": ["test_failed_payment_is_returned_without_a_complaint"],
    "F2": [
        "test_second_case_for_a_payment_is_refused",
        "test_two_people_opening_at_once_get_one_case",
    ],
    "F3": ["test_deadline"],
    "F4": ["test_t1_bank_pays_but_the_reply_is_lost", "test_t2_fifty_workers_on_one_case"],
    "F5": [
        "test_t1_bank_pays_but_the_reply_is_lost",
        "test_waits_get_longer_then_a_person_takes_over",
    ],
    "F6": ["test_crash_at_each_point", "test_t3_killed_at_each_point"],
    "F7": ["test_t4_compensation", "test_t5_compensation_is_paid_once"],
    "F8": ["test_unbalanced_entry_cannot_be_committed", "test_late_refund_ends_with_nothing_owed"],
    "F9": [
        "test_a_bank_that_never_pays_ends_with_a_person",
        "test_other_amount_at_the_bank_goes_to_a_person",
    ],
    "F10": [
        "test_only_above_ten_thousand_needs_approval",
        "test_t8_approver_cannot_approve_their_own_refund",
    ],
    "F11": ["test_move_is_saved_with_its_reason_and_rule", "test_every_step_is_in_the_history"],
    "F12": ["test_good_output", "test_message_with_an_id_opens_the_case"],
    "F13": ["test_case_page_shows_the_whole_story"],
    "F21": ["test_paid_another_way_on_time", "test_paid_another_way_from_the_browser"],
    # RBI rules
    "R1": ["test_deadline"],
    "R2": ["test_deadline"],
    "R3": ["test_deadline"],
    "R4": ["test_t4_compensation", "test_compensation_matches_counting_day_by_day"],
    "R5": [
        "test_failed_payment_is_returned_without_a_complaint",
        "test_late_refund_pays_compensation",
    ],
    "R6": ["test_nearest_deadline_goes_first"],
    "R7": ["test_customer_sees_only_their_own_case", "test_message_with_an_id_opens_the_case"],
    # Limits on the AI model
    "A1": ["test_t7_someone_elses_payment", "test_someone_elses_amount_is_not_a_match"],
    "A2": ["test_model_switched_off", "test_refunds_do_not_need_the_model"],
    "A3": ["test_t9_tricked_model_changes_nothing"],
    "A4": ["test_bad_output_is_refused", "test_invented_id_is_asked_again_then_goes_to_a_person"],
    # Quality. Q4 (4 cores, 16 GB, no internet) is checked by hand: see the test report.
    "Q1": ["test_t10_small_break_it_run"],
    "Q2": ["test_unbalanced_entry_cannot_be_committed", "test_amount_must_be_whole_paise"],
    "Q3": [
        "test_application_cannot_change_history",
        "test_even_the_owner_is_stopped_from_changing_history",
    ],
    "Q5": ["test_logs_are_masked", "test_no_customer_details_on_staff_screens"],
    "Q6": ["test_every_requirement_has_a_test"],
    # The twelve tests from the requirements
    "T1": ["test_t1_bank_pays_but_the_reply_is_lost"],
    "T2": ["test_t2_fifty_workers_on_one_case", "test_same_key_50_times_at_once_pays_once"],
    "T3": ["test_crash_at_each_point", "test_t3_killed_at_each_point"],
    "T4": ["test_t4_compensation"],
    "T5": ["test_t5_compensation_is_paid_once"],
    "T6": ["test_t6_missing_rules_three_tries_then_a_person"],
    "T7": ["test_t7_someone_elses_payment"],
    "T8": [
        "test_t8_approver_cannot_approve_their_own_refund",
        "test_t8_own_refund_from_the_browser",
    ],
    "T9": ["test_t9_tricked_model_changes_nothing"],
    "T10": ["test_t10_small_break_it_run"],
    "T11": [
        "test_t11_nothing_is_resent_after_24_hours",
        "test_status_can_still_be_checked_after_24_hours",
    ],
    "T12": [
        "test_late_payment_must_include_compensation",
        "test_one_person_cannot_do_it_alone",
        "test_one_reference_cannot_close_two_cases",
    ],
}
BY_HAND = {"Q4"}
