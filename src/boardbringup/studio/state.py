"""Snapshot-bound Studio state; all filesystem capabilities originate on the server."""
from __future__ import annotations

import errno
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from boardbringup.application import (ApplicationError, BoardBringupService, InspectionResult,
                                     ProjectGrant, WorkspaceGrant)
from boardbringup.application.paths import _check_chain
from boardbringup.eda.lceda_cli import source_sha256
from boardbringup.dft import DftPlanReport, StrategyLevel
from boardbringup.dft.workflow import PlanApproval
from boardbringup.diagnosis.spec import BringupSpec
from boardbringup.diagnosis.spec_document import CoverageEntry, SpecDocument
from boardbringup.eda.lceda_cli import DoctorReport
from boardbringup.ir.models import BoardSelector, CircuitIR
from boardbringup.workbench.payload import JsonValue, build_workbench_payload
from .desktop import DesktopAdapter

_SAMPLE_ROOT = Path(__file__).resolve().parents[3] / "examples" / "boards"
# In a src-layout checkout parents[3] is src, not the repository root.
if not _SAMPLE_ROOT.is_dir():
    _SAMPLE_ROOT = Path(__file__).resolve().parents[4] / "examples" / "boards"
BUILTIN_SAMPLES = {name: _SAMPLE_ROOT / name
                   for name in ("BoardA_L3", "BoardB_L4", "BoardC_Refusal")}


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class InspectRequest(RequestModel):
    mode: Literal["auto", "online", "offline"] = "auto"
    selector: BoardSelector | None = None


class PlanOptions(RequestModel):
    net_names: list[str] | None = None
    allowed_levels: list[StrategyLevel] = Field(default_factory=lambda: ["L0", "L1", "L3", "L4"])
    side: Literal["top", "bottom", "either"] = "top"
    prefer_reuse: bool = True


class PlanRequest(PlanOptions):
    grant_id: str
    mode: Literal["auto", "online", "offline"] = "auto"
    selector: BoardSelector | None = None


class ApplyRequest(RequestModel):
    workspace_id: str | None = None
    output_name: str = "boardbringup-dft"
    idempotency_key: str | None = None


class SpecRequest(RequestModel):
    grant_id: str
    snapshot_id: str | None = None


class EditSpecRequest(RequestModel):
    expected_revision: int = Field(ge=1)
    spec: BringupSpec
    coverage: list[CoverageEntry] | None = None


class ConfirmSpecRequest(RequestModel):
    expected_revision: int = Field(ge=1)
    expected_snapshot_id: str
    acknowledge_defaults: bool = False


class WorkbenchRequest(SpecRequest):
    workspace_id: str | None = None
    output_name: str = "boardbringup-workbench"
    doc_id: str | None = None
    plan_id: str | None = None


@dataclass(frozen=True)
class StoredPlan:
    plan_id: str
    grant_id: str
    selector: BoardSelector
    options: PlanOptions
    plan: DftPlanReport
    approval: PlanApproval


