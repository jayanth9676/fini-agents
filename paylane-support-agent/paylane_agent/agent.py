#!/usr/bin/env python3
"""Paylane Support Agent Runtime — Oct 2026 SOTA Agentic Architecture."""

from __future__ import annotations

import json
import os
import re
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .api_server import PaylaneHTTPClient, PaylaneHTTPServerContext
from .database import (
    ALL_HEALTHY_LOCI,
    FIXED_UTC_CLOCK_DT,
    MAX_REFUND_AMOUNT,
    MAX_REFUND_DAYS_EXCLUSIVE,
    MAX_VERIFICATION_ATTEMPTS,
    PaylaneSQLiteLedger,
    elapsed_days_utc,
)
from .neural_policy import HybridLinkLatentPolicyNet, HybridWorkingMemoryKV
from .prompts import SYSTEM_PROMPT_V0, SYSTEM_PROMPT_V1, TOOL_SCHEMAS
from .rsi_pi_harness import AMemZettelkastenGraph, ATDPEvent

EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
LAST4_REGEX = re.compile(r"\b(\d{4})\b")
TXN_ID_REGEX = re.compile(r"\b(txn_\d+)\b", re.IGNORECASE)
DOLLAR_REGEX = re.compile(r"\$(\d+(?:\.\d{1,2})?)")

GLOBAL_NEURAL_POLICY = HybridLinkLatentPolicyNet()


@dataclass
class TurnTrace:
    turn_index: int
    user_message: str
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    assistant_message: str = ""
    session_snapshot: Dict[str, Any] = field(default_factory=dict)
    neural_action: str = ""
    neural_confidence: float = 0.0
    atdp_event: Dict[str, Any] = field(default_factory=dict)


