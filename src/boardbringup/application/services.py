from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Literal

from boardbringup.dft import DftPlanReport, StrategyLevel, plan_dft, run_dft_apply
from boardbringup.dft.workflow import (PlanApproval, canonical_options_hash, create_plan_approval)
from boardbringup.diagnosis.engine import BringupState, diagnose_board
from boardbringup.diagnosis.spec import BringupSpec
from boardbringup.diagnosis.inference import infer_spec_draft
from boardbringup.diagnosis.spec_document import (CoverageEntry, SpecDocument, apply_spec_edits, confirm_spec_document)
from boardbringup.diagnosis.ports import Observation, RuleProviderRegistry
from boardbringup.llm.ports import LLMClient
from boardbringup.eda.lceda_cli import DoctorReport, LcedaCliBackend, source_sha256
from boardbringup.ir.models import BoardSelector, CircuitIR
from boardbringup.workbench import export_workbench_html
from .contracts import (ApplicationError, ArtifactRecord, InspectionResult, JobSnapshot,
                        JobStatus, ProjectGrant, WorkspaceGrant)
from .coordinator import ExecutionCoordinator, JobContext
from .inspection import inspect_project
from .paths import PathGrantStore, _check_chain

InspectionMode = Literal["auto", "online", "offline"]
PlanSide = Literal["top", "bottom", "either"]


def _validate_plan_source(grant: ProjectGrant) -> None:
    try:
        fingerprint = source_sha256(grant.source_root)
    except (OSError, ValueError) as error:
        raise ApplicationError("SOURCE_CHANGED", "Unable to verify the source fingerprint") from error
    if fingerprint != grant.source_sha256:
        raise ApplicationError("SOURCE_CHANGED", "Source changed while creating plan preview")


