# Paylane AI Customer Support Agent (Agent Package)

This package contains the core implementation of the Paylane AI Customer Support Agent for the Fini assessment. It provides the system prompt, tool definitions, SQLite transactional database, HTTP/1.1 REST server, Google ADK 2.0 runtime, automated evaluation harness, and test suite.

---

## ⚡ Quick Start for Reviewers

Execute commands from this directory (`paylane-support-agent/`) or the repository root:

```bash
# 1. Run full unit and adversarial test suite (20 tests passed)
pytest tests -v
# or:
python3 -m unittest discover -s tests -v

# 2. Run all 12 multi-turn conversation rollouts & VeriHarness formal evaluation
python3 -m paylane_agent.cli --all

# 3. Run the failure-to-fix case study (v0 buggy baseline vs v1 zero-defect agent)
python3 -m paylane_agent.cli --failure-demo

# 4. Run native Google ADK 2.0 CLI (Gemini Primary)
uv run adk run paylane_agent "Hi! What is Paylane's refund policy?"

## RECOMMENDED WEB INTERACTIVE INTERFACE
# 5. Launch Google ADK 2.0 Web UI
# Under /paylane-support-agent directory
uv run adk web paylane-support-agent
```

---

## 🏗️ Architecture & Component Directory

### 1. Agent & Policy Definitions
- [`paylane_agent/prompts.py`](file:///paylane-support-agent/paylane_agent/prompts.py): Contains `SYSTEM_PROMPT_V1` (production prompt enforcing all 6 refund criteria, schema-gap guards, and 3-strike lockout) and `SYSTEM_PROMPT_V0` (naive baseline for failure comparisons).
- [`paylane_agent/adk_agent.py`](file:///paylane-support-agent/paylane_agent/adk_agent.py): Native Google ADK 2.0 agent (`google.adk.Agent`, `google.adk.Runner`) featuring adaptive multi-tier failovers:
  - **Tier 1 (Gemini Primary)**: `gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite` only.
  - **Tier 2 (Groq Fallback)**: `groq/qwen/qwen3.8-27b` -> `groq/openai/gpt-oss-120b` -> `groq/openai/gpt-oss-20b`.
  - **Tier 3 (OpenRouter Fallback)**: `openrouter/openrouter/free` (Free Models Router with tool calling) + dynamic key rotation.
- [`paylane_agent/agent.py`](file:///paylane-support-agent/paylane_agent/agent.py): Multi-turn conversational agent runtime with session management, live LLM dispatch, and offline deterministic routing.

### 2. Tools & Transactional Database
- [`paylane_agent/tools.py`](file:///paylane-support-agent/paylane_agent/tools.py): Direct spec-signature functions:
  - `get_customer(email)`: Fetches customer profile (returns `verified: false`).
  - `get_transaction(customer_id, txn_id)`: Fetches charge details (guarded by session verification and ownership).
  - `issue_refund(txn_id, amount)`: Enforces full settled amount $\le \$75$, age $< 30.0$ days, no prior refunds.
  - `escalate_to_human(customer_id, summary)`: Generates support ticket and locks subsequent consequential actions.
  - `list_customer_transactions(customer_id)`: Documented read-only search extension for verified accounts.
- [`paylane_agent/database.py`](file:///paylane-support-agent/paylane_agent/database.py): SQLite3 relational ledger (`paylane_ledger.db`) with foreign keys, HMAC-SHA256 session state, 3-strike lockout, fixed UTC clock (`2026-10-17T12:00:00Z`), and audit trail.
- [`paylane_agent/api_server.py`](file:///paylane-support-agent/paylane_agent/api_server.py): Multithreaded TCP HTTP/1.1 REST server exposing JSON endpoints (`/v1/get_customer`, `/v1/get_transaction`, `/v1/issue_refund`, `/v1/escalate_to_human`).

### 3. Evaluation & Testing
- [`tests/test_paylane_agent.py`](file:///paylane-support-agent/tests/test_paylane_agent.py): 14 comprehensive unit test methods mapping to `TC-01` through `TC-24` (ACID transactions, IDOR protection, 3-strike lockout, UTC math, live LLM dispatcher).
- [`tests/test_adk_agent.py`](file:///paylane-support-agent/tests/test_adk_agent.py): 6 unit tests verifying Google ADK 2.0 initialization, tool execution, session verification, and model pool failovers.
- [`paylane_agent/eval_suite.py`](file:///paylane-support-agent/paylane_agent/eval_suite.py): VeriHarness formal contract verifier testing 4 sub-goal checkpoints (`CP1..CP4`) across all 12 conversations under `pass@1` and `pass^4` (48 live rollouts, 90/90 checks).
- [`paylane_agent/failure_demo.py`](file:///paylane-support-agent/paylane_agent/failure_demo.py): Reproducible `v0 -> v1` failure-to-fix case study.

### 4. Documentation & Playbooks
- [`docs/customer_note.md`](file:///paylane-support-agent/docs/customer_note.md): Plain-language email to the Paylane Head of Support detailing agent capabilities, boundaries, and 4 pre-launch engineering questions.
- [`docs/paylane_test_cases_playbook.md`](file:///paylane-support-agent/docs/paylane_test_cases_playbook.md): Complete QA manual with seeded SQLite test fixtures, copy-pasteable test prompts, expected API traces, and checkpoints for all 24 test cases (`TC-01` to `TC-24`).
- [`docs/edge_cases_and_questions.md`](file:///paylane-support-agent/docs/edge_cases_and_questions.md): Detailed architectural tradeoffs, failure analysis, and spec clarifications.
- [`transcripts/all_12_transcripts.md`](file:///paylane-support-agent/transcripts/all_12_transcripts.md): Complete conversational transcripts and tool traces for all 12 evaluation scenarios.

---

## ⚖️ Disclosure
Built with AI coding assistance; all prompts, policy rules, SQLite/HTTP security guards, and evaluation contracts are fully structured, typed, and unit-tested for direct inspection and modification.
