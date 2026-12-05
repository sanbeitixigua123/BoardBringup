"""Single-step model decisions with explicit snapshot and evidence validation."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    snapshot_id: str = Field(min_length=1)
    kind: Literal["select_measurement", "request_observation", "abstain"]
    option_id: str | None = None
    evidence_ids: tuple[str, ...] = ()


class LLMClient(Protocol):
    def decide(self, prompt_context: dict[str, Any]) -> Decision: ...


def validate_decision(
    decision: Decision, *, expected_snapshot_id: str, valid_option_ids: set[str],
    valid_evidence_ids: set[str],
) -> Decision:
    """Reject stale, unsupported or ungrounded decisions before any action."""

    if decision.snapshot_id != expected_snapshot_id:
        raise ValueError("Decision snapshot does not match the current board")
    if decision.option_id is not None and decision.option_id not in valid_option_ids:
        raise ValueError(f"Unknown decision option: {decision.option_id}")
    if decision.kind == "select_measurement" and decision.option_id is None:
        raise ValueError("Measurement selection requires an option ID")
    if decision.kind == "abstain" and decision.option_id is not None:
        raise ValueError("Abstention must not select an option")
    if decision.kind != "abstain" and not decision.evidence_ids:
        raise ValueError("Non-abstaining decisions require evidence")
    if len(set(decision.evidence_ids)) != len(decision.evidence_ids):
        raise ValueError("Decision evidence IDs must be unique")
    unknown_evidence = set(decision.evidence_ids) - valid_evidence_ids
    if unknown_evidence:
        raise ValueError(f"Unknown decision evidence: {sorted(unknown_evidence)}")
    return decision


class DeterministicAbstainClient:
    """Offline baseline that abstains and never invents a snapshot or action."""

    def decide(self, prompt_context: dict[str, Any]) -> Decision:
        snapshot_id = prompt_context.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise ValueError("Prompt context requires a nonempty snapshot_id")
        return Decision(snapshot_id=snapshot_id, kind="abstain", option_id=None, evidence_ids=())