class BoardBringupService:
    def __init__(self, *, grants: PathGrantStore | None = None,
                 coordinator: ExecutionCoordinator | None = None,
                 backend: LcedaCliBackend | None = None) -> None:
        self.grants = grants or PathGrantStore()
        self.coordinator = coordinator or ExecutionCoordinator()
        self.backend = backend or LcedaCliBackend()
        self._apply_submission_lock = threading.Lock()

    def doctor(self) -> DoctorReport:
        return self.backend.doctor()

    def register_project(self, path: Path, *, board_name: str | None = None,
                         pcb_uuid: str | None = None) -> ProjectGrant:
        return self.grants.register_project(path, board_name=board_name, pcb_uuid=pcb_uuid)

    def register_workspace(self, path: Path) -> WorkspaceGrant:
        return self.grants.register_workspace(path)

    def _inspect(self, grant: ProjectGrant, mode: InspectionMode,
                 selector: BoardSelector | None) -> InspectionResult:
        if source_sha256(grant.source_root) != grant.source_sha256:
            raise ApplicationError("SOURCE_CHANGED", "Registered project changed since authorization")
        actual_selector = selector or BoardSelector(board_name=grant.board_name, pcb_uuid=grant.pcb_uuid)
        return inspect_project(grant.source_path, actual_selector, mode, backend=self.backend)

    def _run_serial(self, kind: str, fn: Callable[[], object]) -> object:
        def execute(context: JobContext) -> dict[str, object]:
            value = fn()
            return {"value": value}
        snapshot = self.coordinator.submit(kind, execute, requires_eda=True)
        while snapshot.status in ("queued", "running", "verifying", "cancelling"):
            time.sleep(0.02)
            snapshot = self.coordinator.get_job(snapshot.job_id)
        if snapshot.status == "failed":
            raise ApplicationError(snapshot.error_code or "EDA_UNAVAILABLE", snapshot.error or "Inspection job failed")
        if snapshot.status == "cancelled":
            raise ApplicationError("JOB_BUSY", "Inspection job was cancelled")
        return snapshot.result["value"] if snapshot.result is not None else None

    def inspect_grant(self, grant_id: str, *, mode: InspectionMode = "auto",
                      selector: BoardSelector | None = None) -> InspectionResult:
        grant = self.grants.get_project(grant_id)
        if mode == "offline":
            return self._inspect(grant, mode, selector)
        value = self._run_serial("inspect", lambda: self._inspect(grant, mode, selector))
        if not isinstance(value, InspectionResult):
            raise ApplicationError("VERIFICATION_INCOMPLETE", "Inspection job returned no inspection result")
        return value

    def plan_dft_preview(self, grant_id: str, *, mode: InspectionMode = "auto",
                         selector: BoardSelector | None = None, net_names: Sequence[str] | None = None,
                         allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
                         side: PlanSide = "top", prefer_reuse: bool = True
                         ) -> tuple[InspectionResult, DftPlanReport, PlanApproval]:
        grant = self.grants.get_project(grant_id)
        actual_selector = selector or BoardSelector(board_name=grant.board_name, pcb_uuid=grant.pcb_uuid)
        inspection = self.inspect_grant(grant_id, mode=mode, selector=actual_selector)
        plan, approval = self.plan_dft_for_inspection(
            grant_id, inspection, selector=actual_selector, net_names=net_names,
            allowed_levels=allowed_levels, side=side, prefer_reuse=prefer_reuse,
        )
        return inspection, plan, approval

    def plan_dft_for_inspection(
        self, grant_id: str, inspection: InspectionResult, *, selector: BoardSelector | None = None,
        net_names: Sequence[str] | None = None,
        allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
        side: PlanSide = "top", prefer_reuse: bool = True,
    ) -> tuple[DftPlanReport, PlanApproval]:
        grant = self.grants.get_project(grant_id)
        if inspection.source_sha256 != grant.source_sha256:
            raise ApplicationError("SOURCE_CHANGED", "Source changed while creating plan preview")
        _validate_plan_source(grant)
        actual_selector = selector or BoardSelector(board_name=grant.board_name, pcb_uuid=grant.pcb_uuid)
        if (actual_selector.pcb_uuid not in (None, inspection.ir.pcb_uuid)
                or actual_selector.board_name not in (None, inspection.ir.board_name)):
            raise ApplicationError("STALE_PLAN", "Selector differs from the inspected board")
        plan = plan_dft(inspection.ir, net_names=net_names, allowed_levels=allowed_levels,
                        side=side, prefer_reuse=prefer_reuse)
        _validate_plan_source(grant)
        approval = create_plan_approval(source_sha256=grant.source_sha256, plan=plan,
                                        pcb_uuid=inspection.ir.pcb_uuid or actual_selector.pcb_uuid,
                                        board_name=inspection.ir.board_name or actual_selector.board_name,
                                        net_names=net_names,
                                        allowed_levels=allowed_levels, side=side,
                                        prefer_reuse=prefer_reuse)
        return plan, approval

    def submit_dft_apply(self, *, grant_id: str, workspace_id: str, approval: PlanApproval,
                         output_name: str, net_names: Sequence[str] | None = None,
                         allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
                         side: PlanSide = "top", prefer_reuse: bool = True,
                         idempotency_key: str | None = None,
                         selector: BoardSelector | None = None) -> JobSnapshot:
        grant = self.grants.get_project(grant_id)
        expected_options = canonical_options_hash(net_names=net_names, allowed_levels=allowed_levels,
                                                  side=side, prefer_reuse=prefer_reuse)
        if source_sha256(grant.source_root) != grant.source_sha256 or approval.source_sha256 != grant.source_sha256:
            raise ApplicationError("SOURCE_CHANGED", "Source fingerprint differs from the approval")
        if approval.options_hash != expected_options:
            raise ApplicationError("STALE_PLAN", "Approved options differ from apply request")
        if selector is not None:
            if ((selector.pcb_uuid is not None and approval.pcb_uuid is not None and
                 selector.pcb_uuid != approval.pcb_uuid) or
                    (selector.board_name is not None and approval.board_name is not None and
                     selector.board_name != approval.board_name)):
                raise ApplicationError("STALE_PLAN", "Selector differs from approved board")
            apply_selector = BoardSelector(
                board_name=selector.board_name or approval.board_name or grant.board_name,
                pcb_uuid=selector.pcb_uuid or approval.pcb_uuid or grant.pcb_uuid,
            )
        else:
            apply_selector = BoardSelector(
                board_name=approval.board_name or grant.board_name,
                pcb_uuid=approval.pcb_uuid or grant.pcb_uuid,
            )
        fingerprint_payload = json.dumps(
            [grant_id, workspace_id, approval.approval_id, output_name, approval.options_hash],
            ensure_ascii=False, separators=(",", ":"),
        )
        request_fingerprint = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()

        def execute(context: JobContext) -> tuple[JobStatus, dict[str, object] | None]:
            if context.is_cancelled():
                return "cancelled", None
            context.emit("apply", "Applying approved DFT plan")
            result = run_dft_apply(grant.source_path, out_project=output_path,
                                   backend=self.backend, selector=apply_selector,
                                   net_names=net_names, allowed_levels=allowed_levels, side=side,
                                   prefer_reuse=prefer_reuse, approval=approval)
            result_payload: dict[str, object] = {"dft_result": result.model_dump(mode="json"), "artifact": None}
            if result.status == "delivered" and result.delivered and result.output_path is not None:
                try:
                    artifact = self.grants.register_artifact(
                        kind="dft_project", path=result.output_path, snapshot_id=result.output_snapshot_id,
                        source_grant_id=grant_id, expected_sha256=result.output_sha256,
                        board_name=apply_selector.board_name, pcb_uuid=apply_selector.pcb_uuid,
                        workspace_id=workspace_id,
                    )
                except ApplicationError as error:
                    raise ApplicationError(error.code, error.message, error.retryable, error.next_action,
                                           result=result_payload) from error
                return "delivered", {**result_payload, "artifact": artifact.model_dump(mode="json")}
            if result.status == "reuse_only":
                return "reuse_only", result_payload
            if result.status == "refused":
                return "refused", result_payload

            errors = "; ".join(result.errors) or result.status
            if result.status == "rejected":
                if any(error.startswith("SOURCE_CHANGED:") for error in result.errors):
                    raise ApplicationError("SOURCE_CHANGED", errors, result=result_payload)
                if any(error.startswith("STALE_PLAN:") for error in result.errors):
                    raise ApplicationError("STALE_PLAN", errors, result=result_payload)
            raise ApplicationError("VERIFICATION_INCOMPLETE", errors, result=result_payload)

        with self._apply_submission_lock:
            existing = self.coordinator.find_idempotent_job("dft_apply", idempotency_key, request_fingerprint)
            if existing is not None:
                return existing
            suffix = ""
            if grant.source_path.is_file() and not output_name.lower().endswith(grant.source_path.suffix.lower()):
                suffix = grant.source_path.suffix
            output_path = self.grants.allocate_output_path(workspace_id, grant_id, output_name, suffix=suffix)
            return self.coordinator.submit(
                "dft_apply", execute, idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint, requires_eda=True,
            )

    def infer_spec(self, ir: CircuitIR, *, source_sha256: str = "") -> SpecDocument:
        return infer_spec_draft(ir, source_sha256=source_sha256)

    def edit_spec_draft(self, doc: SpecDocument, *, spec: BringupSpec,
                       coverage: Sequence[CoverageEntry] | None = None) -> SpecDocument:
        return apply_spec_edits(doc, spec=spec, coverage=coverage)

    def confirm_spec(self, doc: SpecDocument, *, expected_revision: int,
                     expected_snapshot_id: str, acknowledge_defaults: bool = False) -> SpecDocument:
        return confirm_spec_document(doc, expected_revision=expected_revision,
                                     expected_snapshot_id=expected_snapshot_id,
                                     acknowledge_defaults=acknowledge_defaults)

    def diagnose(self, ir: CircuitIR, *, spec: BringupSpec | None = None,
                 spec_document: SpecDocument | None = None, observations: Sequence[Observation] = (), completed_stages: Sequence[str] = (),
                 registry: RuleProviderRegistry | None = None, llm_client: LLMClient | None = None) -> BringupState:
        return diagnose_board(ir, spec=spec, spec_document=spec_document, observations=observations,
                              completed_stages=completed_stages, registry=registry, llm_client=llm_client)

    def export_workbench_artifact(self, *, grant_id: str, workspace_id: str,
                                  output_name: str, ir: CircuitIR, state: BringupState,
                                  dft_plan: DftPlanReport | None = None,
                                  commit_guard: AbstractContextManager[None] | None = None) -> ArtifactRecord:
        document = export_workbench_html(ir, state, dft_plan=dft_plan).encode("utf-8")
        digest = hashlib.sha256(document).hexdigest()
        with commit_guard if commit_guard is not None else nullcontext():
            path = self.grants.allocate_output_path(workspace_id, grant_id, output_name, suffix=".html")
            try:
                stream = _check_chain(path).open("xb")
            except FileExistsError as error:
                raise ApplicationError("UNSAFE_OUTPUT_PATH", "Workbench output already exists") from error
            file_info = None
            try:
                with stream:
                    file_info = os.fstat(stream.fileno())
                    stream.write(document)
                return self.grants.register_artifact(
                    kind="workbench_html", path=path, snapshot_id=ir.snapshot_id,
                    source_grant_id=grant_id, expected_sha256=digest,
                    workspace_id=workspace_id,
                )
            except BaseException:
                if file_info is not None and path.exists() and os.path.samestat(file_info, _check_chain(path).lstat()):
                    path.unlink(missing_ok=True)
                raise

    def shutdown(self) -> None:
        self.coordinator.shutdown()
