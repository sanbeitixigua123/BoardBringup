from __future__ import annotations

from pathlib import Path
from typing import Literal

from boardbringup.dft.workflow import (PlanApproval, canonical_options_hash, canonical_plan_hash,
                                       create_plan_approval)
from boardbringup.ir.models import CircuitIR, FrozenModel

ErrorCode = Literal["EDA_UNAVAILABLE", "AMBIGUOUS_BOARD", "PARTIAL_SNAPSHOT", "SPEC_UNCONFIRMED", "SPEC_COVERAGE_GAP", "STALE_PLAN", "SOURCE_CHANGED", "UNSAFE_OUTPUT_PATH", "VERIFICATION_INCOMPLETE", "JOB_BUSY", "JOB_NOT_FOUND", "GRANT_NOT_FOUND", "INVALID_REQUEST"]


class ApplicationError(RuntimeError):
    def __init__(self, code: ErrorCode, message: str, retryable: bool = False, next_action: str = "",
                 *, result: dict[str, object] | None = None) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        self.next_action = next_action
        self.result = result
        super().__init__(f"{code}: {message}")


class ProjectGrant(FrozenModel):
    grant_id: str
    source_path: Path
    source_root: Path
    source_sha256: str
    board_name: str | None = None
    pcb_uuid: str | None = None


class WorkspaceGrant(FrozenModel):
    workspace_id: str
    root_path: Path

ArtifactKind = Literal["dft_project", "workbench_html", "spec_json", "report_json"]


class ArtifactRecord(FrozenModel):
    artifact_id: str
    kind: ArtifactKind
    path: Path
    sha256: str
    snapshot_id: str | None = None
    source_grant_id: str | None = None
    board_name: str | None = None
    pcb_uuid: str | None = None


class InspectionResult(FrozenModel):
    ir: CircuitIR
    source_path: Path
    source_root: Path
    source_sha256: str


class JobEvent(FrozenModel):
    seq: int
    stage: str
    message: str
    timestamp_utc: str

JobStatus = Literal["queued", "running", "verifying", "delivered", "reuse_only", "refused", "completed", "failed", "cancelling", "cancelled"]


class JobSnapshot(FrozenModel):
    job_id: str
    kind: str
    status: JobStatus
    events: tuple[JobEvent, ...] = ()
    result: dict[str, object] | None = None
    error: str | None = None
    error_code: ErrorCode | None = None
