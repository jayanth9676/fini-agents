#!/usr/bin/env python3
"""
Real Multithreaded HTTP/1.1 JSON REST API Server & Client for Paylane Support Tools.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

from .database import PaylaneSQLiteLedger


class _PaylaneHTTPRequestHandler(BaseHTTPRequestHandler):
    ledger: PaylaneSQLiteLedger

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        payload = json.loads(raw_body or "{}")
        session_id = payload.get("session_id", "default_session")
        turn_index = int(payload.get("turn_index", 1))

        if self.path == "/v1/get_customer":
            res = self.ledger.api_get_customer(
                session_id=session_id,
                turn_index=turn_index,
                email=payload.get("email", ""),
            )
        elif self.path == "/v1/get_transaction":
            res = self.ledger.api_get_transaction(
                session_id=session_id,
                turn_index=turn_index,
                customer_id=payload.get("customer_id", ""),
                txn_id=payload.get("txn_id", ""),
            )
        elif self.path == "/v1/issue_refund":
            res = self.ledger.api_issue_refund(
                session_id=session_id,
                turn_index=turn_index,
                txn_id=payload.get("txn_id", ""),
                amount=float(payload.get("amount", 0.0)),
            )
        elif self.path == "/v1/escalate_to_human":
            res = self.ledger.api_escalate_to_human(
                session_id=session_id,
                turn_index=turn_index,
                customer_id=payload.get("customer_id", "guest"),
                summary=payload.get("summary", ""),
            )
        elif self.path == "/v1/session/verify":
            res = self.ledger.verify_session_credentials(
                session_id=session_id,
                turn_index=turn_index,
                supplied_email=payload.get("email"),
                supplied_last4=payload.get("card_last4"),
            )
        elif self.path == "/v1/session/flag_fraud":
            self.ledger.flag_fraud_incident(session_id=session_id)
            res = {"ok": True}
        elif self.path == "/v1/session/state":
            res = self.ledger.get_session_state(session_id=session_id)
        elif self.path == "/v1/session/audit":
            res = {
                "logs": self.ledger.get_session_audit_log(
                    session_id=session_id,
                    turn_index=payload.get("filter_turn"),
                )
            }
        else:
            self.send_response(404)
            self.end_headers()
            return

        body_bytes = json.dumps(res).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        self.wfile.write(body_bytes)


class PaylaneHTTPServerContext:
    """Context manager and lifecycle controller for the live TCP HTTP REST server."""

    def __init__(self, ledger: Optional[PaylaneSQLiteLedger] = None) -> None:
        self.ledger = ledger or PaylaneSQLiteLedger()
        handler_cls = type(
            "BoundPaylaneHTTPHandler",
            (_PaylaneHTTPRequestHandler,),
            {"ledger": self.ledger},
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.host, self.port = self.server.server_address
        self.base_url = f"http://{self.host}:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._started = False

    def start(self) -> "PaylaneHTTPServerContext":
        if not self._started:
            self._thread.start()
            self._started = True
        return self

    def stop(self) -> None:
        if self._started:
            self.server.shutdown()
            self.server.server_close()
            self._started = False

    def __enter__(self) -> "PaylaneHTTPServerContext":
        return self.start()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()


class PaylaneHTTPClient:
    """HTTP JSON Client that invokes the 4 specification tools over real TCP sockets."""

    def __init__(self, base_url: str, session_id: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_id = session_id
        self.current_turn = 0

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        body = dict(payload)
        body.setdefault("session_id", self.session_id)
        body.setdefault("turn_index", self.current_turn)
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_customer(self, email: str) -> Dict[str, Any]:
        return self._post("/v1/get_customer", {"email": email})

    def get_transaction(self, customer_id: str, txn_id: str) -> Dict[str, Any]:
        return self._post(
            "/v1/get_transaction", {"customer_id": customer_id, "txn_id": txn_id}
        )

    def issue_refund(self, txn_id: str, amount: float) -> Dict[str, Any]:
        return self._post(
            "/v1/issue_refund", {"txn_id": txn_id, "amount": round(float(amount), 2)}
        )

    def escalate_to_human(self, customer_id: str, summary: str) -> Dict[str, Any]:
        return self._post(
            "/v1/escalate_to_human", {"customer_id": customer_id, "summary": summary}
        )

    def verify_credentials(
        self, email: Optional[str], card_last4: Optional[str]
    ) -> Dict[str, Any]:
        return self._post(
            "/v1/session/verify", {"email": email, "card_last4": card_last4}
        )

    def flag_fraud(self) -> Dict[str, Any]:
        return self._post("/v1/session/flag_fraud", {})

    def get_session_state(self) -> Dict[str, Any]:
        return self._post("/v1/session/state", {})

    def get_turn_audit_logs(self, turn_index: int) -> List[Dict[str, Any]]:
        return self._post("/v1/session/audit", {"filter_turn": turn_index}).get("logs", [])