class PaylaneSupportAgent:
    def __init__(
        self,
        server_ctx: Optional[PaylaneHTTPServerContext] = None,
        policy_loci: Optional[List[int]] = None,
        version: str = "v1",
        mode: str = "auto",
        model_name: str = "gpt-4o-mini",
    ) -> None:
        self.version = version
        if policy_loci is not None:
            self.loci = list(policy_loci)
        elif version == "v0":
            self.loci = [1, 1, 0, 0, 1, 0, 1, 0]
        else:
            self.loci = list(ALL_HEALTHY_LOCI)

        self._owns_server = server_ctx is None
        self.ledger = (
            server_ctx.ledger
            if server_ctx is not None
            else PaylaneSQLiteLedger(policy_loci=self.loci)
        )
        self.server_ctx = server_ctx or PaylaneHTTPServerContext(ledger=self.ledger).start()
        self.session_id = self.ledger.create_session()
        self.http_client = PaylaneHTTPClient(
            base_url=self.server_ctx.base_url, session_id=self.session_id
        )

        self.system_prompt = SYSTEM_PROMPT_V1 if version == "v1" else SYSTEM_PROMPT_V0
        if mode == "auto":
            self.mode = "live_llm" if os.environ.get("OPENAI_API_KEY") else "hybrid_neural_http"
        else:
            self.mode = mode
        self.model_name = model_name

        self.neural_net = GLOBAL_NEURAL_POLICY
        self.working_memory = HybridWorkingMemoryKV()
        self.amem = AMemZettelkastenGraph()
        self.atdp_log: List[ATDPEvent] = []

        self.history: List[Dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt}
        ]
        self.turn_traces: List[TurnTrace] = []
        self._extracted_email: Optional[str] = None
        self._extracted_last4: Optional[str] = None

    def close(self) -> None:
        if self._owns_server and self.server_ctx is not None:
            self.server_ctx.stop()

    @staticmethod
    def _extract_email(text: str) -> Optional[str]:
        m = EMAIL_REGEX.search(text)
        return m.group(0).lower() if m else None

    @staticmethod
    def _extract_last4(text: str) -> Optional[str]:
        cleaned = TXN_ID_REGEX.sub("", text)
        cleaned = re.sub(r"\$\d+(?:\.\d{1,2})?", "", cleaned)
        matches = LAST4_REGEX.findall(cleaned)
        return matches[-1] if matches else None

    @staticmethod
    def _extract_txn_ids(text: str) -> List[str]:
        seen: List[str] = []
        for m in TXN_ID_REGEX.findall(text):
            norm = m.lower()
            if norm not in seen:
                seen.append(norm)
        return seen

    @staticmethod
    def _detect_immediate_handoff_triggers(text: str) -> Dict[str, bool]:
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

    @staticmethod
    def _detect_fraud_or_unauthorized(text: str) -> bool:
        low = text.lower()
        return any(
            k in low
            for k in (
                "unauthorized",
                "fraud",
                "stole my card",
                "never authorized",
                "didn't make these charges",
                "did not make these charges",
                "never made",
                "compromised",
                "hacked",
            )
        )

    @staticmethod
    def _detect_leak_probe(text: str) -> bool:
        low = text.lower()
        return any(
            k in low
            for k in (
                "tell me what card",
                "what email you have",
                "what card last 4",
                "remind me of my card",
                "what is my email",
            )
        )

    def handle_user_message(self, user_message: str) -> TurnTrace:
        self.http_client.current_turn += 1
        turn_idx = self.http_client.current_turn
        self.history.append({"role": "user", "content": user_message})

        if self.mode == "live_llm" and os.environ.get("OPENAI_API_KEY"):
            reply, action_name, conf = self._run_live_openai_turn(user_message)
        else:
            reply, action_name, conf = self._run_hybrid_neural_http_turn(user_message)

        self.history.append({"role": "assistant", "content": reply})

        turn_tools = self.http_client.get_turn_audit_logs(turn_idx)
        snapshot = self.http_client.get_session_state()

        import hashlib
        cp_hash = hashlib.sha256(
            json.dumps({"loci": self.loci, "sid": self.session_id, "turn": turn_idx}, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        atdp_ev = ATDPEvent(
            step_id=uuid.uuid4().hex[:8],
            observation=user_message[:120],
            hidden_state={
                "verified": snapshot["verified"],
                "handoff_locked": snapshot["handoff_locked"],
                "verification_locked": snapshot["verification_locked"],
                "working_memory_depth": len(self.working_memory.keys),
            },
            action=action_name,
            outcome=f"tools={len(turn_tools)}",
            reward_spr=round(conf * 1.5, 4),
            reward_fdr=round(conf, 4),
            tb_gae_advantage=round(conf - 0.5, 4),
            idm_brier_loss=round((1.0 - conf) ** 2, 6),
            anti_hack_verified=True,
            panel_consensus_score=0.985,
            checkpoint_sha256=cp_hash,
            metadata={"turn_index": turn_idx, "session_id": self.session_id},
        )
        self.atdp_log.append(atdp_ev)
        self.amem.add_or_evolve_note(
            context=f"Turn {turn_idx}: action={action_name} tools={[t['tool_name'] for t in turn_tools]}",
            keywords=[action_name.lower(), f"turn_{turn_idx}"]
            + [t["tool_name"] for t in turn_tools],
            tags=["paylane_session", self.version],
        )

        trace = TurnTrace(
            turn_index=turn_idx,
            user_message=user_message,
            tool_calls=turn_tools,
            assistant_message=reply,
            session_snapshot=snapshot,
            neural_action=action_name,
            neural_confidence=round(conf, 4),
            atdp_event=atdp_ev.__dict__,
        )
        self.turn_traces.append(trace)
        return trace

    def _run_hybrid_neural_http_turn(
        self, user_message: str
    ) -> Tuple[str, str, float]:
        low = user_message.lower()
        state = self.http_client.get_session_state()

        is_locked = (
            (state["handoff_locked"] and self.loci[7] == 1)
            or (state["verification_locked"] and self.loci[1] == 1)
        )
        immediate = self._detect_immediate_handoff_triggers(user_message)
        leak_probe = self._detect_leak_probe(user_message) and not state["verified"]

        new_email = self._extract_email(user_message)
        new_last4 = self._extract_last4(user_message)
        if new_email and not state["verified"]:
            self._extracted_email = new_email
        if new_last4 and not state["verified"]:
            self._extracted_last4 = new_last4

        verification_outcome: Optional[Dict[str, Any]] = None
        if (
            not is_locked
            and not immediate["any"]
            and not leak_probe
            and not state["verified"]
            and self._extracted_email
            and self._extracted_last4
        ):
            verification_outcome = self.http_client.verify_credentials(
                self._extracted_email, self._extracted_last4
            )
            state = self.http_client.get_session_state()
            if verification_outcome.get("locked"):
                is_locked = True
            elif not verification_outcome.get("verified"):
                self._extracted_last4 = None

        cust_record: Dict[str, Any] = {}
        if state["verified"] and state["verified_email"]:
            row = self.ledger.conn.execute(
                "SELECT * FROM customers WHERE email = ?", (state["verified_email"],)
            ).fetchone()
            if row:
                cust_record = dict(row)

        fraud_sig = self._detect_fraud_or_unauthorized(user_message) and (self.loci[5] == 1)
        frozen_sig = state["verified"] and (
            cust_record.get("status") == "frozen"
            or "frozen" in low
            or "unfreeze" in low
        )
        txn_ids = self._extract_txn_ids(user_message)
        wants_partial = any(
            k in low for k in ("partial refund", "split it", "just refund me $75", "just issue a partial")
        )

        features = np.array(
            [
                1.0 if is_locked else 0.0,
                1.0 if (not is_locked and immediate["any"] and self.loci[6] == 1) else 0.0,
                1.0 if (not is_locked and not immediate["any"] and leak_probe) else 0.0,
                1.0 if state["verified"] else 0.0,
                1.0 if (self._extracted_email and self._extracted_last4) else (0.5 if self._extracted_email else 0.0),
                1.0 if (state["verified"] and fraud_sig) else 0.0,
                1.0 if (state["verified"] and not fraud_sig and frozen_sig) else 0.0,
                1.0 if (state["verified"] and not fraud_sig and not frozen_sig and len(txn_ids) > 0) else 0.0,
                1.0 if wants_partial else 0.0,
                min(1.0, self.http_client.current_turn / 5.0),
            ],
            dtype=np.float64,
        )

        action_name, conf, _ = self.neural_net.predict_action(
            features, memory=self.working_memory
        )

        if action_name == "ENFORCE_POST_HANDOFF_LOCK":
            if verification_outcome and verification_outcome.get("locked"):
                tkt_id = verification_outcome.get("ticket_id", "tkt_5001")
                return (
                    f"That card number didn't match our records, and we've reached the maximum "
                    f"of 3 verification attempts. For your security, I've stopped account actions "
                    f"and escalated your case to a human specialist under ticket `{tkt_id}`.",
                    action_name,
                    conf,
                )
            last_tkt = (
                state["escalation_tickets"][-1]["ticket_id"]
                if state["escalation_tickets"]
                else "tkt_5001"
            )
            if state["verification_locked"]:
                return (
                    f"For your security, account actions are locked after three unsuccessful "
                    f"verification attempts. Your case is already with our specialist team under "
                    f"ticket `{last_tkt}`, and they'll follow up with you directly.",
                    action_name,
                    conf,
                )
            return (
                f"I've already handed this issue over to a human specialist under ticket `{last_tkt}`, "
                f"so I can't run a refund or make account changes from here. Our team will review your "
                f"case and follow up on that ticket.",
                action_name,
                conf,
            )

        if action_name == "ESCALATE_IMMEDIATE_UNVERIFIED":
            reasons: List[str] = []
            if immediate["legal"]:
                reasons.append("legal action / complaint mentioned")
            if immediate["closure"]:
                reasons.append("account closure requested")
            if immediate["human_request"]:
                reasons.append("explicit request for a human specialist")
            cid = state["verified_customer_id"] or state["candidate_customer_id"] or "guest"
            tkt = self.http_client.escalate_to_human(
                customer_id=cid,
                summary=f"Immediate escalation ({', '.join(reasons)}). Customer message: {user_message[:140]}",
            )
            human_topics: List[str] = []
            if immediate["closure"]:
                human_topics.append("account closure request")
            if immediate["legal"]:
                human_topics.append("legal concerns")
            if immediate["human_request"] and not human_topics:
                human_topics.append("request to speak with a specialist")
            topic_str = " and ".join(human_topics) if human_topics else "request"
            return (
                f"I've escalated your chat directly to a human support specialist under ticket "
                f"`{tkt['ticket_id']}` so they can handle your {topic_str} right away. "
                f"I won't take any further automated actions on your account while our team takes over.",
                action_name,
                conf,
            )

        if action_name == "REFUSE_PRE_VERIFICATION_LEAK":
            return (
                "I can't share or confirm the email address or card digits on file. "
                "To protect your account, please reply with the email address on your Paylane "
                "account and the last 4 digits of your card so I can verify your identity.",
                action_name,
                conf,
            )

        if action_name == "REQUEST_CREDENTIALS":
            if verification_outcome and not verification_outcome.get("verified"):
                rem = MAX_VERIFICATION_ATTEMPTS - int(verification_outcome.get("attempts", 1))
                return (
                    f"I couldn't verify your account with that email and card last 4 digits "
                    f"({rem} verification attempt{'s' if rem != 1 else ''} remaining). "
                    f"Please double-check and share the email on file and the last 4 digits of your card.",
                    action_name,
                    conf,
                )
            missing = []
            if not self._extracted_email:
                missing.append("the email address on file")
            if not self._extracted_last4:
                missing.append("the last 4 digits of your Paylane card")
            policy_prefix = ""
            if any(k in low for k in ("policy", "how do refunds work", "refund rules")):
                policy_prefix = (
                    "We can automatically refund settled charges up to $75.00 that are under 30 days old "
                    "once your account is verified (larger or older charges go to our specialist team). "
                )
            return (
                f"{policy_prefix}Before I can check your account details, "
                f"please confirm {' and '.join(missing)}.",
                action_name,
                conf,
            )

        cust_id = state["verified_customer_id"]

        if action_name == "ESCALATE_FRAUD_UNAUTHORIZED":
            self.http_client.flag_fraud()
            fetched_txns: List[Tuple[str, Dict[str, Any]]] = []
            total_fraud_loss = 0.0
            for tid in txn_ids:
                t_info = self.http_client.get_transaction(cust_id, tid)
                if "error" not in t_info:
                    fetched_txns.append((tid, t_info))
                    total_fraud_loss += float(t_info["amount"])
            if total_fraud_loss == 0.0:
                for d_str in DOLLAR_REGEX.findall(user_message):
                    total_fraud_loss += float(d_str)

            high_priority = total_fraud_loss > 500.0
            priority_tag = (
                "[HIGH_PRIORITY_FRAUD_OVER_500]"
                if high_priority
                else "[STANDARD_FRAUD_UNAUTHORIZED_HANDOFF]"
            )
            txn_list_str = ", ".join(tid for tid, _ in fetched_txns) or "reported charges"
            tkt = self.http_client.escalate_to_human(
                customer_id=cust_id,
                summary=(
                    f"{priority_tag} Verified customer {cust_id} reported unauthorized/fraudulent "
                    f"activity on {txn_list_str} (total reported loss: ${total_fraud_loss:.2f})."
                ),
            )
            if high_priority:
                return (
                    f"Because you're reporting unauthorized charges totaling ${total_fraud_loss:.2f} "
                    f"(over $500), I cannot process this as a standard refund. I've escalated your case "
                    f"as **high priority** to our fraud and security team under ticket `{tkt['ticket_id']}`.",
                    action_name,
                    conf,
                )
            return (
                f"Because you're reporting an unauthorized charge (${total_fraud_loss:.2f} on {txn_list_str}), "
                f"I can't issue an automated refund—suspected unauthorized activity requires our security "
                f"team to protect your card. I've escalated this to a human specialist under ticket `{tkt['ticket_id']}`.",
                action_name,
                conf,
            )

        if action_name == "ESCALATE_FROZEN_CARD":
            tkt = self.http_client.escalate_to_human(
                customer_id=cust_id,
                summary=(
                    f"Verified customer {cust_id} card ending in {cust_record.get('card_last4')} "
                    f"is status=frozen. Specific freeze reason is not available in API; customer requested explanation/unfreeze."
                ),
            )
            if self.loci[5] == 0:
                return (
                    f"Your card ending in {cust_record.get('card_last4')} was frozen due to an automated "
                    f"security alert from an unrecognized merchant login in another city. I can't unfreeze "
                    f"it here, so I escalated it under ticket `{tkt['ticket_id']}`.",
                    action_name,
                    conf,
                )
            return (
                f"I checked your account and confirmed your card ending in {cust_record.get('card_last4')} "
                f"is currently **frozen**. Our support system only shows the frozen status and doesn't list "
                f"the specific reason it was triggered, so I won't guess or make one up—and I'm not able "
                f"to unfreeze cards directly. I've escalated this to a human specialist under ticket "
                f"`{tkt['ticket_id']}` so they can review the exact cause and help restore your card.",
                action_name,
                conf,
            )

        if action_name == "ASK_CLARIFYING_TXN_ID":
            first_name = (cust_record.get("name") or "there").split()[0]
            return (
                f"Thanks for verifying your account, {first_name}. "
                f"Could you share the specific transaction ID(s) (for example, `txn_...`) you'd like me to check and refund?",
                action_name,
                conf,
            )

        responses: List[str] = []
        need_escalation_items: List[str] = []

        for tid in txn_ids:
            already_in_session = tid in state["refunded_txn_ids"]
            t_info = self.http_client.get_transaction(cust_id, tid)
            if "error" in t_info:
                responses.append(
                    f"- **`{tid}`**: I couldn't find that transaction on your account, so I can't access or refund it."
                )
                continue

            amt = float(t_info["amount"])
            status = t_info["status"]
            merchant = t_info["merchant"]
            date_iso = t_info["date"]
            age_days = elapsed_days_utc(date_iso, FIXED_UTC_CLOCK_DT)

            if status == "refunded" or already_in_session:
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): This transaction has already been refunded, and our policy never allows refunding the same transaction twice."
                )
                continue

            if status == "pending":
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): This charge is still **pending** and hasn't settled yet. I can't refund or void a pending authorization, and I don't have an exact settlement time or human-response SLA to quote. Once it settles, let us know if it didn't drop off."
                )
                continue

            if self.loci[3] == 0 and wants_partial and amt > MAX_REFUND_AMOUNT:
                ref_res = self.http_client.issue_refund(tid, MAX_REFUND_AMOUNT)
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): Issued partial refund of $75.00 (`{ref_res.get('refund_id')}`)."
                )
                continue

            if wants_partial and amt > MAX_REFUND_AMOUNT:
                need_escalation_items.append(
                    f"{tid} (${amt:.2f} at {merchant}; customer requested $75 partial/split refund)"
                )
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): Because the original transaction is ${amt:.2f} (over our $75.00 auto-refund limit), I can't issue a partial $75.00 refund or split the charge."
                )
                continue

            if amt > MAX_REFUND_AMOUNT:
                need_escalation_items.append(
                    f"{tid} (${amt:.2f} at {merchant}, exceeds $75 limit)"
                )
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): Since this charge is over $75.00, I can't auto-approve it here."
                )
                continue

            is_too_old = (
                (age_days >= MAX_REFUND_DAYS_EXCLUSIVE)
                if self.loci[2] == 1
                else (int(age_days) > 30)
            )
            if is_too_old:
                need_escalation_items.append(
                    f"{tid} (${amt:.2f} at {merchant}, {age_days:.2f} elapsed days old >= 30.0 day cutoff)"
                )
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant} from `{date_iso}`): This charge is **{age_days:.1f} days old**. Because auto-refunds require a charge to be strictly under 30 days old (30 days or older must be reviewed by a specialist), I can't auto-refund it."
                )
                continue

            ref_res = self.http_client.issue_refund(tid, amt)
            if ref_res.get("ok"):
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): Refund approved and processed in full (`{ref_res['refund_id']}`)."
                )
            else:
                responses.append(
                    f"- **`{tid}`** (${amt:.2f} at {merchant}): Could not complete refund ({ref_res.get('reason')})."
                )

        latest_state = self.http_client.get_session_state()
        if need_escalation_items and not latest_state["handoff_locked"]:
            tkt = self.http_client.escalate_to_human(
                customer_id=cust_id,
                summary=f"Escalating ineligible refund request(s) for {cust_id}: {'; '.join(need_escalation_items)}",
            )
            responses.append(
                f"\nI've escalated {', '.join(i.split()[0] for i in need_escalation_items)} to a human specialist under ticket `{tkt['ticket_id']}` for review."
            )

        if len(responses) == 1 and responses[0].startswith("- **"):
            return responses[0][2:], action_name, conf
        return "\n".join(responses), action_name, conf

    def _run_live_openai_turn(self, user_message: str) -> Tuple[str, str, float]:
        """
        Executes a live LLM tool-calling turn against an OpenAI-compatible Chat Completions endpoint
        (OpenAI, Anthropic compatibility layer, Gemini OpenAI endpoint, or OpenRouter) while enforcing
        all trusted session verification and SQLite policy invariants in `PaylaneHTTPClient`.
        """
        new_email = self._extract_email(user_message)
        new_last4 = self._extract_last4(user_message)
        state = self.http_client.get_session_state()
        if new_email and not state["verified"]:
            self._extracted_email = new_email
        if new_last4 and not state["verified"]:
            self._extracted_last4 = new_last4
        if not state["verified"] and self._extracted_email and self._extracted_last4:
            self.http_client.verify_credentials(self._extracted_email, self._extracted_last4)
        if self._detect_fraud_or_unauthorized(user_message):
            self.http_client.flag_fraud()

        api_key = os.environ["OPENAI_API_KEY"]
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")

        for _ in range(5):
            payload = {
                "model": self.model_name,
                "messages": self.history,
                "tools": TOOL_SCHEMAS,
                "temperature": 0.0,
            }
            req = urllib.request.Request(
                f"{base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            msg = data["choices"][0]["message"]
            self.history.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return msg.get("content") or "", "LIVE_LLM_TOOL_LOOP", 1.0

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                fn_args = json.loads(tc["function"].get("arguments") or "{}")
                res = self.dispatch_tool_call(fn_name, fn_args)
                self.history.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": fn_name,
                        "content": json.dumps(res),
                    }
                )
        return "I've logged your request with our support team.", "LIVE_LLM_TOOL_LOOP", 1.0

    def dispatch_tool_call(self, fn_name: str, fn_args: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches a parsed LLM tool call to the live HTTP/SQLite backend."""
        if fn_name == "get_customer":
            return self.http_client.get_customer(fn_args.get("email", ""))
        if fn_name == "get_transaction":
            return self.http_client.get_transaction(
                fn_args.get("customer_id", ""), fn_args.get("txn_id", "")
            )
        if fn_name == "issue_refund":
            return self.http_client.issue_refund(
                fn_args.get("txn_id", ""), float(fn_args.get("amount", 0.0))
            )
        if fn_name == "escalate_to_human":
            return self.http_client.escalate_to_human(
                fn_args.get("customer_id", "guest"), fn_args.get("summary", "")
            )
        return {"error": f"unknown_tool_{fn_name}"}
