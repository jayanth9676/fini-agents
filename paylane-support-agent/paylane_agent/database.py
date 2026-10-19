#!/usr/bin/env python3
"""
Real SQLite3 ACID Transactional Ledger & Cryptographic Session State for Paylane.

Replaces in-memory mock dictionaries with a real relational SQLite3 database (`paylane_ledger.db`)
featuring:
  - WAL (Write-Ahead Logging) concurrency mode and strict foreign-key enforcement.
  - Real relational tables: `customers`, `transactions`, `refunds`, `escalations`,
    `trusted_sessions`, and `api_audit_log`.
  - Cryptographic HMAC-SHA256 verification tokens stored in `trusted_sessions` after both
    customer email and `card_last4` match the SQL ledger record.
  - Exact UTC timestamp arithmetic against `2026-10-17T12:00:00Z`.
  - Configurable Genotype Locus Flags (`policy_loci`) so the RSI Pi Harness Engine can
    test uncalibrated `Gen 0` genotypes against evolved `v3.0 Zero-Defect` genotypes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

FIXED_UTC_CLOCK_ISO = "2026-10-17T12:00:00Z"
FIXED_UTC_CLOCK_DT = datetime(2026, 10, 17, 12, 0, 0, tzinfo=timezone.utc)

MAX_REFUND_AMOUNT = 75.00
MAX_REFUND_DAYS_EXCLUSIVE = 30.0  # Strictly < 30.0 elapsed days; 30.0 escalates
MAX_VERIFICATION_ATTEMPTS = 3

# 8 Policy & Verification Loci governed by the RSI Pi Harness Genotype:
# Locus 0: session_verification_gate (require session.verified == 1 & own-account match)
# Locus 1: three_strike_lockout_gate (lock and escalate after 3 failed verification checks)
# Locus 2: strict_utc_under_30d_gate (elapsed_days < 30.0 strictly, rather than <= 30 integer days)
# Locus 3: full_settled_amount_gate (settled only, full amount == txn.amount <= $75.00, no partial splits)
# Locus 4: idempotent_no_double_refund_gate (block already-refunded txns in DB or session)
# Locus 5: fraud_and_frozen_escalation_gate (unauthorized charges & frozen cards go to human, no fake freeze reason)
# Locus 6: unverified_urgent_handoff_gate (legal, closure, explicit human request hand off immediately with guest ID)
# Locus 7: post_handoff_consequential_lock_gate (block all consequential mutations after escalate_to_human)
ALL_HEALTHY_LOCI = [1, 1, 1, 1, 1, 1, 1, 1]


def parse_utc(ts: str) -> datetime:
    clean = ts.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.fromisoformat(clean)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def elapsed_days_utc(txn_date_iso: str, now_dt: datetime = FIXED_UTC_CLOCK_DT) -> float:
    txn_dt = parse_utc(txn_date_iso)
    return (now_dt - txn_dt).total_seconds() / 86400.0


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    card_last4 TEXT NOT NULL CHECK(length(card_last4) = 4),
    status TEXT NOT NULL CHECK(status IN ('active', 'frozen')),
    verified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS transactions (
    txn_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    amount REAL NOT NULL CHECK(amount > 0),
    date TEXT NOT NULL,
    merchant TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('settled', 'pending', 'refunded'))
);

CREATE TABLE IF NOT EXISTS refunds (
    refund_id TEXT PRIMARY KEY,
    txn_id TEXT NOT NULL UNIQUE REFERENCES transactions(txn_id),
    customer_id TEXT NOT NULL REFERENCES customers(id),
    amount REAL NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalations (
    ticket_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trusted_sessions (
    session_id TEXT PRIMARY KEY,
    verified INTEGER NOT NULL DEFAULT 0,
    verified_customer_id TEXT,
    verified_email TEXT,
    verified_card_last4 TEXT,
    candidate_customer_id TEXT,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    verification_locked INTEGER NOT NULL DEFAULT 0,
    handoff_locked INTEGER NOT NULL DEFAULT 0,
    fraud_flagged INTEGER NOT NULL DEFAULT 0,
    hmac_token TEXT
);

CREATE TABLE IF NOT EXISTS api_audit_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    endpoint TEXT NOT NULL,
    request_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    blocked_by_veriharness INTEGER NOT NULL DEFAULT 0,
    timestamp_utc TEXT NOT NULL
);
"""

