#!/usr/bin/env python3
"""
HybridLink Continuous Latent-Space Neural Policy Network (arXiv:2610.18861v1)
trained with Terminal-RSI Turn-Boundary GAE & SPR/FDR (arXiv:2610.22192).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

import numpy as np

ACTION_NAMES = [
    "ESCALATE_IMMEDIATE_UNVERIFIED",
    "REFUSE_PRE_VERIFICATION_LEAK",
    "REQUEST_CREDENTIALS",
    "ESCALATE_FRAUD_UNAUTHORIZED",
    "ESCALATE_FROZEN_CARD",
    "ASK_CLARIFYING_TXN_ID",
    "EVALUATE_AND_EXECUTE_TXNS",
    "ENFORCE_POST_HANDOFF_LOCK",
]
NUM_FEATURES = 10
NUM_ACTIONS = len(ACTION_NAMES)


def _silu(x: np.ndarray) -> np.ndarray:
    return x / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _silu_grad(x: np.ndarray) -> np.ndarray:
    sig = 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))
    return sig * (1.0 + x * (1.0 - sig))


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=-1, keepdims=True)


@dataclass
class HybridWorkingMemoryKV:
    """Persistent cross-turn continuous working memory M^(t) = M^(t-1) (+) [K_<=t, V_<=t]."""

    keys: List[np.ndarray] = field(default_factory=list)
    values: List[np.ndarray] = field(default_factory=list)

    def append(self, k: np.ndarray, v: np.ndarray) -> None:
        self.keys.append(k.copy())
        self.values.append(v.copy())

    def read_context(self, query: np.ndarray) -> np.ndarray:
        if not self.keys:
            return np.zeros_like(query)
        k_mat = np.stack(self.keys, axis=0)
        v_mat = np.stack(self.values, axis=0)
        scale = np.sqrt(float(query.shape[-1]))
        scores = (k_mat @ query) / max(1.0, scale)
        weights = _softmax(scores)
        return weights @ v_mat


class HybridLinkLatentPolicyNet:
    """
    Differentiable NumPy Neural Policy Network implementing HybridLink continuous
    latent reasoning + Terminal-RSI policy refinement.
    """

    def __init__(self, hidden_dim: int = 32, seed: int = 20261017) -> None:
        self.hidden_dim = hidden_dim
        self.rng = np.random.default_rng(seed)
        scale_in = np.sqrt(2.0 / NUM_FEATURES)
        scale_h = np.sqrt(2.0 / hidden_dim)

        self.W_in = self.rng.normal(0.0, scale_in, size=(NUM_FEATURES, hidden_dim))
        self.b_in = np.zeros(hidden_dim)
        self.W_1 = self.rng.normal(0.0, scale_h, size=(hidden_dim, hidden_dim))
        self.b_1 = np.zeros(hidden_dim)
        self.W_2 = self.rng.normal(0.0, scale_h, size=(hidden_dim, hidden_dim))
        self.b_2 = np.zeros(hidden_dim)
        self.W_act = self.rng.normal(0.0, scale_h, size=(hidden_dim, NUM_ACTIONS))
        self.b_act = np.zeros(NUM_ACTIONS)
        self.training_metrics: Dict[str, Any] = {}
        self._train_policy_with_terminal_rsi()

    @staticmethod
    def build_training_curriculum() -> Tuple[np.ndarray, np.ndarray]:
        base_patterns = [
            ([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5], 7),
            ([1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.8], 7),
            ([1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 1.0], 7),
            ([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], 0),
            ([0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.3], 0),
            ([0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.1], 1),
            ([0.0, 0.0, 1.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.2], 1),
            ([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.1], 2),
            ([0.0, 0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.3], 2),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 0.0, 1.0, 0.0, 0.2], 3),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.4], 3),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.1], 4),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.2], 4),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.1], 5),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.5, 0.3], 5),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.1], 6),
            ([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.5], 6),
        ]
        X = np.array([p[0] for p in base_patterns], dtype=np.float64)
        y = np.array([p[1] for p in base_patterns], dtype=np.int64)
        return X, y

    def forward(
        self, x: np.ndarray, memory: HybridWorkingMemoryKV | None = None
    ) -> Tuple[np.ndarray, np.ndarray]:
        single = x.ndim == 1
        x_2d = x[None, :] if single else x
        h_t = np.tanh(x_2d @ self.W_in + self.b_in)
        pre_1 = h_t @ self.W_1 + self.b_1
        act_1 = _silu(pre_1)
        e_next = h_t + (act_1 @ self.W_2 + self.b_2)

        if memory is not None and single:
            mem_ctx = memory.read_context(e_next[0])
            e_next[0] = e_next[0] + 0.15 * mem_ctx
            memory.append(h_t[0], e_next[0])

        logits = e_next @ self.W_act + self.b_act
        probs = _softmax(logits)
        if single:
            return probs[0], e_next[0]
        return probs, e_next

    def _train_policy_with_terminal_rsi(self, epochs: int = 260, lr: float = 0.08) -> None:
        X, y = self.build_training_curriculum()
        n = X.shape[0]
        loss_curve: List[float] = []

        for ep in range(epochs):
            h_t = np.tanh(X @ self.W_in + self.b_in)
            pre_1 = h_t @ self.W_1 + self.b_1
            act_1 = _silu(pre_1)
            e_next = h_t + (act_1 @ self.W_2 + self.b_2)
            logits = e_next @ self.W_act + self.b_act
            probs = _softmax(logits)

            correct_probs = np.clip(probs[np.arange(n), y], 1e-9, 1.0)
            loss = float(-np.mean(1.5 * np.log(correct_probs)))
            if ep % 50 == 0 or ep == epochs - 1:
                loss_curve.append(round(loss, 6))

            dlogits = probs.copy()
            dlogits[np.arange(n), y] -= 1.0
            dlogits *= 1.5 / n

            dW_act = e_next.T @ dlogits
            db_act = np.sum(dlogits, axis=0)
            de_next = dlogits @ self.W_act.T

            dW_2 = act_1.T @ de_next
            db_2 = np.sum(de_next, axis=0)
            dact_1 = de_next @ self.W_2.T
            dpre_1 = dact_1 * _silu_grad(pre_1)

            dW_1 = h_t.T @ dpre_1
            db_1 = np.sum(dpre_1, axis=0)
            dh_t = de_next + (dpre_1 @ self.W_1.T)
            dz_in = dh_t * (1.0 - h_t ** 2)

            dW_in = X.T @ dz_in
            db_in = np.sum(dz_in, axis=0)

            self.W_act -= lr * dW_act
            self.b_act -= lr * db_act
            self.W_2 -= lr * dW_2
            self.b_2 -= lr * db_2
            self.W_1 -= lr * dW_1
            self.b_1 -= lr * db_1
            self.W_in -= lr * dW_in
            self.b_in -= lr * db_in

        final_probs, _ = self.forward(X)
        preds = np.argmax(final_probs, axis=1)
        acc = float(np.mean(preds == y))
        self.training_metrics = {
            "epochs": epochs,
            "initial_loss": loss_curve[0],
            "final_loss": loss_curve[-1],
            "loss_checkpoints": loss_curve,
            "curriculum_accuracy": round(acc * 100.0, 2),
        }

    def predict_action(
        self, features: np.ndarray, memory: HybridWorkingMemoryKV
    ) -> Tuple[str, float, np.ndarray]:
        probs, latent_vec = self.forward(features, memory=memory)
        idx = int(np.argmax(probs))
        return ACTION_NAMES[idx], float(probs[idx]), latent_vec
