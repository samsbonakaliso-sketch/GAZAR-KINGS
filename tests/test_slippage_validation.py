import unittest

from gazar.slippage_validation import (
    MAX_TOTAL_ORDERS,
    authorize_stage,
    build_staged_plan,
    candidate_hash,
    create_stage_authorization,
    evaluate_collected_evidence,
)


NOW = 1_800_000_000
TOKEN = "owner-approved-token-2026"


def _candidate(**overrides):
    candidate = {
        "symbol": "XAUUSDm",
        "strategy_id": "GAZAR_KING_TREND",
        "direction": "BUY",
        "volume": 0.01,
        "entry": 3771.5,
        "stop_loss": 3770.5,
        "take_profit": 3773.5,
        "expires_at_utc": NOW + 3600,
    }
    candidate.update(overrides)
    return candidate


class StagedSlippageValidationTests(unittest.TestCase):
    def test_plan_is_owner_gated_and_capped(self):
        plan = build_staged_plan(_candidate(), now_utc=NOW)
        self.assertEqual(plan["status"], "AWAITING_OWNER_APPROVAL")
        self.assertFalse(plan["guard_verified"])
        self.assertFalse(plan["automatic_submission_enabled"])
        self.assertFalse(plan["live_execution_enabled"])
        self.assertEqual(plan["orders_sent_by_planner"], 0)
        self.assertEqual(plan["max_total_orders"], 3)
        self.assertEqual(plan["max_volume_per_order"], 0.01)
        self.assertTrue(plan["explicit_owner_approval_required"])
        self.assertEqual(len(plan["stages"]), 3)

    def test_plan_rejects_excessive_volume(self):
        plan = build_staged_plan(_candidate(volume=0.02), now_utc=NOW)
        self.assertEqual(plan["status"], "INVALID_CANDIDATE")
        self.assertIn("VOLUME_EXCEEDS_SINGLE_ORDER_CAP", plan["blockers"])

    def test_authorization_requires_explicit_token_and_sequence(self):
        candidate = _candidate()
        authorization = create_stage_authorization(
            candidate,
            stage=1,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            approval_id="approval-1",
        )
        allowed, blockers = authorize_stage(
            candidate,
            authorization=authorization,
            owner_approval_token=TOKEN,
            now_utc=NOW + 1,
            submissions_already_made=0,
        )
        self.assertTrue(allowed, blockers)
        self.assertEqual(blockers, ())

        allowed, blockers = authorize_stage(
            candidate,
            authorization=authorization,
            owner_approval_token="wrong-owner-token",
            now_utc=NOW + 1,
            submissions_already_made=0,
        )
        self.assertFalse(allowed)
        self.assertIn("OWNER_APPROVAL_TOKEN_MISMATCH", blockers)

        allowed, blockers = authorize_stage(
            candidate,
            authorization=authorization,
            owner_approval_token=TOKEN,
            now_utc=NOW + 1,
            submissions_already_made=1,
        )
        self.assertFalse(allowed)
        self.assertIn("STAGE_SEQUENCE_INVALID", blockers)

    def test_authorization_is_single_use_and_candidate_bound(self):
        candidate = _candidate()
        authorization = create_stage_authorization(
            candidate,
            stage=1,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            approval_id="approval-2",
        )
        allowed, blockers = authorize_stage(
            candidate,
            authorization=authorization,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            submissions_already_made=0,
            used_approval_ids=(authorization.approval_id,),
        )
        self.assertFalse(allowed)
        self.assertIn("OWNER_APPROVAL_ALREADY_USED", blockers)

        changed = _candidate(entry=candidate["entry"] + 0.1)
        self.assertNotEqual(candidate_hash(candidate), candidate_hash(changed))
        allowed, blockers = authorize_stage(
            changed,
            authorization=authorization,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            submissions_already_made=0,
        )
        self.assertFalse(allowed)
        self.assertIn("OWNER_APPROVAL_CANDIDATE_MISMATCH", blockers)

    def test_total_cap_blocks_fourth_submission(self):
        candidate = _candidate()
        authorization = create_stage_authorization(
            candidate,
            stage=1,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            approval_id="approval-3",
        )
        allowed, blockers = authorize_stage(
            candidate,
            authorization=authorization,
            owner_approval_token=TOKEN,
            now_utc=NOW,
            submissions_already_made=MAX_TOTAL_ORDERS,
        )
        self.assertFalse(allowed)
        self.assertIn("TOTAL_ORDER_CAP_REACHED", blockers)

    def test_insufficient_evidence_never_verifies_guard(self):
        report = evaluate_collected_evidence((
            {"slippage_pips": 1.0},
            {"slippage_pips": 2.0},
        ))
        self.assertFalse(report["guard_verified"])
        self.assertTrue(report["requires_extended_owner_authorized_run"])


if __name__ == "__main__":
    unittest.main()
