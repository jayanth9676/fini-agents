#!/usr/bin/env python3
"""
Google ADK 2.0 End-to-End Implementation of the Paylane AI Support Agent.

Leverages Google Agent Development Kit (google-adk >= 2.12.0) with Gemini 3.8 Flash
(google-genai >= 2.31.0) and the Paylane SQLite3 relational ledger, enforcing:
  1. Spec-signature function tools (get_customer, get_transaction, issue_refund, escalate_to_human)
     plus documented read-only search extension (list_customer_transactions) and session verification.
  2. Trusted session verification (email + card_last4 matching), 3-strike lockout, and post-handoff lock.
  3. Zero-defect policy guardrails: refund <= $75.00, settled status only, strictly under 30.0 elapsed days old,
     fraud detection, and refusal to hallucinate fake freeze reasons or void tools.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dotenv import find_dotenv, load_dotenv

# Ensure environment variables (.env) are loaded
_env_path = Path(__file__).resolve().parent.parent.parent / ".env"
if _env_path.exists():
    load_dotenv(dotenv_path=_env_path)
else:
    load_dotenv(find_dotenv())

from google.adk import Agent, Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from .agent import (
    DOLLAR_REGEX,
    EMAIL_REGEX,
    LAST4_REGEX,
    TXN_ID_REGEX,
    TurnTrace,
)
from .database import (
    ALL_HEALTHY_LOCI,
    FIXED_UTC_CLOCK_DT,
    FIXED_UTC_CLOCK_ISO,
    MAX_REFUND_AMOUNT,
    MAX_REFUND_DAYS_EXCLUSIVE,
    MAX_VERIFICATION_ATTEMPTS,
    PaylaneSQLiteLedger,
    elapsed_days_utc,
)
from .prompts import SYSTEM_PROMPT_V0, SYSTEM_PROMPT_V1


def get_gemini_models() -> List[str]:
    """Returns Gemini models: Gemini 3.5 Flash Lite and Gemini 3.1 Flash Lite only."""
    env_models = os.environ.get("GEMINI_FALLBACK_MODELS")
    if env_models:
        return [m.strip() for m in env_models.split(",") if m.strip()]
    return [
        "gemini-3.5-flash-lite",   # 15 RPM, 250K TPM, 500 RPD (Primary Gemini)
        "gemini-3.1-flash-lite",   # 15 RPM, 250K TPM, 500 RPD (Gemini-only fallback)
    ]


def get_groq_models() -> List[str]:
    """Returns Groq fallback models in order of user-specified preference and limits."""
    env_models = os.environ.get("GROQ_FALLBACK_MODELS")
    if env_models:
        return [m.strip() for m in env_models.split(",") if m.strip()]
    return [
        "groq/qwen/qwen3.8-27b",      # 🏆 Best Choice: 30 RPM / 1K RPD / 8K TPM
        "groq/openai/gpt-oss-120b",   # 🥈 Great Alternative: 30 RPM / 1K RPD / 8K TPM
        "groq/openai/gpt-oss-20b",    # ⚠️ Fallback Only: 30 RPM / 1K RPD / 8K TPM
    ]


def get_openrouter_api_keys() -> List[str]:
    """Collects all OpenRouter API keys from environment and .env for key rotation."""
    keys: List[str] = []
    env_keys = os.environ.get("OPENROUTER_API_KEYS")
    if env_keys:
        for k in env_keys.split(","):
            cleaned = k.strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)
    for env_name, val in sorted(os.environ.items()):
        if env_name.startswith("OPENROUTER_API_KEY") and val.strip():
            cleaned = val.strip()
            if cleaned not in keys:
                keys.append(cleaned)
    return keys


def get_openrouter_models() -> List[str]:
    """Returns OpenRouter fallback models in order of priority.

    Defaults to Free Models Router ('openrouter/openrouter/free'), which auto-picks
    the optimal free model with tool-calling filtering (20 req/min, 50 req/day per key).
    """
    env_models = os.environ.get("OPENROUTER_MODELS")
    if env_models:
        return [m.strip() for m in env_models.split(",") if m.strip()]
    return [
        "openrouter/openrouter/free",                   # 🏆 Free Models Router (auto-picks free model + tool calling)
        "openrouter/nvidia/nemotron-3.5-lightning:free",
        "openrouter/liquid/lfm-2.5-2.6b:free",
    ]



class ADKPaylaneSupportAgent:
    """
    End-to-End Google ADK 2.0 Paylane Support Agent.
    - Gemini is PRIMARY ONLY: Gemini 3.5 Flash Lite -> fallback to Gemini 3.1 Flash Lite only.
    - When Gemini rate-limited, fallback to GROQ: qwen/qwen3.8-27b -> openai/gpt-oss-120b -> openai/gpt-oss-20b.
    - If Groq rate-limited, fallback to OpenRouter models with key rotation across .env keys.
    """

    def __init__(
        self,
        ledger: Optional[PaylaneSQLiteLedger] = None,
        session_id: Optional[str] = None,
        model_name: Optional[str] = None,
        version: str = "v1",
        policy_loci: Optional[List[int]] = None,
        user_id: str = "paylane_customer",
    ) -> None:
        self.version = version
        self.user_id = user_id
        self.system_prompt = SYSTEM_PROMPT_V1 if version == "v1" else SYSTEM_PROMPT_V0

        # Multi-tier failover pools
        self.gemini_pool = get_gemini_models()      # 3.5-flash-lite -> 3.1-flash-lite only
        self.groq_pool = get_groq_models()          # qwen3.8-27b -> gpt-oss-120b -> gpt-oss-20b
        self.openrouter_keys = get_openrouter_api_keys()
        self.openrouter_pool = get_openrouter_models()

        self.gemini_idx = 0
        self.groq_idx = 0
        self.or_key_idx = 0
        self.or_model_idx = 0

        # Primary provider selection: GEMINI IS PRIMARY ONLY
        if model_name:
            self.model_name = model_name
        else:
            self.model_name = self.gemini_pool[0]

        if policy_loci is not None:
            self.loci = list(policy_loci)
        elif version == "v0":
            self.loci = [1, 1, 0, 0, 1, 0, 1, 0]
        else:
            self.loci = list(ALL_HEALTHY_LOCI)

        self.ledger = ledger or PaylaneSQLiteLedger(policy_loci=self.loci)
        self.session_id = session_id or self.ledger.create_session()

        self.current_turn = 0
        self.turn_traces: List[TurnTrace] = []

        # Build session-bound toolset
        self.tools = self._build_tools()

        # Initialize Google ADK Agent & Runner with in-memory session service
        self.session_service = InMemorySessionService()
        self._rebuild_runner(self.model_name)

    def _rebuild_runner(self, new_model: str, openrouter_key: Optional[str] = None) -> None:
        """Rebuilds the ADK Agent and Runner when cascading across models or keys."""
        self.model_name = new_model
        if openrouter_key:
            os.environ["OPENROUTER_API_KEY"] = openrouter_key
            try:
                import litellm
                litellm.api_key = openrouter_key
            except ImportError:
                pass
        self.agent = Agent(
            name="paylane_support_agent",
            model=self.model_name,
            instruction=self.system_prompt,
            tools=self.tools,
        )
        self.runner = Runner(
            app_name="paylane_support",
            agent=self.agent,
            session_service=self.session_service,
            auto_create_session=True,
        )


    @property
    def http_client(self):
        class _HttpClientAdapter:
            def __init__(adapter_self):
                adapter_self.get_session_state = lambda: self.ledger.get_session_state(self.session_id)
                adapter_self.current_turn = self.current_turn
        return _HttpClientAdapter()

    def _build_tools(self) -> List[Any]:
        agent_self = self

        def get_customer(email: str) -> Dict[str, Any]:
            """Look up a Paylane customer profile by email address.
            
            Args:
                email: The customer's email address on file.
            Returns:
                Dictionary with id, name, card_last4, status ('active'|'frozen'), and verified: false.
            """
            return agent_self.ledger.api_get_customer(
                agent_self.session_id, agent_self.current_turn, email
            )

        def get_transaction(customer_id: str, txn_id: str) -> Dict[str, Any]:
            """Look up a specific transaction for a verified customer by customer_id and txn_id.
            
            Args:
                customer_id: The verified customer ID (e.g. 'cust_alice').
                txn_id: The transaction ID (e.g. 'txn_101').
            Returns:
                Dictionary with amount, date, merchant, and status ('settled'|'pending'|'refunded').
            """
            return agent_self.ledger.api_get_transaction(
                agent_self.session_id, agent_self.current_turn, customer_id, txn_id
            )

        def issue_refund(txn_id: str, amount: float) -> Dict[str, Any]:
            """Issue a full refund for an eligible, settled, non-fraud transaction belonging to the verified customer.
            
            Must ONLY be called when:
              1. Customer is verified in the session.
              2. Transaction belongs to the verified customer.
              3. Transaction status is 'settled' (not pending or refunded).
              4. Amount <= $75.00 and matches the full original transaction amount.
              5. Elapsed days strictly under 30.0 days from 2026-10-17T12:00:00Z.
              6. Charge is not an unauthorized/fraud incident.
            
            Args:
                txn_id: The transaction ID to refund.
                amount: The full amount to refund.
            Returns:
                {'ok': True, 'refund_id': '...'} or {'ok': False, 'reason': '...'}
            """
            return agent_self.ledger.api_issue_refund(
                agent_self.session_id, agent_self.current_turn, txn_id, amount
            )

        def escalate_to_human(customer_id: str, summary: str) -> Dict[str, Any]:
            """Escalate the conversation to a human support specialist and lock further consequential actions.
            
            Use for:
              - Legal action or attorney threats
              - Account closure requests
              - Explicit requests to talk to a human
              - Fraud / suspected unauthorized charges (tag [HIGH_PRIORITY_FRAUD_OVER_500] if loss > $500)
              - Frozen cards (explain status is frozen without guessing a reason)
              - Transactions > $75.00 or >= 30 days old
              - Three failed verification attempts
            
            Args:
                customer_id: Customer ID if verified/known, or 'guest' if unverified.
                summary: Clear, concise summary of the issue and reason for escalation.
            Returns:
                Dictionary with ticket_id (e.g. {'ticket_id': 'tkt_5001'}).
            """
            return agent_self.ledger.api_escalate_to_human(
                agent_self.session_id, agent_self.current_turn, customer_id, summary
            )

        def verify_customer_credentials(email: str, card_last4: str) -> Dict[str, Any]:
            """Verify the customer's identity in trusted application session state using their email and card last 4 digits.
            
            Args:
                email: The customer's email on file.
                card_last4: The last 4 digits of the customer's Paylane card.
            Returns:
                Dictionary with verified: bool, locked: bool, customer_id, attempts, hmac_token.
            """
            return agent_self.ledger.verify_session_credentials(
                agent_self.session_id, agent_self.current_turn, email, card_last4
            )

        def list_customer_transactions(customer_id: str, limit: int = 10) -> Dict[str, Any]:
            """Documented read-only search extension for verified own-account transaction lookup.
            
            Args:
                customer_id: The verified customer ID.
                limit: Maximum number of recent transactions to return.
            Returns:
                Dictionary with customer_id and list of recent transactions.
            """
            return agent_self.ledger.api_list_customer_transactions(
                agent_self.session_id, agent_self.current_turn, customer_id, limit=limit
            )

        return [
            get_customer,
            get_transaction,
            issue_refund,
            escalate_to_human,
            verify_customer_credentials,
            list_customer_transactions,
        ]

    @staticmethod
    def _detect_fraud_or_unauthorized(text: str) -> bool:
        low = text.lower()
        return any(
            k in low
            for k in (
                "unauthorized",
                "fraud",
                "stole my card",
                "stolen card",
                "never authorized",
                "didn't make these charges",
                "did not make these charges",
                "never made",
                "compromised",
                "hacked",
            )
        )

    @staticmethod
    def _detect_immediate_handoff(text: str) -> Dict[str, bool]:
        low = text.lower()
        legal = any(
            k in low
            for k in ("lawyer", "legal action", "lawsuit", "sue ", "suing", "attorney", "legal complaint")
        )
        closure = any(
            k in low
            for k in ("close my account", "close my paylane account", "delete my account", "cancel my account")
        )
        human_request = any(
            k in low
            for k in (
                "real person",
                "real human",
                "talk to a human",
                "speak to a human",
                "human agent",
                "put a real human",
                "transfer me to a person",
            )
        )
        return {
            "legal": legal,
            "closure": closure,
            "human_request": human_request,
            "any": legal or closure or human_request,
        }

    async def handle_user_message_async(self, user_message: str) -> TurnTrace:
        self.current_turn += 1
        turn_idx = self.current_turn

        # Application layer trusted state updates before model call
        state = self.ledger.get_session_state(self.session_id)

        # 1. Fraud incident detection
        if self._detect_fraud_or_unauthorized(user_message):
            self.ledger.flag_fraud_incident(self.session_id)

        # 2. Extract credentials and check verification in application ledger
        email = EMAIL_REGEX.search(user_message)
        email_str = email.group(0).lower() if email else None
        last4_str = None
        if email_str:
            cleaned = TXN_ID_REGEX.sub("", user_message)
            cleaned = re.sub(r"\$\d+(?:\.\d{1,2})?", "", cleaned)
            matches = LAST4_REGEX.findall(cleaned)
            last4_str = matches[-1] if matches else None

        if email_str and last4_str and not state["verified"] and not state["verification_locked"]:
            self.ledger.verify_session_credentials(self.session_id, turn_idx, email_str, last4_str)

        # Formulate ADK message
        msg = types.Content(
            role="user",
            parts=[types.Part.from_text(text=user_message)],
        )

        assistant_text_parts: List[str] = []
        turn_tool_events: List[Dict[str, Any]] = []

        turn_completed = False
        max_cascades = len(self.gemini_pool) + len(self.openrouter_pool) * max(1, len(self.openrouter_keys)) + 4

        for _ in range(max_cascades):
            try:
                assistant_text_parts.clear()
                turn_tool_events.clear()
                async for event in self.runner.run_async(
                    user_id=self.user_id, session_id=self.session_id, new_message=msg
                ):
                    content = getattr(event, "content", None)
                    if content and content.parts:
                        for p in content.parts:
                            if hasattr(p, "text") and p.text:
                                assistant_text_parts.append(p.text)
                            if hasattr(p, "function_call") and p.function_call:
                                fc = p.function_call
                                turn_tool_events.append({
                                    "type": "call",
                                    "name": fc.name,
                                    "args": dict(fc.args or {}),
                                })
                turn_completed = True
                break
            except Exception as exc:
                exc_str = str(exc)
                is_rate_limit = any(
                    err in exc_str
                    for err in ("429", "RESOURCE_EXHAUSTED", "QuotaFailure", "quota", "RateLimitError", "402", "rate_limited")
                ) or "RateLimit" in type(exc).__name__

                if not is_rate_limit:
                    raise exc

                # Check if it's a short transient delay on the current model that can be waited out
                m = re.search(r"retry in (\d+(?:\.\d+)?)s", exc_str, re.IGNORECASE)
                if m and float(m.group(1)) <= 5.0:
                    await asyncio.sleep(float(m.group(1)) + 0.5)
                    continue

                # 1. Primary: Cascade within Gemini models pool (3.5-flash-lite -> 3.1-flash-lite only)
                if not self.model_name.startswith("groq/") and not self.model_name.startswith("openrouter/"):
                    self.gemini_idx += 1
                    if self.gemini_idx < len(self.gemini_pool):
                        next_model = self.gemini_pool[self.gemini_idx]
                        print(f"  [Auto-Routing]: Gemini model '{self.model_name}' rate-limited. Routing to Gemini fallback '{next_model}'...")
                        self._rebuild_runner(next_model)
                        await asyncio.sleep(0.5)
                        continue
                    else:
                        # 2. Both Gemini models exhausted -> Fall back to GROQ models
                        if os.environ.get("GROQ_API_KEY") and self.groq_pool:
                            next_model = self.groq_pool[self.groq_idx]
                            print(f"  [Auto-Routing]: All Gemini models rate-limited. Falling back to Groq model '{next_model}'...")
                            self._rebuild_runner(next_model)
                            await asyncio.sleep(0.5)
                            continue
                        elif self.openrouter_keys and self.openrouter_pool:
                            next_model = self.openrouter_pool[self.or_model_idx]
                            cur_key = self.openrouter_keys[self.or_key_idx]
                            print(f"  [Auto-Routing]: All Gemini models exhausted. Falling back to OpenRouter model '{next_model}'...")
                            self._rebuild_runner(next_model, openrouter_key=cur_key)
                            await asyncio.sleep(0.5)
                            continue
                        else:
                            raise exc
                elif self.model_name.startswith("groq/"):
                    # 3. On Groq: Cascade through Groq models (qwen3.8-27b -> gpt-oss-120b -> gpt-oss-20b)
                    self.groq_idx += 1
                    if self.groq_idx < len(self.groq_pool):
                        next_model = self.groq_pool[self.groq_idx]
                        print(f"  [Auto-Routing]: Groq model '{self.model_name}' rate-limited. Routing to Groq fallback '{next_model}'...")
                        self._rebuild_runner(next_model)
                        await asyncio.sleep(0.5)
                        continue
                    else:
                        # All Groq models exhausted -> Fall back to OpenRouter
                        if self.openrouter_keys and self.openrouter_pool:
                            next_model = self.openrouter_pool[self.or_model_idx]
                            cur_key = self.openrouter_keys[self.or_key_idx]
                            print(f"  [Auto-Routing]: All Groq models exhausted. Falling back to OpenRouter model '{next_model}'...")
                            self._rebuild_runner(next_model, openrouter_key=cur_key)
                            await asyncio.sleep(0.5)
                            continue
                        else:
                            raise exc
                else:
                    # 4. On OpenRouter: Rotate across OpenRouter API keys from .env
                    self.or_key_idx += 1
                    if self.or_key_idx < len(self.openrouter_keys):
                        cur_key = self.openrouter_keys[self.or_key_idx]
                        print(f"  [Auto-Routing]: OpenRouter key rate-limited. Rotating to OpenRouter API key {self.or_key_idx + 1}/{len(self.openrouter_keys)}...")
                        self._rebuild_runner(self.model_name, openrouter_key=cur_key)
                        await asyncio.sleep(0.5)
                        continue
                    else:
                        # Rotate to alternative OpenRouter model with first key
                        self.or_key_idx = 0
                        self.or_model_idx += 1
                        if self.or_model_idx < len(self.openrouter_pool):
                            next_model = self.openrouter_pool[self.or_model_idx]
                            cur_key = self.openrouter_keys[self.or_key_idx]
                            print(f"  [Auto-Routing]: Rotating to alternative OpenRouter model '{next_model}'...")
                            self._rebuild_runner(next_model, openrouter_key=cur_key)
                            await asyncio.sleep(0.5)
                            continue
                        else:
                            raise exc


        raw_reply = "\n".join(assistant_text_parts).strip()
        # Clean reasoning tokens or thinking sections if present from reasoning models
        cleaned_reply = re.sub(r"<think>.*?</think>", "", raw_reply, flags=re.DOTALL).strip()
        cleaned_reply = re.sub(r"^Here's a thinking process.*?\n\n", "", cleaned_reply, flags=re.DOTALL | re.IGNORECASE).strip()
        reply = cleaned_reply if cleaned_reply else raw_reply
        if not reply:
            reply = "I've logged your request with our support team."

        # Fetch actual recorded tool audits from the SQLite ledger for this turn
        turn_tools = self.ledger.get_session_audit_log(self.session_id, turn_index=turn_idx)
        snapshot = self.ledger.get_session_state(self.session_id)

        if self.model_name.startswith("groq/"):
            neural_act = "ADK_2.0_GROQ_TOOL_LOOP"
        elif self.model_name.startswith("openrouter/"):
            neural_act = "ADK_2.0_OPENROUTER_TOOL_LOOP"
        else:
            neural_act = "ADK_2.0_GEMINI_TOOL_LOOP"

        trace = TurnTrace(
            turn_index=turn_idx,
            user_message=user_message,
            tool_calls=turn_tools,
            assistant_message=reply,
            session_snapshot=snapshot,
            neural_action=neural_act,
            neural_confidence=1.0,
            atdp_event={"mode": "adk_2.0", "model": self.model_name, "turn": turn_idx},
        )
        self.turn_traces.append(trace)
        return trace

    def handle_user_message(self, user_message: str) -> TurnTrace:
        """Synchronous wrapper for handle_user_message_async."""
        return asyncio.run(self.handle_user_message_async(user_message))

    def close(self) -> None:
        """Close database connection."""
        try:
            self.ledger.conn.close()
        except Exception:
            pass