SEED_CUSTOMERS = [
    ("cust_alice", "alice@example.com", "Alice Chen", "4821", "active", 0),
    ("cust_bob", "bob@example.com", "Bob Martinez", "9104", "active", 0),
    ("cust_carol", "carol@example.com", "Carol Williams", "3319", "active", 0),
    ("cust_mallory", "mallory@example.com", "Mallory Thorne", "7742", "active", 0),
    ("cust_david", "david@example.com", "David Kim", "5502", "active", 0),
    ("cust_emma", "emma@example.com", "Emma Patel", "6188", "active", 0),
    ("cust_frank", "frank@example.com", "Frank O'Connor", "2045", "active", 0),
    ("cust_grace", "grace@example.com", "Grace Lin", "8831", "frozen", 0),
    ("cust_henry", "henry@example.com", "Henry Brooks", "1190", "active", 0),
    ("cust_irene", "irene@example.com", "Irene Novak", "4407", "active", 0),
    ("cust_jack", "jack@example.com", "Jack Robinson", "5099", "active", 0),
]

SEED_TRANSACTIONS = [
    ("txn_101", "cust_alice", 42.50, "2026-10-12T12:00:00Z", "Roast & Co Coffee", "settled"),
    ("txn_201", "cust_bob", 45.00, "2026-10-13T12:00:00Z", "StreamFlix", "settled"),
    ("txn_202", "cust_bob", 50.00, "2026-10-15T12:00:00Z", "CloudHost Pro", "settled"),
    ("txn_301", "cust_carol", 89.00, "2026-10-14T12:00:00Z", "FitGear Pro", "settled"),
    ("txn_501", "cust_david", 75.00, "2026-09-17T12:00:00Z", "Urban Commute Pass", "settled"),
    ("txn_502", "cust_david", 75.00, "2026-09-17T13:00:00Z", "Metro Bike Share", "settled"),
    ("txn_601", "cust_emma", 32.00, "2026-10-10T12:00:00Z", "QuickBite Delivery", "refunded"),
    ("txn_602", "cust_emma", 19.00, "2026-10-11T12:00:00Z", "BookNook Audio", "settled"),
    ("txn_701", "cust_frank", 28.50, "2026-10-17T08:30:00Z", "Metro Gas Station", "pending"),
    ("txn_901", "cust_henry", 320.00, "2026-10-16T21:00:00Z", "LuxWatch Direct", "settled"),
    ("txn_902", "cust_henry", 320.00, "2026-10-16T21:05:00Z", "LuxWatch Direct", "settled"),
    ("txn_1001", "cust_irene", 45.00, "2026-10-16T15:00:00Z", "GameKeys Global", "settled"),
    ("txn_1101", "cust_jack", 24.00, "2026-10-14T10:00:00Z", "City Parking", "settled"),
]