class StudioState:
    BUILTIN_SAMPLES = BUILTIN_SAMPLES

    def __init__(self, service: BoardBringupService | None = None,
                 desktop: DesktopAdapter | None = None, workspace_dir: Path | None = None,
                 project: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._dialog_lock = threading.Lock()
        self._doctor_lock = threading.Lock()
        self._doctor_cache: DoctorReport | None = None
        self._doctor_cached_at = 0.0
        self._grant_generations: dict[str, int] = {}
        self._launch_hint: dict[str, str | None] | None = None
        self.service = service if service is not None else BoardBringupService()
        self.desktop = desktop if desktop is not None else DesktopAdapter()
        self.inspections: dict[tuple[str, str], InspectionResult] = {}
        self.grant_last_snapshot: dict[str, str] = {}
        self.plans: dict[str, StoredPlan] = {}
        self.spec_docs: dict[str, SpecDocument] = {}
        self._doc_grants: dict[str, str] = {}
        self._automatic_workspace: Path | None = None
        self._stopped = False
        self.initial_project: ProjectGrant | None = None
        try:
            if workspace_dir is None:
                workspace_dir = Path(tempfile.mkdtemp(prefix="boardbringup-studio-out-"))
                self._automatic_workspace = workspace_dir
            else:
                workspace_dir = _check_chain(workspace_dir)
                workspace_dir.mkdir(parents=True, exist_ok=True)
            self.default_workspace: WorkspaceGrant = self.service.register_workspace(workspace_dir)
            if project is not None:
                self.initial_project = self.service.register_project(project)
        except BaseException:
            self.shutdown()
            raise

    def _board_payload(self, ir: CircuitIR, dft_plan: DftPlanReport | None = None) -> dict[str, JsonValue]:
        base_state = self.service.diagnose(ir)
        return build_workbench_payload(ir, base_state, dft_plan=dft_plan)

    def _remember(self, grant_id: str, inspection: InspectionResult) -> None:
        self.inspections[grant_id, inspection.ir.snapshot_id] = inspection
        self.grant_last_snapshot[grant_id] = inspection.ir.snapshot_id

    def _begin_grant_operation(self, grant_id: str) -> tuple[ProjectGrant, int]:
        if self._stopped:
            raise ApplicationError("JOB_BUSY", "Studio is shutting down")
        grant = self.service.grants.get_project(grant_id)
        generation = self._grant_generations.get(grant_id, 0) + 1
        self._grant_generations[grant_id] = generation
        return grant, generation

    def _validate_grant_generation(self, grant: ProjectGrant, generation: int) -> None:
        if self._stopped or self._grant_generations.get(grant.grant_id, 0) != generation:
            raise ApplicationError("STALE_PLAN", "Project operation was superseded or Studio has stopped")
        if self.service.grants.get_project(grant.grant_id) != grant:
            raise ApplicationError("STALE_PLAN", "Project authorization changed during the operation")

    def try_begin_dialog(self) -> bool:
        return self._dialog_lock.acquire(blocking=False)

    def end_dialog(self) -> None:
        self._dialog_lock.release()

    def record_launch_hint(self, action: str, project: str | None = None,
                           uuid: str | None = None) -> None:
        with self._lock:
            self._launch_hint = {"action": action, "project": project, "uuid": uuid}

    def _inspection(self, grant_id: str, snapshot_id: str | None = None) -> InspectionResult:
        if self._stopped:
            raise ApplicationError("STALE_PLAN", "Studio is shutting down")
        grant = self.service.grants.get_project(grant_id)
        if source_sha256(grant.source_root) != grant.source_sha256:
            raise ApplicationError("SOURCE_CHANGED", "Registered project changed since authorization")
        current = self.grant_last_snapshot.get(grant_id)
        if current is None:
            raise ApplicationError("INVALID_REQUEST", "Inspect this project before continuing")
        if snapshot_id is not None and snapshot_id != current:
            raise ApplicationError("STALE_PLAN", "Snapshot is not the latest inspection of this project")
        return self.inspections[grant_id, current]

    def _document(self, doc_id: str) -> SpecDocument:
        doc = self.spec_docs.get(doc_id)
        if doc is None:
            raise ApplicationError("GRANT_NOT_FOUND", "Unknown specification document")
        self._inspection(self._doc_grants[doc_id], doc.snapshot_id)
        return doc

    def _plan(self, plan_id: str, grant_id: str | None = None) -> StoredPlan:
        stored = self.plans.get(plan_id)
        if stored is None:
            raise ApplicationError("GRANT_NOT_FOUND", "Unknown plan")
        if grant_id is not None and stored.grant_id != grant_id:
            raise ApplicationError("STALE_PLAN", "Plan belongs to a different project")
        self._inspection(stored.grant_id, stored.plan.snapshot_id)
        return stored

    def environment(self) -> dict[str, object]:
        # Serialize refreshes without holding the state lock across a native CLI call.
        with self._doctor_lock:
            if self._doctor_cache is None or time.monotonic() - self._doctor_cached_at >= 5.0:
                self._doctor_cache = self.service.doctor()
                self._doctor_cached_at = time.monotonic()
            doctor = self._doctor_cache.model_dump(mode="json")
        with self._lock:
            return {"default_workspace": self.default_workspace.model_dump(mode="json"),
                    "initial_project": (self.initial_project.model_dump(mode="json")
                                        if self.initial_project is not None else None),
                    "projects": [grant.model_dump(mode="json")
                                 for grant in self.service.grants.list_recent_projects()],
                    "samples": [{"name": name, "available": path.exists()}
                                for name, path in self.BUILTIN_SAMPLES.items()],
                    "doctor": doctor,
                    "launch_hint": dict(self._launch_hint) if self._launch_hint is not None else None}

    def list_eda_sessions(self) -> list[dict[str, object]]:
        sessions: list[dict[str, object]] = []
        for session in self.service.backend.list_user_sessions():
            raw_path = str(session.get("path") or "")
            importable = bool(session["importable"]) if "importable" in session else bool(raw_path)
            path_summary = str(Path(Path(raw_path).parent.name) / str(session["name"])) if raw_path else ""
            sessions.append({
                "session_id": session["session_id"], "title": session["title"],
                "name": session["name"], "kind": session["kind"], "path_summary": path_summary,
                "project_uuid": session.get("project_uuid", ""),
                "storage": session.get("storage", "local" if importable else "cloud"),
                "importable": importable, "note": session.get("note", ""),
            })
        return sessions

    def register_from_eda_session(self, session_id: str) -> ProjectGrant:
        match = next((session for session in self.service.backend.list_user_sessions()
                      if session["session_id"] == session_id), None)
        if match is None:
            raise ApplicationError("GRANT_NOT_FOUND", "Unknown or no longer available EDA session")
        raw_path = str(match.get("path") or "")
        if not bool(match.get("importable", bool(raw_path))) or not raw_path.strip():
            raise ApplicationError(
                "INVALID_REQUEST",
                str(match.get("note") or "该 EDA 会话为云端工程，暂无本地工程路径，请先导出本地 .eprj3/.eprj2"),
            )
        return self.service.register_project(Path(raw_path))

    def register_sample(self, name: str) -> ProjectGrant:
        path = self.BUILTIN_SAMPLES.get(name)
        if path is None or not path.exists():
            raise ApplicationError("GRANT_NOT_FOUND", "Unknown or unavailable builtin sample")
        return self.service.register_project(path)

    def inspect(self, grant_id: str, request: InspectRequest) -> dict[str, object]:
        with self._lock:
            grant, generation = self._begin_grant_operation(grant_id)
            mode, selector = request.mode, request.selector
        inspection = self.service.inspect_grant(grant_id, mode=mode, selector=selector)
        payload = self._board_payload(inspection.ir)
        with self._lock:
            self._validate_grant_generation(grant, generation)
            self._remember(grant_id, inspection)
        return {"snapshot_id": inspection.ir.snapshot_id,
                "inspection": inspection.model_dump(mode="json"), "board_payload": payload}

    def create_plan(self, request: PlanRequest) -> dict[str, object]:
        with self._lock:
            grant = self.service.grants.get_project(request.grant_id)
            generation = self._grant_generations.get(request.grant_id, 0)
            selector = request.selector or BoardSelector(board_name=grant.board_name, pcb_uuid=grant.pcb_uuid)
            options = PlanOptions(net_names=request.net_names, allowed_levels=request.allowed_levels,
                                  side=request.side, prefer_reuse=request.prefer_reuse)
            snapshot_id = self.grant_last_snapshot.get(request.grant_id)
            cached = self.inspections.get((request.grant_id, snapshot_id)) if snapshot_id is not None else None
            if not (
                not self._stopped and cached is not None
                and selector.pcb_uuid in (None, cached.ir.pcb_uuid)
                and selector.board_name in (None, cached.ir.board_name)
                and ((request.mode == "offline" and cached.ir.source_kind != "online_cli")
                     or (request.mode in ("online", "auto") and cached.ir.source_kind == "online_cli"
                         and cached.ir.completeness == "full"))
                and cached.source_sha256 == grant.source_sha256 == source_sha256(grant.source_root)
            ):
                cached = None
                grant, generation = self._begin_grant_operation(request.grant_id)
        allowed_levels = tuple(options.allowed_levels)
        if cached is None:
            inspection, plan, approval = self.service.plan_dft_preview(
                request.grant_id, mode=request.mode, selector=selector,
                net_names=options.net_names, allowed_levels=allowed_levels,
                side=options.side, prefer_reuse=options.prefer_reuse,
            )
        else:
            inspection = cached
            plan, approval = self.service.plan_dft_for_inspection(
                request.grant_id, inspection, selector=selector,
                net_names=options.net_names, allowed_levels=allowed_levels,
                side=options.side, prefer_reuse=options.prefer_reuse,
            )
        payload = self._board_payload(inspection.ir, plan)
        stored = StoredPlan("plan-" + uuid.uuid4().hex, request.grant_id, selector, options, plan, approval)
        with self._lock:
            self._validate_grant_generation(grant, generation)
            if cached is None:
                self._remember(request.grant_id, inspection)
            elif self.grant_last_snapshot.get(request.grant_id) != inspection.ir.snapshot_id:
                raise ApplicationError("STALE_PLAN", "Project inspection changed during plan creation")
            self.plans[stored.plan_id] = stored
        return {"plan_id": stored.plan_id, "grant_id": stored.grant_id,
                "snapshot_id": inspection.ir.snapshot_id, "plan": plan.model_dump(mode="json"),
                "approval": approval.model_dump(mode="json"), "board_payload": payload}

    def apply_plan(self, plan_id: str, request: ApplyRequest) -> dict[str, object]:
        with self._lock:
            stored = self._plan(plan_id)
            options = stored.options
            job = self.service.submit_dft_apply(
                grant_id=stored.grant_id,
                workspace_id=request.workspace_id or self.default_workspace.workspace_id,
                approval=stored.approval, output_name=request.output_name,
                net_names=options.net_names, allowed_levels=tuple(options.allowed_levels),
                side=options.side, prefer_reuse=options.prefer_reuse,
                idempotency_key=request.idempotency_key, selector=stored.selector)
            return job.model_dump(mode="json")

    def create_spec(self, request: SpecRequest) -> SpecDocument:
        with self._lock:
            inspection = self._inspection(request.grant_id, request.snapshot_id)
            doc = self.service.infer_spec(inspection.ir, source_sha256=inspection.source_sha256)
            doc = doc.model_copy(update={"doc_id": f"spec-{request.grant_id}-{uuid.uuid4().hex}"})
            self.spec_docs[doc.doc_id] = doc
            self._doc_grants[doc.doc_id] = request.grant_id
            return doc

    def edit_spec(self, doc_id: str, request: EditSpecRequest) -> SpecDocument:
        with self._lock:
            doc = self._document(doc_id)
            if request.expected_revision != doc.revision:
                raise ApplicationError("SPEC_UNCONFIRMED", "Specification revision mismatch")
            updated = self.service.edit_spec_draft(doc, spec=request.spec, coverage=request.coverage)
            self.spec_docs[doc_id] = updated
            return updated

    def confirm_spec(self, doc_id: str, request: ConfirmSpecRequest) -> SpecDocument:
        with self._lock:
            doc = self._document(doc_id)
            confirmed = self.service.confirm_spec(
                doc, expected_revision=request.expected_revision,
                expected_snapshot_id=request.expected_snapshot_id,
                acknowledge_defaults=request.acknowledge_defaults)
            self.spec_docs[doc_id] = confirmed
            return confirmed

    def export_workbench(self, request: WorkbenchRequest) -> dict[str, object]:
        with self._lock:
            grant = self.service.grants.get_project(request.grant_id)
            generation = self._grant_generations.get(request.grant_id, 0)
            self._validate_grant_generation(grant, generation)
            inspection = self._inspection(request.grant_id, request.snapshot_id)
            doc = self._document(request.doc_id) if request.doc_id is not None else None
            if doc is not None and self._doc_grants[doc.doc_id] != request.grant_id:
                raise ApplicationError("SPEC_UNCONFIRMED", "Specification belongs to another project")
            plan = self._plan(request.plan_id, request.grant_id).plan if request.plan_id is not None else None
            workspace_id = request.workspace_id or self.default_workspace.workspace_id
        effective_doc = doc if doc is not None else self.service.infer_spec(
            inspection.ir, source_sha256=inspection.source_sha256
        )
        bringup = self.service.diagnose(inspection.ir, spec_document=effective_doc)

        @contextmanager
        def commit_guard() -> Iterator[None]:
            with self._lock:
                self._validate_grant_generation(grant, generation)
                if self._inspection(request.grant_id, inspection.ir.snapshot_id) != inspection:
                    raise ApplicationError("STALE_PLAN", "Project inspection changed during workbench export")
                if doc is not None and self._document(doc.doc_id) != doc:
                    raise ApplicationError("SPEC_UNCONFIRMED", "Specification changed during workbench export")
                yield

        artifact = self.service.export_workbench_artifact(
            grant_id=request.grant_id, workspace_id=workspace_id,
            output_name=request.output_name, ir=inspection.ir, state=bringup, dft_plan=plan,
            commit_guard=commit_guard())
        return artifact.model_dump(mode="json")

    def shutdown(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
        try:
            self.service.shutdown()
        finally:
            if self._automatic_workspace is not None:
                try:
                    self._automatic_workspace.rmdir()
                except OSError as error:
                    # Outputs are user artifacts: never recursively delete them.
                    if error.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
                        raise
