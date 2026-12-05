"""
Task 6.7 -- Escalation aggregator.

should_escalate(rule_results) -> EscalationResult

Aggregates all rule results; if any has outcome == "PENDING_APPROVAL",
the order must go to owner approval.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EscalationResult:
    escalate: bool
    reasons: list[str] = field(default_factory=list)
    explanation: str = ""


def should_escalate(rule_results: list[Any]) -> EscalationResult:
    """
    Aggregate rule results.

    Parameters
    ----------
    rule_results : list of rule result objects (each has .outcome and optionally .reason)
    """
    pending_reasons: list[str] = []

    for result in rule_results:
        outcome = getattr(result, "outcome", "OK")
        if outcome == "PENDING_APPROVAL":
            reason = getattr(result, "reason", None) or outcome
            pending_reasons.append(reason)

    if pending_reasons:
        return EscalationResult(
            escalate=True,
            reasons=pending_reasons,
            explanation=f"Order requires approval: {', '.join(pending_reasons)}.",
        )

    return EscalationResult(
        escalate=False,
        reasons=[],
        explanation="No escalation triggers. Order can proceed.",
    )
