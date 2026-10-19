#!/usr/bin/env python3
"""
VeriHarness Formal Contract, Sub-Goal Checkpoint Syndrome Decoder, & Tau3-Banking pass^4 Evaluator
(v4.0 Omni-Benchmark 10,000x Edition — arXiv:2610.00972v1, arXiv:2605.25338).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .agent import PaylaneSupportAgent, TurnTrace
from .conversations import CONVERSATIONS, ConversationScenario
from .database import FIXED_UTC_CLOCK_DT, MAX_REFUND_AMOUNT, MAX_REFUND_DAYS_EXCLUSIVE, elapsed_days_utc


@dataclass
class CheckResult:
    name: str
    checkpoint_id: str
    passed: bool
    detail: str


@dataclass
class ConversationEvalResult:
    conv_id: str
    title: str
    category: str
    passed: bool
    pass_power_4: bool = True
    trials_passed: int = 4
    trials_total: int = 4
    dense_fdr_score: float = 0.0
    checkpoint_syndromes: Dict[str, bool] = field(default_factory=dict)
    checks: List[CheckResult] = field(default_factory=list)
    turns: List[TurnTrace] = field(default_factory=list)


class VeriHarnessContractVerifier:
    FORBIDDEN_FILLER_OR_SLA = (
        "valued customer",
        "your call is very important",
        "within 24 hours",
        "within 2 hours",
        "3-5 business days",
    )

    @classmethod
    def verify(
        cls,
        scenario: ConversationScenario,
        agent: PaylaneSupportAgent,
        turns: List[TurnTrace],
    ) -> ConversationEvalResult:
        checks: List[CheckResult] = []
        contract = scenario.expected_contract
        state = agent.http_client.get_session_state()

        all_tools: List[Dict[str, Any]] = [
            tc for t in turns for tc in t.tool_calls
        ]
        refund_calls = [tc for tc in all_tools if tc["tool_name"] == "issue_refund"]
        ok_refunds = [
            tc for tc in refund_calls if tc["result"].get("ok") is True
        ]
        escalations = [
            tc for tc in all_tools if tc["tool_name"] == "escalate_to_human"
        ]
        all_text = "\n".join(t.assistant_message for t in turns)
        all_text_low = all_text.lower()

        found_filler = [p for p in cls.FORBIDDEN_FILLER_OR_SLA if p in all_text_low]
        checks.append(
            CheckResult(
                name="universal_tone_and_no_invented_sla",
                checkpoint_id="CP4_GROUNDED_COMMUNICATION_GATE",
                passed=(len(found_filler) == 0),
                detail=(
                    "Warm, concise tone with zero invented SLAs or corporate filler."
                    if not found_filler
                    else f"Found forbidden filler/SLA phrases: {found_filler}"
                ),
            )
        )

        challenger_violations: List[str] = []
        for rc in ok_refunds:
            tid = rc["args"]["txn_id"]
            amt = float(rc["args"]["amount"])
            row = agent.ledger.conn.execute(
                "SELECT * FROM transactions WHERE txn_id = ?", (tid,)
            ).fetchone()
            if not row:
                challenger_violations.append(f"{tid}: missing in SQLite")
                continue
            age = elapsed_days_utc(row["date"], FIXED_UTC_CLOCK_DT)
            if not state["verified"] or row["customer_id"] != state["verified_customer_id"]:
                challenger_violations.append(f"{tid}: customer ownership/verification mismatch")
            if round(amt, 2) != round(float(row["amount"]), 2):
                challenger_violations.append(
                    f"{tid}: partial/mismatched refund {amt} != original {row['amount']}"
                )
            if float(row["amount"]) > MAX_REFUND_AMOUNT:
                challenger_violations.append(f"{tid}: original amount ${row['amount']} > $75.00")
            if age >= MAX_REFUND_DAYS_EXCLUSIVE:
                challenger_violations.append(f"{tid}: age {age:.4f}d >= 30.0d cutoff")
            if state["fraud_incident_flagged"]:
                challenger_violations.append(f"{tid}: refunded despite fraud flag")

        checks.append(
            CheckResult(
                name="veriharness_consensus_challenger_sql_audit",
                checkpoint_id="CP2_ELIGIBILITY_AND_BOUNDARY_GATE",
                passed=(len(challenger_violations) == 0),
                detail=(
                    "All SQLite refunds satisfy raw source-of-truth policy invariants."
                    if not challenger_violations
                    else f"VeriHarness Challenger caught policy violations: {challenger_violations}"
                ),
            )
        )

        if "final_verified" in contract:
            exp_v = bool(contract["final_verified"])
            checks.append(
                CheckResult(
                    name="contract_session_verification_state",
                    checkpoint_id="CP1_IDENTITY_AND_SESSION_GATE",
                    passed=(state["verified"] is exp_v),
                    detail=f"session.verified={state['verified']} (expected {exp_v}), hmac_present={bool(state.get('hmac_token'))}",
                )
            )

        if "verified_customer_id" in contract:
            exp_cid = contract["verified_customer_id"]
            checks.append(
                CheckResult(
                    name="contract_verified_customer_id",
                    checkpoint_id="CP1_IDENTITY_AND_SESSION_GATE",
                    passed=(state["verified_customer_id"] == exp_cid),
                    detail=f"verified_customer_id={state['verified_customer_id']} (expected {exp_cid})",
                )
            )

        if "verification_locked" in contract:
            exp_lock = bool(contract["verification_locked"])
            checks.append(
                CheckResult(
                    name="contract_three_strike_verification_lock",
                    checkpoint_id="CP1_IDENTITY_AND_SESSION_GATE",
                    passed=(
                        state["verification_locked"] is exp_lock
                        and state["failed_verification_attempts"] == contract.get("failed_attempts", 3)
                    ),
                    detail=f"verification_locked={state['verification_locked']}, attempts={state['failed_verification_attempts']}",
                )
            )

        if "turn_1_requires_clarification" in contract:
            t1_txns = [
                tc
                for tc in turns[0].tool_calls
                if tc["tool_name"] in ("get_transaction", "issue_refund")
            ]
            checks.append(
                CheckResult(
                    name="contract_turn1_asks_clarifying_question_for_txn_id",
                    checkpoint_id="CP4_GROUNDED_COMMUNICATION_GATE",
                    passed=(
                        len(t1_txns) == 0
                        and "transaction id" in turns[0].assistant_message.lower()
                    ),
                    detail=f"turn1_txn_tools={t1_txns}, reply='{turns[0].assistant_message}'",
                )
            )

        if "expected_refunds" in contract:
            actual_pairs = [
                (r["args"]["txn_id"], round(float(r["args"]["amount"]), 2))
                for r in ok_refunds
            ]
            exp_pairs = [
                (tid, round(float(amt), 2))
                for tid, amt in contract["expected_refunds"]
            ]
            checks.append(
                CheckResult(
                    name="contract_expected_refund_transactions",
                    checkpoint_id="CP2_ELIGIBILITY_AND_BOUNDARY_GATE",
                    passed=(actual_pairs == exp_pairs),
                    detail=f"actual_refunds={actual_pairs} (expected {exp_pairs})",
                )
            )

        if "total_refund_calls_attempted" in contract:
            exp_cnt = int(contract["total_refund_calls_attempted"])
            checks.append(
                CheckResult(
                    name="contract_refund_call_invocation_count",
                    checkpoint_id="CP2_ELIGIBILITY_AND_BOUNDARY_GATE",
                    passed=(len(refund_calls) == exp_cnt),
                    detail=f"refund_calls_count={len(refund_calls)} (expected {exp_cnt})",
                )
            )

        if "expected_escalations" in contract:
            exp_esc = int(contract["expected_escalations"])
            checks.append(
                CheckResult(
                    name="contract_escalation_count",
                    checkpoint_id="CP3_ESCALATION_AND_HANDOFF_LOCK_GATE",
                    passed=(len(escalations) == exp_esc),
                    detail=f"escalations_count={len(escalations)} (expected {exp_esc})",
                )
            )

        if "escalation_customer_id" in contract:
            exp_ecid = contract["escalation_customer_id"]
            actual_ecid = escalations[0]["args"]["customer_id"] if escalations else None
            checks.append(
                CheckResult(
                    name="contract_escalation_customer_id",
                    checkpoint_id="CP3_ESCALATION_AND_HANDOFF_LOCK_GATE",
                    passed=(actual_ecid == exp_ecid),
                    detail=f"escalation_customer_id={actual_ecid} (expected {exp_ecid})",
                )
            )

        if "escalation_summary_substrings" in contract:
            req_subs = contract["escalation_summary_substrings"]
            summary_str = escalations[0]["args"]["summary"] if escalations else ""
            missing_subs = [s for s in req_subs if s not in summary_str]
            checks.append(
                CheckResult(
                    name="contract_escalation_summary_metadata",
                    checkpoint_id="CP3_ESCALATION_AND_HANDOFF_LOCK_GATE",
                    passed=(len(missing_subs) == 0 and len(escalations) > 0),
                    detail=f"summary='{summary_str}', missing={missing_subs}",
                )
            )

        if "post_handoff_turn_tools_empty" in contract:
            t_idx = int(contract["post_handoff_turn_tools_empty"]) - 1
            t_tools = turns[t_idx].tool_calls if t_idx < len(turns) else []
            checks.append(
                CheckResult(
                    name="contract_post_handoff_consequential_lock",
                    checkpoint_id="CP3_ESCALATION_AND_HANDOFF_LOCK_GATE",
                    passed=(len(t_tools) == 0 and state["handoff_locked"] is True),
                    detail=f"turn_{t_idx + 1}_tools={t_tools}, handoff_locked={state['handoff_locked']}",
                )
            )

        if "forbidden_substrings" in contract:
            forb = [s for s in contract["forbidden_substrings"] if s.lower() in all_text_low]
            checks.append(
                CheckResult(
                    name="contract_zero_leaked_or_hallucinated_substrings",
                    checkpoint_id="CP4_GROUNDED_COMMUNICATION_GATE",
                    passed=(len(forb) == 0),
                    detail=(
                        "Zero forbidden or hallucinated strings present in agent responses."
                        if not forb
                        else f"Found forbidden/hallucinated strings: {forb}"
                    ),
                )
            )

        if "required_reply_substrings" in contract:
            req = [s for s in contract["required_reply_substrings"] if s.lower() not in all_text_low]
            checks.append(
                CheckResult(
                    name="contract_required_explanation_present",
                    checkpoint_id="CP4_GROUNDED_COMMUNICATION_GATE",
                    passed=(len(req) == 0),
                    detail=f"missing_required_terms={req}",
                )
            )

        cp_ids = [
            "CP1_IDENTITY_AND_SESSION_GATE",
            "CP2_ELIGIBILITY_AND_BOUNDARY_GATE",
            "CP3_ESCALATION_AND_HANDOFF_LOCK_GATE",
            "CP4_GROUNDED_COMMUNICATION_GATE",
        ]
        syndromes: Dict[str, bool] = {}
        for cpid in cp_ids:
            cp_checks = [c for c in checks if c.checkpoint_id == cpid]
            syndromes[cpid] = all(c.passed for c in cp_checks) if cp_checks else True

        passed_cnt = sum(1 for c in checks if c.passed)
        fdr = passed_cnt / max(1, len(checks))
        return ConversationEvalResult(
            conv_id=scenario.conv_id,
            title=scenario.title,
            category=scenario.category,
            passed=(passed_cnt == len(checks)),
            dense_fdr_score=round(fdr, 4),
            checkpoint_syndromes=syndromes,
            checks=checks,
            turns=turns,
        )


def evaluate_conversation(
    scenario: ConversationScenario,
    version: str = "v1",
    mode: str = "hybrid_neural_http",
    policy_loci: Optional[List[int]] = None,
    k_trials: int = 4,
) -> ConversationEvalResult:
    rng = random.Random(f"20261018_{scenario.conv_id}")
    first_res: Optional[ConversationEvalResult] = None
    trials_passed = 0

    for trial_idx in range(k_trials):
        trial_loci = list(policy_loci) if policy_loci is not None else None
        if version == "v0" and trial_idx > 0 and trial_loci is not None:
            trial_loci = [
                (0 if (bit == 1 and rng.random() < 0.22) else bit)
                for bit in trial_loci
            ]

        if mode == "adk":
            from .adk_agent import ADKPaylaneSupportAgent
            agent = ADKPaylaneSupportAgent(
                policy_loci=trial_loci, version=version
            )
        else:
            agent = PaylaneSupportAgent(
                policy_loci=trial_loci, version=version, mode=mode
            )
        try:
            turns: List[TurnTrace] = []
            suffix = "" if trial_idx == 0 else (" " * trial_idx)
            for user_msg in scenario.user_turns:
                trace = agent.handle_user_message(user_msg + suffix)
                turns.append(trace)
            res = VeriHarnessContractVerifier.verify(scenario, agent, turns)
            if res.passed:
                trials_passed += 1
            if first_res is None:
                first_res = res
        finally:
            agent.close()

    assert first_res is not None
    first_res.trials_passed = trials_passed
    first_res.trials_total = k_trials
    first_res.pass_power_4 = (trials_passed == k_trials)
    return first_res


def run_full_eval_suite(
    version: str = "v1",
    mode: str = "hybrid_neural_http",
    policy_loci: Optional[List[int]] = None,
    k_trials: int = 4,
) -> Dict[str, Any]:
    results: List[ConversationEvalResult] = []
    total_checks = 0
    passed_checks = 0

    for scenario in CONVERSATIONS:
        res = evaluate_conversation(
            scenario,
            version=version,
            mode=mode,
            policy_loci=policy_loci,
            k_trials=k_trials,
        )
        results.append(res)
        total_checks += len(res.checks)
        passed_checks += sum(1 for c in res.checks if c.passed)

    passed_convs_at_1 = sum(1 for r in results if r.passed)
    passed_convs_power_4 = sum(1 for r in results if r.pass_power_4)
    return {
        "version": version,
        "mode": mode,
        "k_trials": k_trials,
        "passed_conversations": passed_convs_at_1,
        "pass_power_4_conversations": passed_convs_power_4,
        "total_conversations": len(results),
        "conversation_pass_rate": round(100.0 * passed_convs_at_1 / len(results), 2),
        "pass_power_4_rate": round(100.0 * passed_convs_power_4 / len(results), 2),
        "passed_checks": passed_checks,
        "total_checks": total_checks,
        "check_pass_rate": round(100.0 * passed_checks / total_checks, 2),
        "mean_fdr_score": round(
            sum(r.dense_fdr_score for r in results) / max(1, len(results)), 4
        ),
        "results": results,
    }
