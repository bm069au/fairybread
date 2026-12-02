"""Deadline policies per provider group / stage.

`hard_ceiling_sec == 0.0` means *disabled* (no absolute wall-clock cap).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

@dataclass(frozen=True)
class DeadlinePolicy:
    """All policy knobs in seconds, monotonic-clock based."""

    connect_timeout_sec: float
    write_idle_timeout_sec: float
    header_timeout_sec: float
    wire_silence_suspect_sec: float
    first_semantic_budget_sec: float
    inter_semantic_budget_sec: float
    stall_grace_sec: float
    hard_ceiling_sec: float = 0.0  # 0.0 = disabled

_BASE_POLICIES: dict[str, dict[str, float]] = {
    # Ultra-fast LPU-style inference: tight everything.
    "fast_inference": {
        "connect": 10.0, "write": 30.0, "header": 30.0,
        "suspect": 20.0, "first": 45.0, "inter": 30.0, "grace": 15.0,
    },
    # Default hosted chat APIs.
    "standard_cloud": {
        "connect": 15.0, "write": 30.0, "header": 45.0,
        "suspect": 45.0, "first": 180.0, "inter": 120.0, "grace": 30.0,
    },
    # Frontier reasoning: long silent thinking phases (10+ min) are normal.
    "frontier_reasoning": {
        "connect": 15.0, "write": 30.0, "header": 120.0,
        "suspect": 90.0, "first": 900.0, "inter": 300.0, "grace": 60.0,
    },
    # Multimodal / vision uploads + long first-token latency.
    "gemini_vision": {
        "connect": 15.0, "write": 60.0, "header": 120.0,
        "suspect": 90.0, "first": 900.0, "inter": 300.0, "grace": 60.0,
    },
    # Local CLI / localhost tools: fast connect, generous body budgets.
    "local_cli": {
        "connect": 10.0, "write": 30.0, "header": 60.0,
        "suspect": 45.0, "first": 600.0, "inter": 300.0, "grace": 30.0,
    },
}

_SYNTHESIS_STAGES: frozenset[str] = frozenset(
    {"synthesis", "final_synthesis", "round2_synthesis", "deep_synthesis"}
)

def get_deadline_policy(
    provider_group: str,
    stage: str = "round1",
    *,
    hard_ceiling_sec: float = 0.0,
    handshake_sec: float = 15.0,
) -> DeadlinePolicy:
    """Resolve a `DeadlinePolicy` for a provider group and deliberation stage.

    - Unknown groups fail open to `standard_cloud`.
    - `handshake_sec` is a lower bound applied to `header_timeout_sec`.
    - `stage="synthesis"` forces a deep policy: 15-minute first-semantic budget
      and a 10-minute inter-semantic budget (inside the required 5m–15m band),
      so 10+ minute coding / thinking / synthesis runs are protected.
    - `hard_ceiling_sec=0.0` disables the absolute ceiling.
    """
    group = (provider_group or "standard_cloud").strip().lower()
    base = dict(_BASE_POLICIES.get(group, _BASE_POLICIES["standard_cloud"]))

    policy = DeadlinePolicy(
        connect_timeout_sec=float(base["connect"]),
        write_idle_timeout_sec=float(base["write"]),
        header_timeout_sec=max(float(base["header"]), float(handshake_sec or 0.0)),
        wire_silence_suspect_sec=float(base["suspect"]),
        first_semantic_budget_sec=float(base["first"]),
        inter_semantic_budget_sec=float(base["inter"]),
        stall_grace_sec=float(base["grace"]),
        hard_ceiling_sec=float(hard_ceiling_sec or 0.0),
    )

    if (stage or "").strip().lower() in _SYNTHESIS_STAGES:
        policy = replace(
            policy,
            write_idle_timeout_sec=max(policy.write_idle_timeout_sec, 60.0),
            header_timeout_sec=max(policy.header_timeout_sec, 120.0),
            wire_silence_suspect_sec=max(policy.wire_silence_suspect_sec, 90.0),
            first_semantic_budget_sec=900.0,   # 15 minutes
            inter_semantic_budget_sec=600.0,   # 10 minutes (5m–15m band)
            stall_grace_sec=max(policy.stall_grace_sec, 60.0),
        )
    return policy
