"""Extensible deterministic placement strategies and their registry."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import Field, model_validator

from boardbringup.eda.ports import NetRef, ValidatedWritePlan
from boardbringup.ir.models import CircuitIR, FrozenModel

StrategyLevel = Literal["L0", "L1", "L2", "L3", "L4", "L_EXT"]


class StrategyMetadata(FrozenModel):
    strategy_id: str = Field(min_length=1)
    level: StrategyLevel
    description: str = ""
    enabled: bool = False
    side: Literal["top", "bottom", "either"] = "top"
    requires_pour_rebuild: bool = False


class DftCandidate(FrozenModel):
    option_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    strategy_id: str = Field(min_length=1)
    level: StrategyLevel
    net: NetRef
    object_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    layer: str | None = None
    x: float | None = None
    y: float | None = None

    @model_validator(mode="after")
    def require_bound_net(self) -> DftCandidate:
        if self.net.snapshot_id != self.snapshot_id:
            raise ValueError("Candidate net belongs to another snapshot")
        return self


class PlacementRequest(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    nets: tuple[NetRef, ...]
    allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4")
    side: Literal["top", "bottom", "either"] = "top"
    allow_pour_rebuild: bool = False

    @model_validator(mode="after")
    def require_bound_nets(self) -> PlacementRequest:
        if any(net.snapshot_id != self.snapshot_id for net in self.nets):
            raise ValueError("Requested nets belong to another snapshot")
        return self


class PlacementPlan(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    candidates: tuple[DftCandidate, ...] = ()
    write_plan: ValidatedWritePlan | None = None
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_bound_plan(self) -> PlacementPlan:
        if any(candidate.snapshot_id != self.snapshot_id for candidate in self.candidates):
            raise ValueError("Placement candidates belong to another snapshot")
        if self.write_plan is not None and self.write_plan.snapshot_id != self.snapshot_id:
            raise ValueError("Write plan belongs to another snapshot")
        return self


class PlacementStrategy(Protocol):
    @property
    def metadata(self) -> StrategyMetadata: ...
    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan: ...


class StrategyRegistry:
    """Register implementations; future levels remain disabled until explicitly enabled."""

    def __init__(self) -> None:
        self._strategies: dict[str, PlacementStrategy] = {}
        self._metadata: dict[str, StrategyMetadata] = {}

    def register(self, strategy: PlacementStrategy) -> None:
        metadata = strategy.metadata
        if metadata.strategy_id in self._strategies:
            raise ValueError(f"Duplicate strategy: {metadata.strategy_id}")
        self._strategies[metadata.strategy_id] = strategy
        self._metadata[metadata.strategy_id] = metadata

    def get(self, strategy_id: str) -> PlacementStrategy:
        return self._strategies[strategy_id]

    def list_enabled(
        self, *, levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
        side: Literal["top", "bottom", "either"] = "top",
        allow_pour_rebuild: bool = False,
    ) -> tuple[PlacementStrategy, ...]:
        return tuple(
            self._strategies[strategy_id]
            for strategy_id, metadata in sorted(self._metadata.items())
            if metadata.enabled and metadata.level in levels
            and (side == "either" or metadata.side in (side, "either"))
            and (allow_pour_rebuild or not metadata.requires_pour_rebuild)
        )
