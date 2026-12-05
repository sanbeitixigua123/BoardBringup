"""Typed adapter contracts; implementations own every native EDA operation."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from boardbringup.ir.models import (
    BoardSelector, FrozenModel, IrPad, IrTestPoint, IrTrack, RawBoard, RawRatline,
)


class BackendCapabilities(FrozenModel):
    read: bool = False
    write_testpoints: bool = False
    write_short_branches: bool = False
    write_silkscreen: bool = False
    save: bool = False
    persistent_readback: bool = False
    paginated_ratlines: bool = False
    detailed_drc: bool = False
    export_testpoints: bool = False
    via_mask_opening: bool = False
    bottom_placement: bool = False
    pour_rebuild: bool = False


class StagedProject(FrozenModel):
    source_path: Path
    staged_path: Path
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selector: BoardSelector = Field(default_factory=BoardSelector)
    manifest_name: str | None = None

    @model_validator(mode="after")
    def require_independent_copy(self) -> StagedProject:
        if self.source_path.resolve() == self.staged_path.resolve():
            raise ValueError("Staged project must be independent of the source")
        return self


class EditorSession(FrozenModel):
    session_id: str = Field(min_length=1)
    project: StagedProject
    writable: bool = False
    pcb_uuid: str | None = None


class NetRef(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    id: str | None = None


class SilkscreenWrite(FrozenModel):
    """Structured annotation; native scripts are never accepted as plan data."""

    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    layer: str
    x: float
    y: float
    height: float = Field(gt=0)


class ValidatedWritePlan(FrozenModel):
    """Snapshot-bound output of deterministic planning and safety validation."""

    plan_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    nets: tuple[NetRef, ...] = ()
    testpoints: tuple[IrTestPoint, ...] = ()
    tracks: tuple[IrTrack, ...] = ()
    silkscreen: tuple[SilkscreenWrite, ...] = ()
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    pad_diameter_mil: float = Field(default=40.0, gt=0)

    @model_validator(mode="after")
    def check_snapshot_and_native_types(self) -> ValidatedWritePlan:
        if any(net.snapshot_id != self.snapshot_id for net in self.nets):
            raise ValueError("All network references must belong to the plan snapshot")
        if any(point.pad_type != "TEST" for point in self.testpoints):
            raise ValueError("New testpoints must use native TEST pads")
        return self


class WriteReceipt(FrozenModel):
    plan_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    created_ids: tuple[str, ...] = ()
    testpoints: tuple[IrTestPoint, ...] = ()
    tracks: tuple[IrTrack, ...] = ()
    silkscreen: tuple[SilkscreenWrite, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    pad_diameter_mil: float = Field(default=40.0, gt=0)


class Readback(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    pads: tuple[IrPad, ...] = ()
    testpoints: tuple[IrTestPoint, ...] = ()
    tracks: tuple[IrTrack, ...] = ()
    silkscreen: tuple[SilkscreenWrite, ...] = ()
    complete: bool = False
    missing_ids: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class RatlinePage(FrozenModel):
    net: NetRef
    ratlines: tuple[RawRatline, ...] = ()
    next_cursor: str | None = None
    complete: bool = False
    errors: tuple[str, ...] = ()


class DrcProfile(FrozenModel):
    name: str = "native_full"
    rule_ids: tuple[str, ...] = ()
    require_complete: Literal[True] = True


class DrcViolation(FrozenModel):
    id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    message: str
    object_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    severity: Literal["error", "warning"] = "error"


class DrcReport(FrozenModel):
    status: Literal["COMPLETE", "INCOMPLETE_RESULT", "RULE_ERROR"] = "INCOMPLETE_RESULT"
    violations: tuple[DrcViolation, ...] = ()
    checked_rule_ids: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return self.status == "COMPLETE" and not self.errors


class TestPointEntry(FrozenModel):
    pad_id: str = Field(min_length=1)
    net: str = Field(min_length=1)
    layer: str
    x: float
    y: float
    name: str | None = None


class TestPointReport(FrozenModel):
    entries: tuple[TestPointEntry, ...] = ()
    complete: bool = False
    errors: tuple[str, ...] = ()


class ProjectReader(Protocol):
    def read(self, project: Path, selector: BoardSelector) -> RawBoard: ...


@runtime_checkable
class EDABackend(Protocol):
    def capabilities(self) -> BackendCapabilities: ...
    def open(self, project: StagedProject, *, writable: bool) -> EditorSession: ...
    def read_board(self, session: EditorSession) -> RawBoard: ...
    def apply(self, session: EditorSession, plan: ValidatedWritePlan) -> WriteReceipt: ...
    def save(self, session: EditorSession) -> bool: ...
    def close_destroy(self, session: EditorSession) -> None: ...
    def abort(self, session: EditorSession) -> None: ...
    def readback(self, session: EditorSession, receipt: WriteReceipt) -> Readback: ...
    def ratline_page(self, session: EditorSession, net: NetRef, cursor: str | None) -> RatlinePage: ...
    def detailed_drc(self, session: EditorSession, profile: DrcProfile) -> DrcReport: ...
    def export_testpoints(self, session: EditorSession) -> TestPointReport: ...
