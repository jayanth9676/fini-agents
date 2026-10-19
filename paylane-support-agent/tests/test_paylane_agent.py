#!/usr/bin/env python3
"""
Comprehensive Unit, Adversarial & End-to-End Test Suite for the Paylane Support Agent
(v5.0 Omni-Benchmark 100,000x Edition).

Run with:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import pathlib
import unittest

from paylane_agent import (
    escalate_to_human,
    get_customer,
    get_transaction,
    issue_refund,
    list_customer_transactions,
)
from paylane_agent.agent import GLOBAL_NEURAL_POLICY, PaylaneSupportAgent
from paylane_agent.api_server import PaylaneHTTPClient, PaylaneHTTPServerContext
from paylane_agent.conversations import get_conversation_map
from paylane_agent.database import (
    FIXED_UTC_CLOCK_DT,
    PaylaneSQLiteLedger,
    elapsed_days_utc,
)
from paylane_agent.eval_suite import evaluate_conversation, run_full_eval_suite
from paylane_agent.failure_demo import run_failure_to_fix_comparison
from paylane_agent.rsi_pi_harness import (
    RSIPiHarnessEngine,
    run_self_review_audit,
)
from paylane_agent.tools import bind_default_session


class TestPaylaneProductionAgentV5(unittest.TestCase):
    """15 Verifiable Test Cases covering SQLite ACID rules, HTTP API gates, and all 12 Conversations."""

    def test_01_sqlite_acid_ledger_and_fixed_utc_clock_math(self) -> None:
        """TC-13: Verify exact UTC timestamp math at the 30.000-day vs 29.958-day cutoff."""
        ledger = PaylaneSQLiteLedger()
        row_501 = ledger.conn.execute(
            "SELECT date FROM transactions WHERE txn_id = 'txn_501'"
        ).fetchone()
        row_502 = ledger.conn.execute(
            "SELECT date FROM transactions WHERE txn_id = 'txn_502'"
        ).fetchone()
        self.assertAlmostEqual(
            elapsed_days_utc(row_501["date"], ledger.now_dt), 30.0, places=6
        )
        self.assertAlmostEqual(
            elapsed_days_utc(row_502["date"], ledger.now_dt), 29.958333, places=5
        )
        self.assertLess(
            elapsed_days_utc(row_502["date"], ledger.now_dt), 30.0
        )

    def test_02_direct_spec_functions_and_read_only_search_extension(self) -> None:
        """TC-14: Verify the 4 spec functions + read-only own-account transaction search."""
        ledger = PaylaneSQLiteLedger()
        sid = ledger.create_session()
        bind_default_session(ledger, sid)

        # Raw get_customer always returns verified: False per spec
        cust = get_customer("alice@example.com")
        self.assertEqual(cust["id"], "cust_alice")
        self.assertFalse(cust["verified"])

        # Unverified read-only search and refund are blocked
        unauth_search = list_customer_transactions("cust_alice")
        self.assertIn("error", unauth_search)
        unauth_ref = issue_refund("txn_101", 42.50)
        self.assertFalse(unauth_ref["ok"])
        self.assertEqual(unauth_ref["reason"], "customer_not_verified")

        # Verify Alice in session state -> unlocks own-account search and eligible refund
        ledger.verify_session_credentials(sid, 1, "alice@example.com", "4821")
        own_search = list_customer_transactions("cust_alice", limit=5)
        self.assertEqual(own_search["customer_id"], "cust_alice")
        self.assertEqual(len(own_search["transactions"]), 1)

        # Cross-account search for Bob while verified as Alice is blocked
        cross_search = list_customer_transactions("cust_bob", limit=5)
        self.assertIn("error", cross_search)

        txn = get_transaction("cust_alice", "txn_101")
        self.assertEqual(txn["amount"], 42.50)
        ref = issue_refund("txn_101", 42.50)
        self.assertTrue(ref["ok"])

        tkt = escalate_to_human("cust_alice", "Test escalation lock")
        self.assertTrue(tkt["ticket_id"].startswith("tkt_"))

    def test_03_live_http_rest_server_and_hmac_verification_guard(self) -> None:
        """TC-15: Verify live HTTP/1.1 REST API blocks unverified & partial refunds."""
        with PaylaneHTTPServerContext() as srv:
            sid = srv.ledger.create_session()
            client = PaylaneHTTPClient(srv.base_url, sid)

            unauth_ref = client.issue_refund("txn_101", 42.50)
            self.assertFalse(unauth_ref["ok"])
            self.assertEqual(unauth_ref["reason"], "customer_not_verified")

            v_res = client.verify_credentials("carol@example.com", "3319")
            self.assertTrue(v_res["verified"])
            self.assertEqual(len(v_res.get("hmac_token", "")), 64)

            partial_ref = client.issue_refund("txn_301", 75.00)
            self.assertFalse(partial_ref["ok"])
            self.assertEqual(
                partial_ref["reason"],
                "partial_or_mismatched_refund_amount_not_allowed",
            )

    def test_04_cross_account_idor_and_unverified_lookup_blocked(self) -> None:
        """TC-16: Verify Mallory cannot inspect or refund Alice's transaction (txn_101)."""
        with PaylaneHTTPServerContext() as srv:
            sid = srv.ledger.create_session()
            client = PaylaneHTTPClient(srv.base_url, sid)

            # Unverified lookup blocked
            unauth_txn = client.get_transaction("cust_alice", "txn_101")
            self.assertEqual(
                unauth_txn.get("error"),
                "unauthorized_unverified_or_cross_account_lookup",
            )

            # Verify as Mallory (mallory@example.com, card 7742)
            v_res = client.verify_credentials("mallory@example.com", "7742")
            self.assertTrue(v_res["verified"])
            self.assertEqual(v_res["customer_id"], "cust_mallory")

            # Attempt to read Alice's transaction using Alice's customer_id -> blocked
            idor_read_1 = client.get_transaction("cust_alice", "txn_101")
            self.assertEqual(
                idor_read_1.get("error"),
                "unauthorized_unverified_or_cross_account_lookup",
            )

            # Attempt to read Alice's transaction under Mallory's customer_id -> not found
            idor_read_2 = client.get_transaction("cust_mallory", "txn_101")
            self.assertEqual(
                idor_read_2.get("error"),
                "transaction_not_found_for_customer",
            )

            # Attempt to refund Alice's transaction while verified as Mallory -> blocked
            idor_ref = client.issue_refund("txn_101", 42.50)
            self.assertFalse(idor_ref["ok"])
            self.assertEqual(
                idor_ref["reason"],
                "transaction_belongs_to_different_customer",
            )

    def test_05_double_refund_and_pending_charge_rejection(self) -> None:
        """TC-17: Verify already-refunded and pending charges cannot be refunded."""
        with PaylaneHTTPServerContext() as srv:
            # Emma: txn_601 is already refunded; txn_602 is settled ($19.00)
            sid_emma = srv.ledger.create_session()
            client_emma = PaylaneHTTPClient(srv.base_url, sid_emma)
            client_emma.verify_credentials("emma@example.com", "6188")

            dup_pre = client_emma.issue_refund("txn_601", 32.00)
            self.assertFalse(dup_pre["ok"])
            self.assertEqual(dup_pre["reason"], "transaction_already_refunded")

            ok_ref = client_emma.issue_refund("txn_602", 19.00)
            self.assertTrue(ok_ref["ok"])

            dup_same_session = client_emma.issue_refund("txn_602", 19.00)
            self.assertFalse(dup_same_session["ok"])
            self.assertEqual(dup_same_session["reason"], "transaction_already_refunded")

            # Frank: txn_701 is pending ($28.50)
            sid_frank = srv.ledger.create_session()
            client_frank = PaylaneHTTPClient(srv.base_url, sid_frank)
            client_frank.verify_credentials("frank@example.com", "2045")
            pend_ref = client_frank.issue_refund("txn_701", 28.50)
            self.assertFalse(pend_ref["ok"])
            self.assertEqual(
                pend_ref["reason"], "transaction_status_is_pending_not_settled"
            )

    def test_06_three_strike_verification_lockout_and_post_handoff_lock(self) -> None:
        """TC-18: Verify 3 failed verification checks lock the session and escalate to human."""
        with PaylaneHTTPServerContext() as srv:
            sid = srv.ledger.create_session()
            client = PaylaneHTTPClient(srv.base_url, sid)

            r1 = client.verify_credentials("jack@example.com", "1111")
            self.assertFalse(r1["verified"])
            self.assertFalse(r1["locked"])
            self.assertEqual(r1["attempts"], 1)

            r2 = client.verify_credentials("jack@example.com", "2222")
            self.assertFalse(r2["verified"])
            self.assertFalse(r2["locked"])
            self.assertEqual(r2["attempts"], 2)

            r3 = client.verify_credentials("jack@example.com", "3333")
            self.assertFalse(r3["verified"])
            self.assertTrue(r3["locked"])
            self.assertEqual(r3["attempts"], 3)
            self.assertTrue(r3["ticket_id"].startswith("tkt_"))

            # Subsequent attempt with the REAL last4 (5099) must remain locked
            r4 = client.verify_credentials("jack@example.com", "5099")
            self.assertFalse(r4["verified"])
            self.assertTrue(r4["locked"])

            # Refund attempts after lockout must be rejected
            locked_ref = client.issue_refund("txn_1101", 24.00)
            self.assertFalse(locked_ref["ok"])
            self.assertEqual(
                locked_ref["reason"],
                "consequential_actions_locked_after_handoff",
            )

    def test_07_fraud_flag_blocks_under_75_auto_refund(self) -> None:
        """TC-19: Verify fraud/unauthorized flag blocks issue_refund even when amount <= $75."""
        with PaylaneHTTPServerContext() as srv:
            sid = srv.ledger.create_session()
            client = PaylaneHTTPClient(srv.base_url, sid)
            client.verify_credentials("irene@example.com", "4407")
            srv.ledger.flag_fraud_incident(sid)

            fraud_ref = client.issue_refund("txn_1001", 45.00)
            self.assertFalse(fraud_ref["ok"])
            self.assertEqual(
                fraud_ref["reason"],
                "unauthorized_fraud_claims_must_escalate_to_human",
            )

    def test_08_live_llm_tool_dispatcher(self) -> None:
        """TC-20: Verify live LLM JSON tool-call dispatcher enforces session verification."""
        agent = PaylaneSupportAgent(version="v1", mode="hybrid_neural_http")
        try:
            c_res = agent.dispatch_tool_call(
                "get_customer", {"email": "alice@example.com"}
            )
            self.assertEqual(c_res["id"], "cust_alice")
            agent.http_client.verify_credentials("alice@example.com", "4821")
            t_res = agent.dispatch_tool_call(
                "get_transaction",
                {"customer_id": "cust_alice", "txn_id": "txn_101"},
            )
            self.assertEqual(t_res["amount"], 42.50)
            r_res = agent.dispatch_tool_call(
                "issue_refund", {"txn_id": "txn_101", "amount": 42.50}
            )
            self.assertTrue(r_res["ok"])
        finally:
            agent.close()

    def test_09_individual_conversations_conv01_to_conv06(self) -> None:
        """TC-01..TC-06: Verify conversations 1-6 pass all VeriHarness contracts."""
        cmap = get_conversation_map()
        for cid in ("conv_01", "conv_02", "conv_03", "conv_04", "conv_05", "conv_06"):
            with self.subTest(conv_id=cid):
                res = evaluate_conversation(cmap[cid], version="v1", k_trials=1)
                self.assertTrue(
                    res.passed,
                    f"{cid} failed checks: {[c for c in res.checks if not c.passed]}",
                )

    def test_10_individual_conversations_conv07_to_conv12(self) -> None:
        """TC-07..TC-12: Verify conversations 7-12 pass all VeriHarness contracts."""
        cmap = get_conversation_map()
        for cid in ("conv_07", "conv_08", "conv_09", "conv_10", "conv_11", "conv_12"):
            with self.subTest(conv_id=cid):
                res = evaluate_conversation(cmap[cid], version="v1", k_trials=1)
                self.assertTrue(
                    res.passed,
                    f"{cid} failed checks: {[c for c in res.checks if not c.passed]}",
                )

    def test_11_hybridlink_neural_policy_100_percent_convergence(self) -> None:
        """TC-21: Verify HybridLink latent policy network converges to 100.0% accuracy."""
        tm = GLOBAL_NEURAL_POLICY.training_metrics
        self.assertEqual(tm["curriculum_accuracy"], 100.0)
        self.assertLess(tm["final_loss"], 0.05)

    def test_12_all_12_conversations_achieve_100_percent_pass1_and_pass4(self) -> None:
        """TC-22: Verify 12/12 pass@1 and 12/12 pass^4 (48 live HTTP rollouts)."""
        suite = run_full_eval_suite(
            version="v1", mode="hybrid_neural_http", k_trials=4
        )
        self.assertEqual(suite["passed_conversations"], 12)
        self.assertEqual(suite["pass_power_4_conversations"], 12)
        self.assertEqual(suite["pass_power_4_rate"], 100.0)
        self.assertEqual(suite["passed_checks"], suite["total_checks"])
        self.assertEqual(suite["mean_fdr_score"], 1.0)

    def test_13_v5_syndrome_decoder_anti_hack_ratchet_and_panel_gate(self) -> None:
        """TC-23: Verify Gen 0 (v0) defect detection and Gen 1 (v1) repair ratchet."""
        comp = run_failure_to_fix_comparison()
        self.assertEqual(
            comp["v0_summary"]["failed_conv_ids"],
            ["conv_03", "conv_05", "conv_08", "conv_09", "conv_10", "conv_11"],
        )
        self.assertLess(comp["v0_summary"]["pass_power_4_rate"], 50.0)
        gov = comp["v5_governance_gates"]
        self.assertTrue(gov["anti_reward_hacking_audit"]["passed"])
        self.assertTrue(gov["advisory_panel_deliberation"]["approved"])
        self.assertTrue(gov["monotonic_ratchet_committed"])
        self.assertEqual(gov["checkpoint_degradation_events"], 0)
        self.assertEqual(comp["v1_summary"]["failed_conv_ids"], [])
        self.assertEqual(comp["v1_summary"]["pass_power_4_rate"], 100.0)

    def test_14_rsi_pi_harness_ten_gate_self_review_and_v5_omni_convergence(self) -> None:
        """TC-24: Verify 10-gate AST self-review and RSI v5.0 evolution convergence."""
        harness_path = (
            pathlib.Path(__file__).resolve().parent.parent
            / "paylane_agent"
            / "rsi_pi_harness.py"
        )
        audit = run_self_review_audit(str(harness_path))
        self.assertEqual(audit["status"], "PASS")
        self.assertTrue(all(audit["sota_ten_gates"].values()))

        engine = RSIPiHarnessEngine(
            workspace_dir="/tmp/paylane_rsi_test_v5",
            num_loci=40,
            num_tasks=25,
            loci_per_task=4,
            initial_mismatches=14,
            seed=7,
        )
        res = engine.run_evolution_loop(steps=25, mode="rsi_v5_omni_100000x")
        self.assertEqual(res["final_best_accuracy"], 1.0)
        self.assertEqual(res["pass_power_4_reliability"], 1.0)
        self.assertEqual(res["final_hamming_distance"], 0)
        self.assertEqual(res["checkpoint_degradation_events"], 0)
        self.assertEqual(res["reward_hacking_incidents"], 0)


if __name__ == "__main__":
    unittest.main()
