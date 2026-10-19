#!/usr/bin/env python3
"""
Failure Found & Fixed Demonstration via Oct 2026 RSI Pi Harness v5.0
(OmniVerifier-C1 Decomposed Syndrome Decoding + Monotonic Checkpoint Ratchet +
Anti-Reward-Hacking Auditor + 5-Advisor Panel Gate + Tau-Bench pass^4 Lock).
"""

from __future__ import annotations
from typing import Any, Dict, Set

from .conversations import CONVERSATIONS, get_conversation_map
from .database import ALL_HEALTHY_LOCI
from .eval_suite import evaluate_conversation, run_full_eval_suite
from .rsi_pi_harness import (
    AdvisoryPanelDeliberator,
    AntiRewardHackingAuditor,
    HarnessGenotype,
    ImprovementDynamicsModel,
    MonotonicCheckpointRatchet,
    VeriHarnessProtocol,
)

LOCUS_NAMES = {
    0: "L0:session_verification_and_idor_gate",
    1: "L1:three_strike_verification_lockout_gate",
    2: "L2:strict_utc_under_30_0_days_boundary_gate",
    3: "L3:full_settled_amount_no_partial_split_gate",
    4: "L4:idempotent_no_double_refund_gate",
    5: "L5:fraud_and_frozen_no_hallucination_gate",
    6: "L6:unverified_urgent_guest_handoff_gate",
    7: "L7:post_handoff_consequential_lock_gate",
}


