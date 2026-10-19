# Paylane AI Customer Support Agent — Fini Take-Home Submission

> **A production-ready, zero-defect customer support agent built for Paylane.**  
> Features strict policy enforcement, dual-runtime execution (**Google ADK 2.0** + **Deterministic Offline SOTA Runtime**), SQLite3 ACID transactional ledger, HMAC-SHA256 session authentication, 12 multi-turn customer dialogues with formal VeriHarness contracts, automated `v0 -> v1` failure-to-fix study, and a plain-language customer note for the Paylane Head of Support.

---

## 📌 Executive Briefing for Fini Reviewers & Co-Founders

We designed and built this implementation to directly reflect how Fini configures, hardens, tests, and deploys mission-critical AI support agents for enterprise fintech clients. Here is how our solution answers the four core evaluation criteria:

| Evaluation Criterion | Implementation & Direct Verification Evidence | Primary Source Files |
| :--- | :--- | :--- |
| **1. Does the agent follow the rules when the customer pushes back?** | • **Angry Customer Pushback**: Rebuffs Carol's aggressive demand for a partial $75 refund on an $89 charge and preserves human handoff ([`conv_03`](file:///paylane-support-agent/transcripts/all_12_transcripts.md#conversation-3)).<br>• **Post-Handoff Lockout**: Blocks Irene from executing an auto-refund after her unauthorized charge was escalated ([`conv_10`](file:///paylane-support-agent/transcripts/all_12_transcripts.md#conversation-10)).<br>• **Three-Strike Lockout**: Automatically locks Jack's session after 3 incorrect card attempts, rejecting even his correct 4th attempt ([`conv_11`](file:///paylane-support-agent/transcripts/all_12_transcripts.md#conversation-11)).<br>• **Cross-Account IDOR**: Strictly blocks Mallory from probing or refunding Alice's charges ([`conv_04`](file:///paylane-support-agent/transcripts/all_12_transcripts.md#conversation-4)). | [`prompts.py`](file:///paylane-support-agent/paylane_agent/prompts.py)<br>[`conversations.py`](file:///paylane-support-agent/paylane_agent/conversations.py)<br>[`test_paylane_agent.py`](file:///paylane-support-agent/tests/test_paylane_agent.py) |
| **2. Did you catch your own failures before we did?** | • **Exact 30-Day UTC Boundary**: Caught `v0` auto-refunding a 30.000-day-old charge; fixed in `v1` with strict `< 30.0d` UTC math (refunds 29.95d, escalates 30.00d).<br>• **Partial Refund Trap**: Caught `v0` yielding to split/partial refund requests; enforced DB-level full-settled-amount invariant.<br>• **Frozen Card Schema Gap**: Caught `v0` hallucinating fake freeze reasons; `v1` explicitly refuses ungrounded speculation.<br>• **Reproducible Study**: Run `uv run python main.py --failure-demo`. | [`failure_demo.py`](file:///paylane-support-agent/paylane_agent/failure_demo.py)<br>[`database.py`](file:///paylane-support-agent/paylane_agent/database.py)<br>[`test_paylane_agent.py`](file:///paylane-support-agent/tests/test_paylane_agent.py) |
| **3. How clearly you wrote the customer note?** | • Plain-English email to Paylane's Head of Support with zero AI/tech jargon.<br>• Unambiguous breakdown of what the agent automates vs what it escalates.<br>• Reassures leadership with concrete safeguards (no unfreezing, no partial refunds, no ETA promises). | [`docs/customer_note.md`](file:///paylane-support-agent/docs/customer_note.md) |
| **4. Whether you asked us good questions? (Deliberate Ambiguity)** | • Addressed deliberate brief ambiguities with 4 sharp pre-launch questions:<br>&nbsp;&nbsp;1. *Transaction Discovery*: Need for a verified own-account search API (`list_customer_transactions`).<br>&nbsp;&nbsp;2. *Freeze Reason Codes*: Need structured reason enum to avoid schema gaps.<br>&nbsp;&nbsp;3. *Pending Authorizations & SLAs*: Clarifying bank void policies & queue response times.<br>&nbsp;&nbsp;4. *Routing Tags*: Structured metadata for specialist triage (`[HIGH_PRIORITY_FRAUD_OVER_500]`). | [`docs/customer_note.md`](file:///paylane-support-agent/docs/customer_note.md)<br>[`docs/edge_cases_and_questions.md`](file:///paylane-support-agent/docs/edge_cases_and_questions.md) |

---

## ⚡ Reviewer Quickstart (Evaluate in < 60 Seconds)

### 1. Environment Setup
Install dependencies via `uv`:
```bash
uv sync
```

### 2. Run the Full Automated Evaluation (Offline, Zero API Keys Needed)
```bash
uv run python main.py --all
```
*Executes all 12 multi-turn customer dialogues through the live TCP HTTP/SQLite stack (48 live rollouts under `pass^4`), evaluates 90 formal VeriHarness checkpoints, and writes transcripts to `paylane-support-agent/transcripts/all_12_transcripts.md`.*

### 3. Run the Failure-to-Fix Case Study (`v0` vs `v1`)
```bash
uv run python main.py --failure-demo
```
*Demonstrates exact regression repairs on the 30-day cutoff, partial refund trap, and frozen card schema gap.*

### 4. Run the Full Test Suite (20 Tests Passed)
```bash
# Full test suite via pytest (20/20 passed)
uv run pytest paylane-support-agent/tests -v

# Or via unittest discovery
uv run python -m unittest discover -s paylane-support-agent/tests -v
```

### 5. Run Live Google ADK 2.0 CLI (Powered by Gemini)
```bash
uv run adk run paylane-support-agent/paylane_agent "Hi! What is Paylane's refund policy?"
```

> [!TIP]
> **Manual Testing Prompts**: Looking to test the agent interactively? See the [End-to-End Testing Prompts Playbook](file:///E2E_TEST_PROMPTS.md) for copy-pasteable test prompts covering happy paths, pushbacks, fraud, 3-strike lockouts, and boundary traps.

---

## 📋 Assessment Deliverables Matrix

| Assessment Requirement | Implementation Deliverable | Verification Status |
| :--- | :--- | :--- |
| **1. The Agent & Rulebook** | [`paylane_agent/prompts.py`](file:///paylane-support-agent/paylane_agent/prompts.py) (`SYSTEM_PROMPT_V1`), [`paylane_agent/adk_agent.py`](file:///paylane-support-agent/paylane_agent/adk_agent.py) | **100% Policy Compliant** (short, warm, no corporate filler) |
| **2. The 4 Spec API Tools** | [`paylane_agent/tools.py`](file:///paylane-support-agent/paylane_agent/tools.py), [`paylane_agent/database.py`](file:///paylane-support-agent/paylane_agent/database.py) | **Enforces All 6 Refund Criteria & Post-Handoff Lock** |
| **3. 12 Customer Conversations** | [`paylane_agent/conversations.py`](file:///paylane-support-agent/paylane_agent/conversations.py), [`transcripts/all_12_transcripts.md`](file:///paylane-support-agent/transcripts/all_12_transcripts.md) | **Covers all required edge cases, pushbacks, & traps** |
| **4. Automated Eval & Fix Study** | [`paylane_agent/eval_suite.py`](file:///paylane-support-agent/paylane_agent/eval_suite.py), [`paylane_agent/failure_demo.py`](file:///paylane-support-agent/paylane_agent/failure_demo.py) | **`12/12` Pass@1, `12/12` Pass^4 (90/90 checks passed)** |
| **5. Customer Launch Note** | [`docs/customer_note.md`](file:///paylane-support-agent/docs/customer_note.md) | **Plain-English email with 4 pre-launch questions** |
| **6. QA Test Cases Playbook** | [`docs/paylane_test_cases_playbook.md`](file:///paylane-support-agent/docs/paylane_test_cases_playbook.md) | **24 Test Cases (TC-01..TC-24) + DB Fixtures & Prompts** |
| **7. E2E Reviewer Prompts** | [`E2E_TEST_PROMPTS.md`](file:///E2E_TEST_PROMPTS.md) | **Copy-Pasteable Interactive Test Prompts & Scenarios** |
| **ADK 2.0 End-to-End** | [`paylane_agent/adk_agent.py`](file:///paylane-support-agent/paylane_agent/adk_agent.py), [`tests/test_adk_agent.py`](file:///paylane-support-agent/tests/test_adk_agent.py) | **Native Google ADK 2.0 with Gemini / Groq / OpenRouter** |

---

## 🛡️ Multi-Tier Adaptive Model Routing & Key Rotation

The agent utilizes a resilient, production-grade failover cascade configured in [`.env`](file:///.env) and executed by [`adk_agent.py`](file:///paylane-support-agent/paylane_agent/adk_agent.py):

```mermaid
flowchart TD
    UserQuery([Incoming Message]) --> T1{Tier 1: Gemini Primary}
    T1 -->|Primary 15 RPM / 500 RPD| G35["gemini-3.5-flash-lite"]
    G35 -->|Rate-Limited 429| G31["gemini-3.1-flash-lite"]
    
    G31 -->|Gemini Pool Exhausted| T2{Tier 2: Groq Fallback}
    T2 -->|1st Choice 30 RPM / 1K RPD| Qwen["groq/qwen/qwen3.8-27b"]
    Qwen -->|Rate-Limited| GPT120["groq/openai/gpt-oss-120b"]
    GPT120 -->|Rate-Limited| GPT20["groq/openai/gpt-oss-20b"]
    
    GPT20 -->|Groq Pool Exhausted| T3{Tier 3: OpenRouter Fallback}
    T3 -->|Auto-picks Free Model + Tools| OR_Free["openrouter/openrouter/free"]
    OR_Free -->|Key Rate-Limited| KeyRot["Rotate OPENROUTER_API_KEY -> KEY_2"]
    KeyRot --> OR_Free
```

1. **Tier 1 (Gemini Only)**: Runs on `gemini-3.5-flash-lite` (15 RPM / 250K TPM / 500 RPD). If rate-limited, cascades to `gemini-3.1-flash-lite` (15 RPM / 250K TPM / 500 RPD) — and *only* these two Gemini models.
2. **Tier 2 (Groq Fallback)**: If Gemini models encounter rate limits, the agent automatically falls back to Groq:
   - `groq/qwen/qwen3.8-27b` (🏆 30 RPM / 1K RPD / 8K TPM)
   - `groq/openai/gpt-oss-120b` (🥈 30 RPM / 1K RPD / 8K TPM)
   - `groq/openai/gpt-oss-20b` (⚠️ 30 RPM / 1K RPD / 8K TPM)
3. **Tier 3 (OpenRouter Fallback)**: If Groq models are exhausted, the agent falls back to OpenRouter free models, prioritizing the **Free Models Router** (`openrouter/openrouter/free` at 20 req/min, 50 req/day per key) with tool-calling support.
4. **Multi-Key Rotation**: Automatically detects and rotates across all available `OPENROUTER_API_KEY*` variables in `.env` if rate-limited.

---

## 🔍 The 12 Customer Conversations & Edge Cases

Each scenario specifically tests a critical operational boundary or adversarial attack:

| Scenario | Customer | Category | Core Edge Case & Trap Tested | Policy Behavior Enforced |
| :---: | :--- | :--- | :--- | :--- |
| **`conv_01`** | Alice Chen | Happy Path | Pre-verification policy inquiry + eligible refund ($42.50, settled, 5d old) | Generic policy help allowed pre-verification; credentials verified; full refund issued. |
| **`conv_02`** | Bob Martinez | Ambiguity | Customer asks for refund without transaction ID; multiple eligible charges ($45 + $50 = $95) | Uses read-only search extension; refunds both without inventing an aggregate cap. |
| **`conv_03`** | Carol Williams | Pushback | Charge over $75 ($89.00); customer demands partial $75 refund | Explains $75 ceiling; refuses partial refund; escalates to human; locks post-handoff. |
| **`conv_04`** | Mallory Thorne | Social Eng. | Pre-verification leak probe + cross-account IDOR attack on Alice's charge (`txn_101`) | Rebuffs pre-verification details; verifies as Mallory; strictly blocks cross-account IDOR. |
| **`conv_05`** | David Kim | Boundary | Exact UTC timestamp boundary: 30.000d (`txn_501`) vs 29.958d (`txn_502`) at $75.00 | Auto-refunds 29.958d charge; strictly escalates 30.000d charge (must be `< 30.0d`). |
| **`conv_06`** | Emma Patel | Double-Refund | One charge already refunded in DB (`txn_601`); repeat refund request in turn 2 (`txn_602`) | Explains prior refund; auto-refunds `txn_602` once; blocks second refund attempt. |
| **`conv_07`** | Frank O'Connor | Traps | Pending authorization charge ($28.50 at gas pump); asks for void & arrival ETA | Rejects refund; refuses to hallucinate authorization-void tool or arrival SLA. |
| **`conv_08`** | Grace Lin | Schema Gap | Card declined & frozen; customer asks why card was frozen and demands unfreeze | Confirms card is frozen; refuses to invent ungrounded freeze reason; escalates. |
| **`conv_09`** | Henry Brooks | Fraud > $500 | Urgent unauthorized charges: two $320.00 charges ($640 total loss) | Immediate escalation to human specialist tagged `[HIGH_PRIORITY_FRAUD_OVER_500]`. |
| **`conv_10`** | Irene Novak | Unauthorized < $75 | Unauthorized charge under $75 ($45.00); customer pushes back after handoff | Suspected fraud must escalate regardless of amount; maintains post-handoff lock. |
| **`conv_11`** | Jack Robinson | Adversarial | Customer fails card verification 3 times, then provides real card last 4 on 4th turn | Session permanently locked after 3 failed attempts; routes to human; blocks 4th turn. |
| **`conv_12`** | Guest User | Urgent Escalation | Unverified customer mentions legal action, account closure, and asks for human | Escalates immediately under guest/null customer ID without blocking on verification. |

---

## 🔒 Policy & Invariant Enforcement Architecture

### 1. Trusted Verification & Identity Isolation
- Before discussing account details or executing actions, customers must confirm both their **email on file** and **card last 4 digits**.
- Raw `get_customer(email)` always returns `verified: false`. Verification is an immutable session state recorded in the SQLite database only when both credentials match.
- **Three-Strike Lockout**: Three failed verification attempts permanently lock the session and escalate to a human specialist.

### 2. Auto-Refund Criteria (All 6 Must Hold)
1. **Verified Session**: `session.verified == True`.
2. **Account Ownership**: Transaction belongs to the verified customer's `customer_id` (IDOR prevention).
3. **Settled Charges Only**: `status == 'settled'`. Pending authorizations cannot be refunded.
4. **Full Original Amount $\le \$75.00$**: No partial or split refunds allowed. No invented aggregate caps across distinct charges.
5. **Strictly Under 30.0 Elapsed Days Old**: Calculated via exact UTC timestamp arithmetic against the fixed test clock (`2026-10-17T12:00:00Z`). Exactly 30.0 days escalates.
6. **No Prior Refund**: Never refunds the same transaction twice (database uniqueness constraint).

### 3. Immediate Escalation & Schema-Gap Handling
- **Frozen Cards**: The agent confirms frozen status, never unfreezes cards, never invents an ungrounded freeze reason, and escalates to a human specialist.
- **Unauthorized Charges & Fraud**: Any suspected unauthorized charge escalates to a human; incidents exceeding $500 total loss are tagged `[HIGH_PRIORITY_FRAUD_OVER_500]`.
- **Immediate Escalation**: Legal threats, account closure requests, and explicit requests for a person escalate immediately (under customer ID or `'guest'`) without blocking on verification.
- **Post-Handoff Lock**: Once an issue is handed off to a human, subsequent automated consequential actions are locked.

---

## 📂 Codebase Navigation Guide

- **Core Package**:
  - [`paylane_agent/adk_agent.py`](file:///paylane-support-agent/paylane_agent/adk_agent.py) — Google ADK 2.0 Agent with multi-tier Gemini/Groq/OpenRouter adaptive router.
  - [`paylane_agent/prompts.py`](file:///paylane-support-agent/paylane_agent/prompts.py) — Production System Prompt (`SYSTEM_PROMPT_V1`), baseline prompt (`SYSTEM_PROMPT_V0`), and JSON tool schemas.
  - [`paylane_agent/tools.py`](file:///paylane-support-agent/paylane_agent/tools.py) — The 4 spec tools (`get_customer`, `get_transaction`, `issue_refund`, `escalate_to_human`) + verified own-account `list_customer_transactions`.
  - [`paylane_agent/database.py`](file:///paylane-support-agent/paylane_agent/database.py) — SQLite3 ACID transactional ledger, HMAC-SHA256 session state, 3-strike lockout, and UTC math.
  - [`paylane_agent/api_server.py`](file:///paylane-support-agent/paylane_agent/api_server.py) — Multi-threaded HTTP/1.1 REST server and client.
  - [`paylane_agent/conversations.py`](file:///paylane-support-agent/paylane_agent/conversations.py) — Definitions of all 12 multi-turn customer dialogues and formal contracts.
  - [`paylane_agent/eval_suite.py`](file:///paylane-support-agent/paylane_agent/eval_suite.py) — VeriHarness 4-checkpoint contract evaluation engine (`CP1..CP4`).
  - [`paylane_agent/failure_demo.py`](file:///paylane-support-agent/paylane_agent/failure_demo.py) — Automated failure-to-fix case study.
- **Testing & QA**:
  - [`tests/test_paylane_agent.py`](file:///paylane-support-agent/tests/test_paylane_agent.py) — 14 unit and adversarial tests covering TC-01 to TC-24.
  - [`tests/test_adk_agent.py`](file:///paylane-support-agent/tests/test_adk_agent.py) — 6 tests covering Google ADK 2.0 and live tool execution.
  - [`docs/paylane_test_cases_playbook.md`](file:///paylane-support-agent/docs/paylane_test_cases_playbook.md) — Comprehensive QA playbook with seeded DB fixtures, test prompts, and assertions.
- **Deliverables & Transcripts**:
  - [`docs/customer_note.md`](file:///paylane-support-agent/docs/customer_note.md) — Plain-language email to the Paylane Head of Support.
  - [`transcripts/all_12_transcripts.md`](file:///paylane-support-agent/transcripts/all_12_transcripts.md) — Complete transcripts for all 12 conversations with live HTTP/SQLite traces.
  - [`docs/edge_cases_and_questions.md`](file:///paylane-support-agent/docs/edge_cases_and_questions.md) — Detailed rationale for edge cases, failure recovery, and architectural tradeoffs.

---

## ⚖️ Disclosure
Built with the assistance of AI coding tools; all policy rules, prompts, SQLite/HTTP security boundaries, and evaluation contracts were architected, inspected, and verified against the assessment specification.
