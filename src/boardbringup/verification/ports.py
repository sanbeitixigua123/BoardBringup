"""Composable verification that fails closed on missing or incomplete evidence."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import ConfigDict, Field, computed_field, model_validator

from boardbringup.eda.ports import DrcProfile, EDABackend, EditorSession, StagedProject, WriteReceipt
from boardbringup.ir.models import CircuitIR, FrozenModel

GateStatus = Literal["pass", "fail", "error"]


class GateContext(FrozenModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, arbitrary_types_allowed=True,
    )

    ir: CircuitIR
    backend: EDABackend | None = None
    project: StagedProject | None = None
    session: EditorSession | None = None
    receipt: WriteReceipt | None = None
    baseline_drc_ids: tuple[str, ...] = ()
    saved: bool = False
    reopened_from_disk: bool = False
    reopened_ir: CircuitIR | None = None
    drc_profile: DrcProfile = Field(default_factory=DrcProfile)

    @model_validator(mode="after")
    def require_bound_receipt(self) -> GateContext:
        if self.receipt is not None and self.receipt.snapshot_id != self.ir.snapshot_id:
            raise ValueError("Write receipt belongs to another snapshot")
        if self.session is not None and self.project is not None:
            if self.session.project != self.project:
                raise ValueError("Session belongs to another staged project")
        return self


class GateResult(FrozenModel):
    gate_id: str = Field(min_length=1)
    status: GateStatus
    message: str = ""
    complete: bool = True
    evidence_ids: tuple[str, ...] = ()


class VerificationReport(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    results: tuple[GateResult, ...] = ()

    @computed_field
    @property
    def status(self) -> GateStatus:
        if not self.results or any(
            result.status == "error" or not result.complete for result in self.results
        ):
            return "error"
        return "fail" if any(result.status == "fail" for result in self.results) else "pass"

    @computed_field
    @property
    def passed(self) -> bool:
        return self.status == "pass"


class VerificationGate(Protocol):
    @property
    def gate_id(self) -> str: ...
    def run(self, context: GateContext) -> GateResult: ...


class GatePipeline:
    """Run every registered gate and retain explicit errors for review."""

    def __init__(self) -> None:
        self._gates: dict[str, VerificationGate] = {}

    @property
    def gates(self) -> tuple[VerificationGate, ...]:
        return tuple(self._gates.values())

    def register(self, gate: VerificationGate) -> None:
        gate_id = gate.gate_id
        if not gate_id:
            raise ValueError("Gate ID must not be empty")
        if gate_id in self._gates:
            raise ValueError(f"Duplicate verification gate: {gate_id}")
        self._gates[gate_id] = gate

    def run(self, context: GateContext) -> VerificationReport:
        results: list[GateResult] = []
        for gate_id, gate in self._gates.items():
            try:
                result = gate.run(context)
                if not isinstance(result, GateResult):
                    raise TypeError("Gate must return a validated GateResult")
                if result.gate_id != gate_id:
                    raise ValueError("Gate result does not match the registered gate ID")
                if result.status == "pass" and not result.complete:
                    result = GateResult(
                        gate_id=gate_id, status="error", complete=False,
                        message=f"Incomplete gate result: {result.message}",
                        evidence_ids=result.evidence_ids,
                    )
            except Exception as error:
                result = GateResult(
                    gate_id=gate_id, status="error", complete=False,
                    message=f"{type(error).__name__}: {error}",
                )
            results.append(result)
        return VerificationReport(snapshot_id=context.ir.snapshot_id, results=tuple(results))
