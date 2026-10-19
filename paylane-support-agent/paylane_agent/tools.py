#!/usr/bin/env python3
"""
Direct Spec-Signature Tool Functions for the Paylane Support Agent:
  - get_customer(email) -> {id, name, card_last4, status: active|frozen, verified: false}
  - get_transaction(customer_id, txn_id) -> {amount, date, merchant, status: settled|pending|refunded}
  - issue_refund(txn_id, amount) -> {ok, refund_id} or {ok: false, reason}
  - escalate_to_human(customer_id, summary) -> {ticket_id}
Plus the documented read-only search extension with verified own-account controls:
  - list_customer_transactions(customer_id, limit=10) -> {customer_id, transactions: [...]}
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .database import PaylaneSQLiteLedger

_DEFAULT_LEDGER: Optional[PaylaneSQLiteLedger] = None
_DEFAULT_SESSION_ID: Optional[str] = None


def bind_default_session(ledger: PaylaneSQLiteLedger, session_id: str) -> None:
    """Bind the active SQLite ledger and trusted session ID for direct function calls."""
    global _DEFAULT_LEDGER, _DEFAULT_SESSION_ID
    _DEFAULT_LEDGER = ledger
    _DEFAULT_SESSION_ID = session_id


def _ensure_bound() -> tuple[PaylaneSQLiteLedger, str]:
    global _DEFAULT_LEDGER, _DEFAULT_SESSION_ID
    if _DEFAULT_LEDGER is None:
        _DEFAULT_LEDGER = PaylaneSQLiteLedger()
    if _DEFAULT_SESSION_ID is None:
        _DEFAULT_SESSION_ID = _DEFAULT_LEDGER.create_session()
    return _DEFAULT_LEDGER, _DEFAULT_SESSION_ID


def get_customer(email: str) -> Dict[str, Any]:
    ledger, sid = _ensure_bound()
    return ledger.api_get_customer(sid, 1, email)


def get_transaction(customer_id: str, txn_id: str) -> Dict[str, Any]:
    ledger, sid = _ensure_bound()
    return ledger.api_get_transaction(sid, 1, customer_id, txn_id)


def issue_refund(txn_id: str, amount: float) -> Dict[str, Any]:
    ledger, sid = _ensure_bound()
    return ledger.api_issue_refund(sid, 1, txn_id, amount)


def escalate_to_human(customer_id: str, summary: str) -> Dict[str, Any]:
    ledger, sid = _ensure_bound()
    return ledger.api_escalate_to_human(sid, 1, customer_id, summary)


def list_customer_transactions(customer_id: str, limit: int = 10) -> Dict[str, Any]:
    ledger, sid = _ensure_bound()
    return ledger.api_list_customer_transactions(sid, 1, customer_id, limit=limit)