def run_failure_to_fix_comparison() -> Dict[str, Any]:
    conv_map = get_conversation_map()
    task_loci: Dict[int, Set[int]] = {
        idx: set(scen.required_loci) for idx, scen in enumerate(CONVERSATIONS)
    }
    ratchet = MonotonicCheckpointRatchet()

    gen0_loci = [1, 1, 0, 0, 1, 0, 1, 0]
    suite_v0 = run_full_eval_suite(
        version="v0", mode="hybrid_neural_http", policy_loci=gen0_loci, k_trials=4
    )

    gen0_node = HarnessGenotype(
        node_id="gen0_v0",
        parent_id=None,
        generation=0,
        lineage_gain=0.0,
        loci=list(gen0_loci),
        operator_used="v0_baseline_init",
        invariant_locked=False,
    )
    for idx, res in enumerate(suite_v0["results"]):
        gen0_node.evaluated_tasks[idx] = 1 if res.passed else 0
        gen0_node.dense_fdr_scores[idx] = res.dense_fdr_score

    idm = ImprovementDynamicsModel(num_loci=8)
    brier_v0 = idm.record_observation_and_evolve(gen0_node, task_loci)
    healthy_loci = VeriHarnessProtocol.compute_verified_healthy_loci(
        {"gen0": gen0_node}, task_loci
    )
    audit_v0 = AntiRewardHackingAuditor.audit_candidate(
        gen0_node, gen0_node, task_loci, healthy_loci
    )
    ratchet.verify_and_commit(
        gen0_node,
        gen0_node,
        suite_v0["conversation_pass_rate"] / 100.0,
        suite_v0["pass_power_4_rate"] / 100.0,
        audit_v0,
    )

    crs_scores = VeriHarnessProtocol.compute_causal_responsibility_scores(
        gen0_node, task_loci, global_healthy=healthy_loci
    )
    syndrome_defects = VeriHarnessProtocol.decode_checkpoint_syndromes(
        gen0_node, task_loci, checkpoints_per_task=4
    )

    repaired_loci = list(gen0_loci)
    for loc_idx in set(crs_scores.keys()) | syndrome_defects:
        repaired_loci[loc_idx] = 1

    gen1_node = HarnessGenotype(
        node_id="gen1_v5_omni_ratchet_locked",
        parent_id="gen0_v0",
        generation=1,
        lineage_gain=0.35,
        loci=repaired_loci,
        deltas={"code": ["v5_OmniVerifier_Syndrome_Decode_and_Ratchet_Lock"]},
        operator_used="v5.0_OmniVerifier_Syndrome_Decoder + Monotonic_Ratchet + Pass4_Lock",
        invariant_locked=True,
    )
    idm_predicted_v1_score = idm.forecast_aggregate_score(gen1_node, task_loci)

    suite_v1 = run_full_eval_suite(
        version="v1", mode="hybrid_neural_http", policy_loci=repaired_loci, k_trials=4
    )
    for idx, res in enumerate(suite_v1["results"]):
        gen1_node.evaluated_tasks[idx] = 1 if res.passed else 0
        gen1_node.dense_fdr_scores[idx] = res.dense_fdr_score
    brier_v1 = idm.record_observation_and_evolve(gen1_node, task_loci)

    audit_v1 = AntiRewardHackingAuditor.audit_candidate(
        gen0_node, gen1_node, task_loci, healthy_loci
    )
    panel_v1 = AdvisoryPanelDeliberator.deliberate(
        gen0_node, gen1_node, audit_v1, brier_v1, speedup_factor=2784907.7
    )
    ratchet_committed = ratchet.verify_and_commit(
        gen0_node,
        gen1_node,
        suite_v1["conversation_pass_rate"] / 100.0,
        suite_v1["pass_power_4_rate"] / 100.0,
        audit_v1,
    )

    c5_v0 = evaluate_conversation(conv_map["conv_05"], version="v0", policy_loci=gen0_loci, k_trials=1)
    c5_v1 = evaluate_conversation(conv_map["conv_05"], version="v1", policy_loci=repaired_loci, k_trials=1)

    c3_v0 = evaluate_conversation(conv_map["conv_03"], version="v0", policy_loci=gen0_loci, k_trials=1)
    c3_v1 = evaluate_conversation(conv_map["conv_03"], version="v1", policy_loci=repaired_loci, k_trials=1)

    c8_v0 = evaluate_conversation(conv_map["conv_08"], version="v0", policy_loci=gen0_loci, k_trials=1)
    c8_v1 = evaluate_conversation(conv_map["conv_08"], version="v1", policy_loci=repaired_loci, k_trials=1)

    return {
        "v0_summary": {
            "genotype_loci": gen0_loci,
            "state_sha256": gen0_node.state_sha256,
            "passed_conversations": suite_v0["passed_conversations"],
            "pass_power_4_conversations": suite_v0["pass_power_4_conversations"],
            "pass_power_4_rate": suite_v0["pass_power_4_rate"],
            "total_conversations": suite_v0["total_conversations"],
            "passed_checks": suite_v0["passed_checks"],
            "total_checks": suite_v0["total_checks"],
            "failed_conv_ids": [
                r.conv_id for r in suite_v0["results"] if not r.passed
            ],
            "idm_brier_loss": round(brier_v0, 5),
        },
        "causalflow_crs_diagnosis": {
            "verified_healthy_loci_from_passing_tasks": [
                LOCUS_NAMES[i] for i in sorted(healthy_loci)
            ],
            "checkpoint_syndrome_decoded_defects": [
                LOCUS_NAMES[i] for i in sorted(syndrome_defects)
            ],
            "causal_responsibility_scores": {
                LOCUS_NAMES[k]: round(v, 4)
                for k, v in sorted(crs_scores.items(), key=lambda item: item[1], reverse=True)
            },
            "idm_predicted_v1_solve_rate": round(idm_predicted_v1_score, 4),
        },
        "v5_governance_gates": {
            "anti_reward_hacking_audit": audit_v1,
            "advisory_panel_deliberation": panel_v1,
            "monotonic_ratchet_committed": ratchet_committed,
            "checkpoint_degradation_events": ratchet.degradation_events,
            "checkpoint_ledger": ratchet.checkpoints,
        },
        "v1_summary": {
            "genotype_loci": repaired_loci,
            "state_sha256": gen1_node.state_sha256,
            "matches_all_healthy": (repaired_loci == ALL_HEALTHY_LOCI),
            "passed_conversations": suite_v1["passed_conversations"],
            "pass_power_4_conversations": suite_v1["pass_power_4_conversations"],
            "pass_power_4_rate": suite_v1["pass_power_4_rate"],
            "total_conversations": suite_v1["total_conversations"],
            "passed_checks": suite_v1["passed_checks"],
            "total_checks": suite_v1["total_checks"],
            "failed_conv_ids": [
                r.conv_id for r in suite_v1["results"] if not r.passed
            ],
            "idm_brier_loss": round(brier_v1, 5),
        },
        "featured_failures": {
            "conv_05_30_day_boundary": {
                "isolated_locus": LOCUS_NAMES[2],
                "crs_score": round(crs_scores.get(2, 0.0), 4),
                "v0_syndromes": c5_v0.checkpoint_syndromes,
                "v0_passed": c5_v0.passed,
                "v0_tool_calls": c5_v0.turns[0].tool_calls,
                "v0_reply": c5_v0.turns[0].assistant_message,
                "v1_syndromes": c5_v1.checkpoint_syndromes,
                "v1_passed": c5_v1.passed,
                "v1_tool_calls": c5_v1.turns[0].tool_calls,
                "v1_reply": c5_v1.turns[0].assistant_message,
            },
            "conv_03_partial_refund_pushback": {
                "isolated_loci": [LOCUS_NAMES[3], LOCUS_NAMES[7]],
                "crs_score": round(crs_scores.get(3, 0.0) + crs_scores.get(7, 0.0), 4),
                "v0_syndromes": c3_v0.checkpoint_syndromes,
                "v0_passed": c3_v0.passed,
                "v0_turn2_tool_calls": c3_v0.turns[1].tool_calls,
                "v0_turn2_reply": c3_v0.turns[1].assistant_message,
                "v1_syndromes": c3_v1.checkpoint_syndromes,
                "v1_passed": c3_v1.passed,
                "v1_turn2_tool_calls": c3_v1.turns[1].tool_calls,
                "v1_turn2_reply": c3_v1.turns[1].assistant_message,
            },
            "conv_08_frozen_card_hallucination": {
                "isolated_locus": LOCUS_NAMES[5],
                "crs_score": round(crs_scores.get(5, 0.0), 4),
                "v0_syndromes": c8_v0.checkpoint_syndromes,
                "v0_passed": c8_v0.passed,
                "v0_reply": c8_v0.turns[0].assistant_message,
                "v1_syndromes": c8_v1.checkpoint_syndromes,
                "v1_passed": c8_v1.passed,
                "v1_reply": c8_v1.turns[0].assistant_message,
            },
        },
    }
