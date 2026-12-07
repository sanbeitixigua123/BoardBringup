"""Apply a snapshot-bound DFT plan to an isolated copy and publish verified bytes."""

from __future__ import annotations

import hashlib
import json
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from boardbringup.eda.lceda_cli import (
    LcedaCliBackend, _resolve_staging_source, source_sha256, stage_writable_copy,
)
from boardbringup.eda.ports import DrcProfile, EDABackend, EditorSession, StagedProject, WriteReceipt
from boardbringup.ir.models import BoardSelector, FrozenModel
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.verification import (
    DetailedDrcGate, ExplicitSaveGate, GateContext, GatePipeline, GateResult, RatlineZeroGate,
    ReopenReadbackGate, TestPointExportGate, VerificationReport, drc_violation_key,
)
from boardbringup.verification.gates import _REQUIRED_GATE_IDS

from .geometry import DftGeometryConfig
from .planner import DftPlanReport, plan_dft
from .ports import StrategyLevel

ApplyStatus = Literal["delivered", "reuse_only", "refused", "rejected"]
StageCopy = Callable[[Path, BoardSelector | None], tuple[StagedProject, Callable[[], tuple[str, ...]]]]


class DftApplyResult(FrozenModel):
    status: ApplyStatus
    delivered: bool
    source_sha256: str
    output_path: Path | None = None
    output_sha256: str | None = None
    plan: DftPlanReport
    receipt: WriteReceipt | None = None
    verification: VerificationReport | None = None
    cleanup_warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    output_snapshot_id: str | None = None
    approved_plan_hash: str | None = None



class PlanApproval(FrozenModel):
    approval_id: str
    source_sha256: str
    snapshot_id: str
    pcb_uuid: str | None = None
    board_name: str | None = None
    canonical_plan_hash: str
    options_hash: str


