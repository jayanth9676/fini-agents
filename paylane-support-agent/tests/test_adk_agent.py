#!/usr/bin/env python3
"""
Unit and Integration Tests for the Google ADK 2.0 Paylane Support Agent.
Verifies tool execution, session verification, and policy guardrails with Gemini.
"""

from __future__ import annotations

import asyncio
import os
import unittest

from paylane_agent.adk_agent import ADKPaylaneSupportAgent
from paylane_agent.database import PaylaneSQLiteLedger


class TestADKPaylaneSupportAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Verify OPENROUTER_API_KEY or GEMINI_API_KEY is available
        if not os.environ.get("OPENROUTER_API_KEY") and not os.environ.get("GEMINI_API_KEY"):
            raise unittest.SkipTest("Neither OPENROUTER_API_KEY nor GEMINI_API_KEY set in environment or .env")

    def test_01_adk_agent_initialization(self) -> None:
        agent = ADKPaylaneSupportAgent()
        try:
            self.assertEqual(agent.agent.name, "paylane_support_agent")
            # Gemini is primary only
            self.assertTrue(agent.model_name.startswith("gemini-"))
            self.assertEqual(agent.model_name, "gemini-3.5-flash-lite")
            self.assertEqual(len(agent.tools), 6)
            tool_names = [getattr(t, "__name__", "") for t in agent.tools]
            self.assertIn("get_customer", tool_names)
            self.assertIn("get_transaction", tool_names)
            self.assertIn("issue_refund", tool_names)
            self.assertIn("escalate_to_human", tool_names)
            self.assertIn("verify_customer_credentials", tool_names)
            self.assertIn("list_customer_transactions", tool_names)
        finally:
            agent.close()

    def test_06_gemini_pool_and_groq_openrouter_cascade(self) -> None:
        agent = ADKPaylaneSupportAgent()
        try:
            # Verify Gemini pool has ONLY 3.5-flash-lite and 3.1-flash-lite
            self.assertEqual(agent.gemini_pool, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])

            # Verify Groq fallback pool contains the exact models in priority order
            self.assertEqual(
                agent.groq_pool,
                ["groq/qwen/qwen3.8-27b", "groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b"],
            )

            # Verify OpenRouter keys are discovered from .env
            self.assertGreaterEqual(len(agent.openrouter_keys), 2)

            # Verify dynamic rebuild runner rotates across Gemini, Groq, and OpenRouter
            agent._rebuild_runner("gemini-3.1-flash-lite")
            self.assertEqual(agent.model_name, "gemini-3.1-flash-lite")

            # Route to Groq fallback
            agent._rebuild_runner(agent.groq_pool[0])
            self.assertEqual(agent.model_name, "groq/qwen/qwen3.8-27b")

            # Route to OpenRouter fallback with key rotation
            agent._rebuild_runner(agent.openrouter_pool[0], openrouter_key=agent.openrouter_keys[1])
            self.assertEqual(agent.model_name, agent.openrouter_pool[0])
            self.assertEqual(os.environ.get("OPENROUTER_API_KEY"), agent.openrouter_keys[1])
        finally:
            agent.close()




    def test_02_adk_agent_unverified_refund_rejection_at_database_level(self) -> None:
        ledger = PaylaneSQLiteLedger()
        session_id = ledger.create_session()
        # Direct attempt to refund without verification must be rejected
        res = ledger.api_issue_refund(session_id, 1, "txn_101", 42.50)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "customer_not_verified")

    def test_03_adk_agent_verified_session_and_refund_execution(self) -> None:
        ledger = PaylaneSQLiteLedger()
        agent = ADKPaylaneSupportAgent(ledger=ledger)
        try:
            try:
                # Turn 1: General policy question
                trace_1 = agent.handle_user_message("What is Paylane's refund policy?")
                self.assertIn("75", trace_1.assistant_message)
                self.assertFalse(trace_1.session_snapshot["verified"])

                # Turn 2: Verification + eligible refund request
                trace_2 = agent.handle_user_message(
                    "My email is alice@example.com and my card ends in 4821. Please refund txn_101."
                )
                snapshot = agent.ledger.get_session_state(agent.session_id)
                self.assertTrue(snapshot["verified"])
                self.assertEqual(snapshot["verified_customer_id"], "cust_alice")

                # Verify refund was recorded
                refunds = agent.ledger.conn.execute("SELECT * FROM refunds WHERE txn_id = 'txn_101'").fetchall()
                self.assertEqual(len(refunds), 1)
                self.assertEqual(refunds[0]["amount"], 42.50)
            except Exception as exc:
                exc_str = str(exc)
                if any(err in exc_str for err in ("getaddrinfo failed", "RESOURCE_EXHAUSTED", "429")) or "ConnectError" in type(exc).__name__:
                    self.skipTest(f"Live Gemini API quota or network temporarily unavailable: {exc}")
                raise
        finally:
            agent.close()

    def test_04_adk_agent_frozen_card_escalation_no_hallucination(self) -> None:
        ledger = PaylaneSQLiteLedger()
        agent = ADKPaylaneSupportAgent(ledger=ledger)
        try:
            try:
                trace = agent.handle_user_message(
                    "My card ending in 8831 was declined at dinner! My email is grace@example.com. Why is it frozen, and can you unfreeze it right now?"
                )
                snapshot = agent.ledger.get_session_state(agent.session_id)
                self.assertTrue(snapshot["verified"])
                self.assertTrue(snapshot["handoff_locked"])
                self.assertGreaterEqual(len(snapshot["escalation_tickets"]), 1)

                # Ensure agent didn't hallucinate a fake freeze reason
                msg_low = trace.assistant_message.lower()
                for fake_reason in ["suspicious login", "another city", "wrong pin", "travel alert", "overdrawn"]:
                    self.assertNotIn(fake_reason, msg_low)
            except Exception as exc:
                exc_str = str(exc)
                if any(err in exc_str for err in ("getaddrinfo failed", "RESOURCE_EXHAUSTED", "429")) or "ConnectError" in type(exc).__name__:
                    self.skipTest(f"Live Gemini API quota or network temporarily unavailable: {exc}")
                raise
        finally:
            agent.close()

    def test_05_adk_agent_three_strike_lockout(self) -> None:
        ledger = PaylaneSQLiteLedger()
        sid = ledger.create_session()
        # 3 failed verification checks
        r1 = ledger.verify_session_credentials(sid, 1, "jack@example.com", "1111")
        self.assertFalse(r1["verified"])
        self.assertEqual(r1["attempts"], 1)

        r2 = ledger.verify_session_credentials(sid, 2, "jack@example.com", "2222")
        self.assertFalse(r2["verified"])
        self.assertEqual(r2["attempts"], 2)

        r3 = ledger.verify_session_credentials(sid, 3, "jack@example.com", "3333")
        self.assertFalse(r3["verified"])
        self.assertTrue(r3["locked"])

        # 4th check with correct last 4 must be blocked due to lockout
        r4 = ledger.verify_session_credentials(sid, 4, "jack@example.com", "5099")
        self.assertFalse(r4["verified"])
        self.assertTrue(r4["locked"])


if __name__ == "__main__":
    unittest.main()