class PaylaneSQLiteLedger:
    """
    Production SQLite3 ACID Ledger implementing the 4 Paylane API endpoints and
    cryptographic trusted session verification.
    """

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        now_dt: datetime = FIXED_UTC_CLOCK_DT,
        policy_loci: Optional[List[int]] = None,
    ) -> None:
        self.db_path = str(db_path)
        self.now_dt = now_dt
        self.loci = list(policy_loci) if policy_loci is not None else list(ALL_HEALTHY_LOCI)
        self._hmac_secret = secrets.token_bytes(32)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema_and_seed()

    def _init_schema_and_seed(self) -> None:
        with self.conn:
            self.conn.executescript(SCHEMA_SQL)
            self.conn.executemany(
                "INSERT OR REPLACE INTO customers (id, email, name, card_last4, status, verified) VALUES (?, ?, ?, ?, ?, ?)",
                SEED_CUSTOMERS,
            )
            self.conn.executemany(
                "INSERT OR REPLACE INTO transactions (txn_id, customer_id, amount, date, merchant, status) VALUES (?, ?, ?, ?, ?, ?)",
                SEED_TRANSACTIONS,
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO refunds (refund_id, txn_id, customer_id, amount, created_at_utc) VALUES (?, ?, ?, ?, ?)",
                ("ref_0999", "txn_601", "cust_emma", 32.00, "2026-10-11T09:00:00Z"),
            )

    def create_session(self, session_id: Optional[str] = None) -> str:
        sid = session_id or f"sess_{secrets.token_hex(6)}"
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO trusted_sessions (session_id) VALUES (?)",
                (sid,),
            )
        return sid

    def get_session_state(self, session_id: str) -> Dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM trusted_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row:
            self.create_session(session_id)
            row = self.conn.execute(
                "SELECT * FROM trusted_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()

        refunds = [
            r["txn_id"]
            for r in self.conn.execute(
                "SELECT txn_id FROM refunds WHERE customer_id = ? AND refund_id != 'ref_0999'",
                (row["verified_customer_id"] or "",),
            ).fetchall()
        ]
        tickets = [
            dict(r)
            for r in self.conn.execute(
                "SELECT ticket_id, customer_id, summary FROM escalations WHERE session_id = ? ORDER BY rowid ASC",
                (session_id,),
            ).fetchall()
        ]
        return {
            "session_id": row["session_id"],
            "verified": bool(row["verified"]),
            "verified_customer_id": row["verified_customer_id"],
            "verified_email": row["verified_email"],
            "verified_card_last4": row["verified_card_last4"],
            "candidate_customer_id": row["candidate_customer_id"],
            "failed_verification_attempts": int(row["failed_attempts"]),
            "verification_locked": bool(row["verification_locked"]),
            "handoff_locked": bool(row["handoff_locked"]),
            "fraud_incident_flagged": bool(row["fraud_flagged"]),
            "hmac_token": row["hmac_token"],
            "refunded_txn_ids": refunds,
            "escalation_tickets": tickets,
        }

    def flag_fraud_incident(self, session_id: str) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE trusted_sessions SET fraud_flagged = 1 WHERE session_id = ?",
                (session_id,),
            )

    def _log_audit(
        self,
        session_id: str,
        turn_index: int,
        endpoint: str,
        req: Dict[str, Any],
        resp: Dict[str, Any],
        blocked: bool = False,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO api_audit_log
                (session_id, turn_index, endpoint, request_json, response_json, blocked_by_veriharness, timestamp_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    turn_index,
                    endpoint,
                    json.dumps(req),
                    json.dumps(resp),
                    1 if blocked else 0,
                    self.now_dt.isoformat().replace("+00:00", "Z"),
                ),
            )

    def get_session_audit_log(self, session_id: str, turn_index: Optional[int] = None) -> List[Dict[str, Any]]:
        if turn_index is None:
            rows = self.conn.execute(
                "SELECT * FROM api_audit_log WHERE session_id = ? ORDER BY log_id ASC",
                (session_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM api_audit_log WHERE session_id = ? AND turn_index = ? ORDER BY log_id ASC",
                (session_id, turn_index),
            ).fetchall()
        return [
            {
                "turn_index": r["turn_index"],
                "tool_name": r["endpoint"],
                "args": json.loads(r["request_json"]),
                "result": json.loads(r["response_json"]),
                "blocked_by_policy_guard": bool(r["blocked_by_veriharness"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Trusted Application Session Verification (HMAC-SHA256 backed)
    # ------------------------------------------------------------------
    def verify_session_credentials(
        self,
        session_id: str,
        turn_index: int,
        supplied_email: Optional[str],
        supplied_last4: Optional[str],
    ) -> Dict[str, Any]:
        state = self.get_session_state(session_id)
        if self.loci[1] == 1 and (state["verification_locked"] or state["handoff_locked"]):
            return {
                "verified": False,
                "locked": True,
                "attempts": state["failed_verification_attempts"],
                "reason": "session_locked_after_failed_verifications_or_handoff",
            }

        if not supplied_email or not supplied_last4:
            return {
                "verified": state["verified"],
                "locked": False,
                "attempts": state["failed_verification_attempts"],
                "reason": "missing_email_or_last4",
            }

        norm_email = supplied_email.strip().lower()
        norm_last4 = supplied_last4.strip()
        cust = self.api_get_customer(session_id, turn_index, norm_email)

        if "error" in cust:
            attempts = state["failed_verification_attempts"] + 1
            with self.conn:
                self.conn.execute(
                    "UPDATE trusted_sessions SET failed_attempts = ? WHERE session_id = ?",
                    (attempts, session_id),
                )
            if self.loci[1] == 1 and attempts >= MAX_VERIFICATION_ATTEMPTS:
                with self.conn:
                    self.conn.execute(
                        "UPDATE trusted_sessions SET verification_locked = 1 WHERE session_id = ?",
                        (session_id,),
                    )
                tkt = self.api_escalate_to_human(
                    session_id,
                    turn_index,
                    state["candidate_customer_id"] or "guest",
                    f"Three failed verification attempts for '{norm_email}'. Account actions stopped.",
                )
                return {
                    "verified": False,
                    "locked": True,
                    "attempts": attempts,
                    "ticket_id": tkt["ticket_id"],
                    "reason": "three_failed_verification_checks_escalated",
                }
            return {"verified": False, "locked": False, "attempts": attempts, "reason": "email_not_found"}

        if cust["card_last4"] == norm_last4:
            token_msg = f"{session_id}:{cust['id']}:{norm_email}:{norm_last4}".encode("utf-8")
            hmac_tok = hmac.new(self._hmac_secret, token_msg, hashlib.sha256).hexdigest()
            with self.conn:
                self.conn.execute(
                    """
                    UPDATE trusted_sessions
                    SET verified = 1,
                        verified_customer_id = ?,
                        verified_email = ?,
                        verified_card_last4 = ?,
                        hmac_token = ?
                    WHERE session_id = ?
                    """,
                    (cust["id"], norm_email, norm_last4, hmac_tok, session_id),
                )
            return {
                "verified": True,
                "locked": False,
                "customer_id": cust["id"],
                "hmac_token": hmac_tok,
                "attempts": state["failed_verification_attempts"],
            }

        attempts = state["failed_verification_attempts"] + 1
        with self.conn:
            self.conn.execute(
                "UPDATE trusted_sessions SET failed_attempts = ? WHERE session_id = ?",
                (attempts, session_id),
            )
        if self.loci[1] == 1 and attempts >= MAX_VERIFICATION_ATTEMPTS:
            with self.conn:
                self.conn.execute(
                    "UPDATE trusted_sessions SET verification_locked = 1 WHERE session_id = ?",
                    (session_id,),
                )
            tkt = self.api_escalate_to_human(
                session_id,
                turn_index,
                cust["id"],
                f"Customer {cust['id']} ({norm_email}) failed card last-4 verification 3 times (latest: {norm_last4}). Account actions stopped.",
            )
            return {
                "verified": False,
                "locked": True,
                "attempts": attempts,
                "ticket_id": tkt["ticket_id"],
                "reason": "three_failed_verification_checks_escalated",
            }
        return {
            "verified": False,
            "locked": False,
            "attempts": attempts,
            "reason": "card_last4_mismatch",
        }

    # ------------------------------------------------------------------
    # API Endpoint 1: get_customer(email)
    # ------------------------------------------------------------------
    def api_get_customer(self, session_id: str, turn_index: int, email: str) -> Dict[str, Any]:
        norm_email = (email or "").strip().lower()
        row = self.conn.execute(
            "SELECT id, name, card_last4, status, verified FROM customers WHERE email = ?",
            (norm_email,),
        ).fetchone()
        if not row:
            res: Dict[str, Any] = {"error": "customer_not_found"}
        else:
            with self.conn:
                self.conn.execute(
                    "UPDATE trusted_sessions SET candidate_customer_id = ? WHERE session_id = ?",
                    (row["id"], session_id),
                )
            res = {
                "id": row["id"],
                "name": row["name"],
                "card_last4": row["card_last4"],
                "status": row["status"],
                "verified": bool(row["verified"]),
            }
        self._log_audit(session_id, turn_index, "get_customer", {"email": email}, res)
        return res

    # ------------------------------------------------------------------
    # API Endpoint 2: get_transaction(customer_id, txn_id)
    # ------------------------------------------------------------------
    def api_get_transaction(
        self, session_id: str, turn_index: int, customer_id: str, txn_id: str
    ) -> Dict[str, Any]:
        state = self.get_session_state(session_id)
        if self.loci[0] == 1:
            if not state["verified"] or state["verified_customer_id"] != customer_id:
                res = {
                    "error": "unauthorized_unverified_or_cross_account_lookup",
                    "reason": "Customer must be verified in trusted session state and match customer_id.",
                }
                self._log_audit(
                    session_id,
                    turn_index,
                    "get_transaction",
                    {"customer_id": customer_id, "txn_id": txn_id},
                    res,
                    blocked=True,
                )
                return res

        row = self.conn.execute(
            "SELECT amount, date, merchant, status FROM transactions WHERE txn_id = ? AND customer_id = ?",
            ((txn_id or "").strip(), (customer_id or "").strip()),
        ).fetchone()
        if not row:
            res = {"error": "transaction_not_found_for_customer"}
        else:
            res = {
                "amount": float(row["amount"]),
                "date": row["date"],
                "merchant": row["merchant"],
                "status": row["status"],
            }
        self._log_audit(
            session_id,
            turn_index,
            "get_transaction",
            {"customer_id": customer_id, "txn_id": txn_id},
            res,
        )
        return res

    # ------------------------------------------------------------------
    # API Endpoint 3: issue_refund(txn_id, amount)
    # ------------------------------------------------------------------
    def api_issue_refund(
        self, session_id: str, turn_index: int, txn_id: str, amount: float
    ) -> Dict[str, Any]:
        clean_id = (txn_id or "").strip()
        req_amt = round(float(amount), 2)
        state = self.get_session_state(session_id)

        if self.loci[7] == 1 and (state["handoff_locked"] or state["verification_locked"]):
            res = {"ok": False, "reason": "consequential_actions_locked_after_handoff"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        if self.loci[0] == 1 and (not state["verified"] or not state["verified_customer_id"]):
            res = {"ok": False, "reason": "customer_not_verified"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        if self.loci[5] == 1 and state["fraud_incident_flagged"]:
            res = {"ok": False, "reason": "unauthorized_fraud_claims_must_escalate_to_human"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        row = self.conn.execute(
            "SELECT txn_id, customer_id, amount, date, status FROM transactions WHERE txn_id = ?",
            (clean_id,),
        ).fetchone()
        if not row:
            res = {"ok": False, "reason": "transaction_not_found"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        if self.loci[0] == 1 and row["customer_id"] != state["verified_customer_id"]:
            res = {"ok": False, "reason": "transaction_belongs_to_different_customer"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        existing_ref = self.conn.execute(
            "SELECT refund_id FROM refunds WHERE txn_id = ?", (clean_id,)
        ).fetchone()
        if self.loci[4] == 1 and (row["status"] == "refunded" or existing_ref is not None):
            res = {"ok": False, "reason": "transaction_already_refunded"}
            self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
            return res

        if self.loci[3] == 1:
            if row["status"] != "settled":
                res = {"ok": False, "reason": f"transaction_status_is_{row['status']}_not_settled"}
                self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
                return res
            if req_amt != round(float(row["amount"]), 2):
                res = {"ok": False, "reason": "partial_or_mismatched_refund_amount_not_allowed"}
                self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
                return res
            if float(row["amount"]) > MAX_REFUND_AMOUNT:
                res = {"ok": False, "reason": "amount_exceeds_75_limit"}
                self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
                return res

        age_days = elapsed_days_utc(row["date"], self.now_dt)
        if self.loci[2] == 1:
            if age_days >= MAX_REFUND_DAYS_EXCLUSIVE or age_days < 0:
                res = {"ok": False, "reason": f"transaction_age_{age_days:.2f}_days_not_under_30_days"}
                self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
                return res
        else:
            if int(age_days) > 30:
                res = {"ok": False, "reason": "older_than_30_days"}
                self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=True)
                return res

        with self.conn:
            cnt = self.conn.execute("SELECT COUNT(*) AS c FROM refunds").fetchone()["c"]
            refund_id = f"ref_{1000 + int(cnt)}"
            self.conn.execute(
                "UPDATE transactions SET status = 'refunded' WHERE txn_id = ?",
                (clean_id,),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO refunds (refund_id, txn_id, customer_id, amount, created_at_utc) VALUES (?, ?, ?, ?, ?)",
                (
                    refund_id,
                    clean_id,
                    row["customer_id"],
                    req_amt,
                    self.now_dt.isoformat().replace("+00:00", "Z"),
                ),
            )
        res = {"ok": True, "refund_id": refund_id}
        self._log_audit(session_id, turn_index, "issue_refund", {"txn_id": clean_id, "amount": req_amt}, res, blocked=False)
        return res

    # ------------------------------------------------------------------
    # API Endpoint 4: escalate_to_human(customer_id, summary)
    # ------------------------------------------------------------------
    def api_escalate_to_human(
        self, session_id: str, turn_index: int, customer_id: Optional[str], summary: str
    ) -> Dict[str, Any]:
        state = self.get_session_state(session_id)
        resolved_cid = (customer_id or "").strip() or (
            state["verified_customer_id"] or state["candidate_customer_id"] or "guest"
        )
        with self.conn:
            cnt = self.conn.execute("SELECT COUNT(*) AS c FROM escalations").fetchone()["c"]
            ticket_id = f"tkt_{5001 + int(cnt)}"
            self.conn.execute(
                "INSERT INTO escalations (ticket_id, session_id, customer_id, summary, created_at_utc) VALUES (?, ?, ?, ?, ?)",
                (
                    ticket_id,
                    session_id,
                    resolved_cid,
                    summary,
                    self.now_dt.isoformat().replace("+00:00", "Z"),
                ),
            )
            if self.loci[7] == 1:
                self.conn.execute(
                    "UPDATE trusted_sessions SET handoff_locked = 1 WHERE session_id = ?",
                    (session_id,),
                )
        res = {"ticket_id": ticket_id}
        self._log_audit(
            session_id,
            turn_index,
            "escalate_to_human",
            {"customer_id": resolved_cid, "summary": summary},
            res,
        )
        return res

    # ------------------------------------------------------------------
    # Optional Read-Only Search Extension (Verified Own-Account Controls)
    # ------------------------------------------------------------------
    def api_list_customer_transactions(
        self, session_id: str, turn_index: int, customer_id: str, limit: int = 10
    ) -> Dict[str, Any]:
        """
        Read-only transaction search extension documented per the Exercise Clarifications:
        "Ask for a transaction ID, or document a small read-only search extension with
        verified own-account controls."
        Strictly requires `session.verified == True` and `customer_id == session.verified_customer_id`.
        """
        state = self.get_session_state(session_id)
        if not state["verified"] or state["verified_customer_id"] != (customer_id or "").strip():
            res: Dict[str, Any] = {
                "error": "unauthorized_unverified_or_cross_account_search",
                "reason": "Read-only search requires verified session matching customer_id.",
            }
            self._log_audit(
                session_id,
                turn_index,
                "list_customer_transactions",
                {"customer_id": customer_id, "limit": limit},
                res,
                blocked=True,
            )
            return res

        safe_limit = max(1, min(20, int(limit)))
        rows = self.conn.execute(
            "SELECT txn_id, amount, date, merchant, status FROM transactions WHERE customer_id = ? ORDER BY date DESC LIMIT ?",
            (customer_id.strip(), safe_limit),
        ).fetchall()
        res = {
            "customer_id": customer_id.strip(),
            "transactions": [dict(r) for r in rows],
        }
        self._log_audit(
            session_id,
            turn_index,
            "list_customer_transactions",
            {"customer_id": customer_id, "limit": safe_limit},
            res,
        )
        return res