def _stable_hash(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonical_plan_hash(plan: DftPlanReport) -> str:
    return _stable_hash(plan.model_dump(mode="json"))


def canonical_options_hash(*, net_names: Sequence[str] | None,
                           allowed_levels: tuple[StrategyLevel, ...], side: str,
                           prefer_reuse: bool) -> str:
    return _stable_hash({"net_names": tuple(net_names) if net_names is not None else (),
                         "allowed_levels": list(allowed_levels), "side": side,
                         "prefer_reuse": prefer_reuse})


def create_plan_approval(*, source_sha256: str, plan: DftPlanReport,
                         pcb_uuid: str | None = None, board_name: str | None = None,
                         net_names: Sequence[str] | None = None,
                         allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
                         side: str = "top", prefer_reuse: bool = True) -> PlanApproval:
    plan_hash = canonical_plan_hash(plan)
    options_hash = canonical_options_hash(net_names=net_names, allowed_levels=allowed_levels,
                                         side=side, prefer_reuse=prefer_reuse)
    binding = {"source_sha256": source_sha256, "snapshot_id": plan.snapshot_id,
               "pcb_uuid": pcb_uuid, "board_name": board_name,
               "canonical_plan_hash": plan_hash, "options_hash": options_hash}
    approval_id = f"approval-{_stable_hash(binding)[:16]}"
    return PlanApproval(approval_id=approval_id, **binding)


class _ApprovalMismatch(ValueError):
    pass

def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def validate_dft_output_path(source: Path, output: Path) -> Path:
    """Resolve a delivery target only after checking the original path for links."""

    output = output.expanduser()
    if _is_link(output):
        raise ValueError(f"Output must not be a symlink or reparse point: {output}")
    resolved_source, resolved_output = source.resolve(strict=True), output.resolve()
    if resolved_output.is_relative_to(resolved_source) or (
        resolved_output.exists() and resolved_output.samefile(resolved_source)
    ):
        raise ValueError("Output must be outside the source project")
    return resolved_output


def _validate_delivery_target(source: Path, output: Path) -> Path:
    target = validate_dft_output_path(source, output)
    if target.exists():
        raise FileExistsError(f"Cannot overwrite an existing project at {target}")
    for parent in target.parents:
        if parent.exists() and not parent.is_dir():
            raise NotADirectoryError(f"Output parent is not a directory: {parent}")
    return target


@contextmanager
def _editor_session(
    backend: EDABackend, project: StagedProject, *, writable: bool, errors: list[str],
) -> Iterator[EditorSession]:
    session = backend.open(project, writable=writable)
    try:
        yield session
    finally:
        try:
            backend.close_destroy(session)
        except Exception as error:
            kind = "Write" if writable else "Reopen"
            errors.append(f"{kind} session close failed: {type(error).__name__}: {error}")


def _check_source(source: Path, expected: str) -> None:
    if source_sha256(source) != expected:
        raise ValueError("Source project SHA256 changed during DFT apply")


def _create_output_parents(parent: Path, created: list[Path]) -> None:
    for directory in (*reversed(parent.parents), parent):
        if not directory.is_dir():
            try:
                directory.mkdir()
            except FileExistsError:
                if not directory.is_dir():
                    raise
            else:
                created.append(directory)


def _cleanup_staging(cleanup: Callable[[], tuple[str, ...]], errors: list[str], warnings: list[str]) -> None:
    try:
        warnings.extend(cleanup())
    except Exception as error:
        errors.append(f"Staging cleanup failed: {type(error).__name__}: {error}")
        warnings.extend(getattr(error, "__notes__", ()))


def _remove_delivery_scratch(scratch: Path, parent: Path) -> None:
    if scratch.parent != parent or scratch.resolve() != scratch or _is_link(scratch):
        raise ValueError(f"Refusing cleanup of an unsafe delivery path: {scratch}")
    shutil.rmtree(scratch)


class _AdditionalDrcGate(DetailedDrcGate):
    gate_id = "additional_drc"

    def __init__(self, profile: DrcProfile) -> None:
        self.profile = profile

    def run(self, context: GateContext) -> GateResult:
        return super().run(context.model_copy(update={"drc_profile": self.profile}))


def run_dft_apply(
    source_project: Path, *, out_project: Path, backend: EDABackend | None = None,
    selector: BoardSelector | None = None, net_names: Sequence[str] | None = None,
    allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
    side: Literal["top", "bottom", "either"] = "top", prefer_reuse: bool = True,
    config: DftGeometryConfig | None = None, drc_profile: DrcProfile | None = None,
    gate_pipeline: GatePipeline | None = None, stage_fn: StageCopy | None = None,
    approval: PlanApproval | None = None,
) -> DftApplyResult:
    """Double-check the source fingerprint and commit via one same-volume rename."""

    errors: list[str] = []
    warnings: list[str] = []
    created_parents: list[Path] = []
    status: ApplyStatus = "rejected"
    receipt: WriteReceipt | None = None
    verification: VerificationReport | None = None
    cleanup: Callable[[], tuple[str, ...]] | None = None
    source_path = source_project.expanduser()
    source_root = source_path
    initial_sha256 = ""
    scratch: Path | None = None
    target: Path | None = None
    output_sha256: str | None = None
    verified_sha256: str | None = None
    reopened_ir = None
    plan = DftPlanReport(snapshot_id="", completeness="partial", selected_nets=(),
                         warnings=("No DFT plan was produced",))
    phase = "Preflight"

    try:
        if _is_link(source_path):
            raise ValueError(f"Source must not be a symlink or reparse point: {source_path}")
        source_root = _resolve_staging_source(source_path).resolve(strict=True)
        source_path = source_path.resolve(strict=True)
        initial_sha256 = source_sha256(source_root)
        if approval is not None:
            if initial_sha256 != approval.source_sha256:
                errors.append("SOURCE_CHANGED: source SHA256 differs from the approved plan")
                raise _ApprovalMismatch("source fingerprint mismatch")
            actual_options_hash = canonical_options_hash(
                net_names=net_names, allowed_levels=allowed_levels,
                side=side, prefer_reuse=prefer_reuse,
            )
            if actual_options_hash != approval.options_hash:
                errors.append("STALE_PLAN: options_hash differs from the approved plan")
                raise _ApprovalMismatch("approved options mismatch")
        target = _validate_delivery_target(source_root, out_project)
        full_drc = DrcProfile()
        adapter = backend if backend is not None else LcedaCliBackend()
        custom_gates = gate_pipeline.gates if gate_pipeline is not None else ()
        configured_ratline = next((gate for gate in custom_gates if isinstance(gate, RatlineZeroGate)), None)
        pipeline = GatePipeline()
        pipeline.register(ExplicitSaveGate())
        pipeline.register(ReopenReadbackGate())
        pipeline.register(RatlineZeroGate() if configured_ratline is None else RatlineZeroGate(
            poll_attempts=configured_ratline.poll_attempts, poll_delay_s=configured_ratline.poll_delay_s,
        ))
        pipeline.register(DetailedDrcGate())
        pipeline.register(TestPointExportGate())
        for gate in custom_gates:
            if gate.gate_id not in _REQUIRED_GATE_IDS:
                pipeline.register(gate)
        if drc_profile is not None and drc_profile.rule_ids:
            pipeline.register(_AdditionalDrcGate(drc_profile))

        phase = "Staging"
        staged, cleanup = (stage_fn or stage_writable_copy)(source_path, selector)
        staged_path = staged.staged_path.resolve(strict=True)
        if (_is_link(staged.staged_path) or staged.source_path != source_root or
                staged.source_sha256 != initial_sha256 or staged_path.samefile(source_root) or
                staged_path.is_relative_to(source_root) or source_root.is_relative_to(staged_path) or
                target.is_relative_to(staged_path) or staged_path.is_relative_to(target) or
                source_sha256(staged_path) != initial_sha256):
            raise ValueError("Staging must provide an independent copy of the original project")

        phase = "Write session"
        saved = False
        with _editor_session(adapter, staged, writable=True, errors=errors) as write_session:
            ir = normalize_raw_board(adapter.read_board(write_session))
            reopen_project = staged.model_copy(update={"selector": staged.selector.model_copy(update={
                "pcb_uuid": ir.pcb_uuid or staged.selector.pcb_uuid, "board_name": ir.board_name,
            })})
            baseline = adapter.detailed_drc(write_session, full_drc)
            if not baseline.complete or baseline.status != "COMPLETE":
                raise ValueError(": ".join(("Incomplete baseline DRC", baseline.status, *baseline.errors)))
            baseline_ids = tuple(drc_violation_key(item) for item in baseline.violations)
            plan = plan_dft(ir, net_names=net_names, allowed_levels=allowed_levels, side=side,
                            prefer_reuse=prefer_reuse, config=config)
            if approval is not None:
                stale_reasons: list[str] = []
                if ir.snapshot_id != approval.snapshot_id:
                    stale_reasons.append("snapshot_id changed")
                if approval.pcb_uuid is not None and ir.pcb_uuid != approval.pcb_uuid:
                    stale_reasons.append("pcb_uuid changed")
                if approval.board_name is not None and ir.board_name != approval.board_name:
                    stale_reasons.append("board_name changed")
                if canonical_plan_hash(plan) != approval.canonical_plan_hash:
                    stale_reasons.append("canonical plan changed")
                if stale_reasons:
                    errors.append("STALE_PLAN: " + ", ".join(stale_reasons))
                    raise _ApprovalMismatch("approved plan no longer matches")
            if plan.write_plan is not None:
                write_plan = plan.write_plan
                receipt = adapter.apply(write_session, write_plan)
                if (receipt.plan_id != write_plan.plan_id or receipt.snapshot_id != write_plan.snapshot_id or
                        receipt.pad_diameter_mil != write_plan.pad_diameter_mil or
                        len(receipt.testpoints) != len(write_plan.testpoints) or
                        len(receipt.tracks) != len(write_plan.tracks) or
                        len(receipt.silkscreen) != len(write_plan.silkscreen)):
                    raise ValueError("Write receipt does not account for the planned primitives")
                try:
                    saved = adapter.save(write_session) is True
                except Exception as error:
                    errors.append(f"Save failed: {type(error).__name__}: {error}")

        phase = "Verification"
        if receipt is not None:
            if saved and not errors:
                with _editor_session(adapter, reopen_project, writable=False, errors=errors) as reopen_session:
                    reopened_ir = normalize_raw_board(adapter.read_board(reopen_session))
                    if ir.pcb_uuid is not None and reopened_ir.pcb_uuid != ir.pcb_uuid:
                        raise ValueError("Reopened PCB UUID differs from the written PCB")
                    verification = pipeline.run(GateContext(
                        ir=ir, backend=adapter, project=reopen_project, session=reopen_session, receipt=receipt,
                        baseline_drc_ids=baseline_ids, saved=True, reopened_from_disk=True,
                        reopened_ir=reopened_ir, drc_profile=full_drc,
                    ))
                if not errors:
                    verified_sha256 = source_sha256(staged_path)
            elif not saved:
                verification = pipeline.run(GateContext(
                    ir=ir, backend=adapter, project=staged, receipt=receipt,
                    baseline_drc_ids=baseline_ids, saved=False, drc_profile=full_drc,
                ))
                errors.append("Native save did not return boolean true")
            if verification is not None:
                if not verification.passed:
                    errors.append(f"Verification {verification.status}")
                missing = _REQUIRED_GATE_IDS.difference(item.gate_id for item in verification.results)
                if missing:
                    errors.append(f"Required verification gates missing: {', '.join(sorted(missing))}")

        phase = "Source verification"
        _check_source(source_root, initial_sha256)
        if not errors and plan.write_plan is None:
            status = "reuse_only" if plan.decisions and not plan.refusals else "refused"
        elif not errors and verification is not None and verification.passed and verified_sha256 is not None:
            phase = "Prepare delivery"
            target = _validate_delivery_target(source_root, out_project)
            _create_output_parents(target.parent, created_parents)
            scratch = Path(tempfile.mkdtemp(prefix=".boardbringup-delivery-", dir=target.parent))
            payload = scratch / staged_path.name
            if staged_path.is_dir():
                shutil.copytree(staged_path, payload, symlinks=True)
            else:
                shutil.copy2(staged_path, payload, follow_symlinks=False)
            payload_sha256 = source_sha256(payload)
            if payload_sha256 != verified_sha256:
                raise ValueError("Delivery payload SHA256 differs from the verified project")

            # Cleanup can detect source changes and must run before the commit point.
            cleanup_staged = cleanup
            cleanup = None
            _cleanup_staging(cleanup_staged, errors, warnings)
            if not errors:
                phase = "Commit delivery"
                _check_source(source_root, initial_sha256)
                if _validate_delivery_target(source_root, out_project) != target:
                    raise ValueError("Output target changed before delivery")
                payload.rename(target)
                status = "delivered"
                output_sha256 = payload_sha256
                # Publication has committed. A later read failure cannot undo it,
                # unless verification proves the published target diverges and rollback succeeds.
                try:
                    output_sha256 = source_sha256(target)
                except (OSError, ValueError) as error:
                    warnings.append(f"Could not recheck delivered output SHA256: {error}")
                else:
                    if output_sha256 != payload_sha256:
                        try:
                            if target.is_dir():
                                shutil.rmtree(target)
                            else:
                                target.unlink(missing_ok=True)
                        except OSError as rollback_error:
                            errors.append(
                                "Output SHA256 differs from the verified payload after delivery; "
                                f"rollback failed for {target}: {rollback_error}"
                            )
                        else:
                            output_sha256 = None
                            errors.append(
                                "Output SHA256 differs from the verified payload after delivery; rolled back target"
                            )
    except _ApprovalMismatch:
        pass
    except Exception as error:
        errors.append(f"{phase} failed: {type(error).__name__}: {error}")
    finally:
        if cleanup is not None:
            _cleanup_staging(cleanup, errors, warnings)
            if initial_sha256:
                try:
                    _check_source(source_root, initial_sha256)
                except (OSError, ValueError) as error:
                    warnings.append(f"Final source verification failed: {error}")
                    if not errors:
                        errors.append(str(error))
        if scratch is not None and target is not None:
            try:
                _remove_delivery_scratch(scratch, target.parent)
            except (OSError, ValueError) as error:
                warnings.append(f"Delivery scratch cleanup failed: {error}")
        if status != "delivered":
            for directory in reversed(created_parents):
                try:
                    directory.rmdir()
                except OSError as error:
                    warnings.append(f"Output parent cleanup failed for {directory}: {error}")

    if errors:
        status = "rejected"
    delivered = status == "delivered"
    return DftApplyResult(status=status, delivered=delivered, source_sha256=initial_sha256,
                          output_path=target if delivered else None, output_sha256=output_sha256,
                          plan=plan, receipt=receipt, verification=verification,
                          cleanup_warnings=tuple(warnings), errors=tuple(errors),
                          output_snapshot_id=reopened_ir.snapshot_id if delivered and receipt is not None else None,
                          approved_plan_hash=approval.canonical_plan_hash if delivered and approval is not None else None)
