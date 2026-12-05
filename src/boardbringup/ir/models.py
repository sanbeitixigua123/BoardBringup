"""Immutable adapter records and canonical circuit snapshots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Coordinate = tuple[float, float]
BoundingBox = tuple[float, float, float, float]
SourceKind = Literal["online_cli", "offline_eprj3", "offline_eprj2"]
Completeness = Literal["full", "partial"]


class FrozenModel(BaseModel):
    """Shared validation policy for immutable contract records."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class BoardSelector(FrozenModel):
    board_name: str | None = None
    pcb_uuid: str | None = None
    sch_uuid: str | None = None


class RawComponent(FrozenModel):
    id: str = Field(min_length=1)
    reference: str
    value: str = ""
    footprint: str | None = None
    x: float | None = None
    y: float | None = None
    rotation: float = 0.0
    layer: str | None = None
    role: str | None = None
    pad_ids: tuple[str, ...] = ()


class RawNet(FrozenModel):
    name: str = Field(min_length=1)
    id: str | None = None
    role: str | None = None
    pad_ids: tuple[str, ...] = ()


class RawPad(FrozenModel):
    id: str = Field(min_length=1)
    component_id: str | None = None
    number: str | None = None
    net: str | None = None
    layer: str
    x: float
    y: float
    width: float = Field(default=0.0, ge=0)
    height: float = Field(default=0.0, ge=0)
    hole_diameter: float = Field(default=0.0, ge=0)
    rotation: float = 0.0
    shape: str = "unknown"
    pad_type: str = "unknown"
    exposed: bool | None = None


class RawTrack(FrozenModel):
    id: str = Field(min_length=1)
    net: str | None = None
    layer: str
    start: Coordinate
    end: Coordinate
    width: float = Field(ge=0)


class RawVia(FrozenModel):
    id: str = Field(min_length=1)
    net: str | None = None
    x: float
    y: float
    diameter: float = Field(ge=0)
    hole_diameter: float = Field(ge=0)
    layers: tuple[str, ...] = ()
    exposed: bool | None = None


class RawPour(FrozenModel):
    id: str = Field(min_length=1)
    net: str | None = None
    layer: str
    points: tuple[Coordinate, ...] = ()
    bounding_box: BoundingBox | None = None
    clearance: float | None = Field(default=None, ge=0)


class RawPouredRegion(FrozenModel):
    id: str = Field(min_length=1)
    pour_id: str | None = None
    net: str | None = None
    layer: str
    points: tuple[Coordinate, ...] = ()
    holes: tuple[tuple[Coordinate, ...], ...] = ()
    bounding_box: BoundingBox | None = None


class RawFill(FrozenModel):
    id: str = Field(min_length=1)
    net: str | None = None
    layer: str
    points: tuple[Coordinate, ...] = ()
    bounding_box: BoundingBox | None = None


class RawRegion(FrozenModel):
    id: str = Field(min_length=1)
    layer: str | None = None
    kind: str = "unknown"
    points: tuple[Coordinate, ...] = ()
    bounding_box: BoundingBox | None = None


class RawRatline(FrozenModel):
    id: str = Field(min_length=1)
    net: str
    start: Coordinate
    end: Coordinate
    object_ids: tuple[str, ...] = ()


class RawTestPoint(FrozenModel):
    id: str = Field(min_length=1)
    pad_id: str
    net: str
    layer: str
    x: float
    y: float
    pad_type: str = "TEST"


class IrComponent(RawComponent):
    """Component in canonical board units."""


class IrNet(RawNet):
    """Canonical connectivity and net role."""


class IrPad(RawPad):
    """Canonical pad geometry and probe accessibility."""


class IrTrack(RawTrack):
    """Canonical routed segment."""


class IrVia(RawVia):
    """Canonical via geometry."""


class IrPour(RawPour):
    """Canonical declared pour boundary."""


class IrPouredRegion(RawPouredRegion):
    """Canonical filled copper region; no connectivity inference."""


class IrFill(RawFill):
    """Canonical solid fill."""


class IrRegion(RawRegion):
    """Canonical region or keepout."""


class IrRatline(RawRatline):
    """Canonical unconnected segment."""


class IrTestPoint(RawTestPoint):
    """Canonical existing probe point."""


class RawBoard(FrozenModel):
    board_name: str
    source_kind: SourceKind
    completeness: Completeness = "partial"
    pcb_uuid: str | None = None
    unit: Literal["mil", "mm", "inch"] = "mil"
    components: tuple[RawComponent, ...] = ()
    nets: tuple[RawNet, ...] = ()
    pads: tuple[RawPad, ...] = ()
    tracks: tuple[RawTrack, ...] = ()
    vias: tuple[RawVia, ...] = ()
    pours: tuple[RawPour, ...] = ()
    poured_regions: tuple[RawPouredRegion, ...] = ()
    fills: tuple[RawFill, ...] = ()
    regions: tuple[RawRegion, ...] = ()
    ratlines: tuple[RawRatline, ...] = ()
    testpoints: tuple[RawTestPoint, ...] = ()
    opaque_records: tuple[dict[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()
    captured_at: str | None = None
    source_path: Path | None = None


class CircuitIR(FrozenModel):
    schema_version: str = "1.0"
    snapshot_id: str = Field(min_length=1)
    completeness: Completeness
    source_kind: SourceKind
    board_name: str
    pcb_uuid: str | None = None
    unit: Literal["mil"] = "mil"
    components: tuple[IrComponent, ...] = ()
    nets: tuple[IrNet, ...] = ()
    pads: tuple[IrPad, ...] = ()
    tracks: tuple[IrTrack, ...] = ()
    vias: tuple[IrVia, ...] = ()
    pours: tuple[IrPour, ...] = ()
    poured_regions: tuple[IrPouredRegion, ...] = ()
    fills: tuple[IrFill, ...] = ()
    regions: tuple[IrRegion, ...] = ()
    ratlines: tuple[IrRatline, ...] = ()
    testpoints: tuple[IrTestPoint, ...] = ()
    opaque_records: tuple[dict[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    summary: dict[str, int]
