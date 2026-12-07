"""Contract tests for the shared application layer introduced in batch A.

The tests drive the real approval binding, path grants, serial execution
coordinator and the service facade.  Native EDA work is replaced with the
in-memory backend from the verification-gate contract tests, so the planner,
transaction, gate pipeline and workbench writer still run unchanged.
"""

from __future__ import annotations

import io
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from boardbringup import cli
from boardbringup.application.contracts import ApplicationError, InspectionResult, JobSnapshot
from boardbringup.application.coordinator import ExecutionCoordinator, JobContext
from boardbringup.application.inspection import CleanupError
from boardbringup.application.paths import PathGrantStore
from boardbringup.application.services import BoardBringupService
from boardbringup.dft.planner import plan_dft
from boardbringup.dft.workflow import (
    PlanApproval,
    canonical_options_hash,
    canonical_plan_hash,
    create_plan_approval,
    run_dft_apply,
)
from boardbringup.eda.lceda_cli import source_sha256
from boardbringup.eda.offline import read_project
from boardbringup.ir.models import BoardSelector, CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.verification import build_default_gate_pipeline

from .test_verification_gates import GATE_IDS, FakeDftBackend, l3_board

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BOARD_A_MANIFEST = _REPO_ROOT / "examples" / "boards" / "BoardA_L3" / "BoardA_L3.eprj3"
_BOARD_A_NETS = ("VIN_5V", "3V3_LDO", "GND")
_TERMINAL_STATUSES = frozenset(
    {"delivered", "reuse_only", "refused", "completed", "failed", "cancelled"},
)


def _wait_for_event(event: threading.Event, *, message: str, timeout: float = 5.0) -> None:
    if not event.wait(timeout):
        raise AssertionError(message)


def _wait_for_job(
    coordinator: ExecutionCoordinator, job_id: str, *, timeout: float = 5.0,
) -> JobSnapshot:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = coordinator.get_job(job_id)
        if snapshot.status in _TERMINAL_STATUSES:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"Job {job_id} did not reach a terminal status within {timeout}s")


def _run_cli(arguments: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli.main(list(arguments))
    return code, stdout.getvalue(), stderr.getvalue()


class _OnlineInspectionBackend(FakeDftBackend):
    """In-memory backend that also advertises a discovered native executable."""

    def __init__(self, board: RawBoard) -> None:
        super().__init__(board)
        self.executable: str | None = "stub-lceda-pro"


class ApprovalBindingTest(unittest.TestCase):
    """The approval must be rebound to the live source and snapshot."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)

    def make_source(self, label: str) -> Path:
        source = self.root / label
        source.mkdir()
        (source / "board.eprj3").write_text('{"schematic": "approved-board"}', encoding="utf-8")
        return source

    def approval_for(
        self, source: Path, board: RawBoard, net_names: tuple[str, ...] = ("SIG",),
    ) -> PlanApproval:
        ir = normalize_raw_board(board)
        plan = plan_dft(ir, net_names=net_names)
        return create_plan_approval(
            source_sha256=source_sha256(source), plan=plan, pcb_uuid=ir.pcb_uuid,
            board_name=ir.board_name, net_names=net_names,
        )

    def delivery_options(self) -> dict[str, object]:
        return {
            "net_names": ("SIG",),
            "gate_pipeline": build_default_gate_pipeline(poll_attempts=2, poll_delay_s=0.0),
        }

    def test_source_changed_after_approval_is_rejected_before_any_backend_call(self) -> None:
        source = self.make_source("changed")
        approval = self.approval_for(source, l3_board())
        (source / "board.eprj3").write_text('{"schematic": "mutated"}', encoding="utf-8")
        backend = FakeDftBackend(l3_board())
        out = self.root / "deliveries" / "changed.eprj3"

        with mock.patch.object(backend, "open", wraps=backend.open) as open_spy, \
                mock.patch.object(backend, "apply", wraps=backend.apply) as apply_spy:
            result = run_dft_apply(
                source, out_project=out, backend=backend, approval=approval,
                **self.delivery_options(),
            )

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertIsNone(result.output_path)
        self.assertTrue(
            any(error.startswith("SOURCE_CHANGED:") for error in result.errors),
            result.errors,
        )
        self.assertEqual(open_spy.call_count, 0)
        self.assertEqual(apply_spy.call_count, 0)
        self.assertEqual(backend.opened_sessions, [])
        self.assertFalse(out.exists())
        self.assertFalse(out.parent.exists())
        self.assertEqual(
            [entry for entry in self.root.rglob("*") if entry.name.startswith(".boardbringup-")],
            [],
        )

    def test_changed_board_snapshot_is_a_stale_plan_and_never_applies(self) -> None:
        source = self.make_source("stale-snapshot")
        approval = self.approval_for(source, l3_board())
        changed_board = l3_board().model_copy(update={"pcb_uuid": "pcb-stale"})
        backend = FakeDftBackend(changed_board)
        out = self.root / "deliveries" / "stale-snapshot.eprj3"

        with mock.patch.object(backend, "open", wraps=backend.open) as open_spy, \
                mock.patch.object(backend, "apply", wraps=backend.apply) as apply_spy:
            result = run_dft_apply(
                source, out_project=out, backend=backend, approval=approval,
                **self.delivery_options(),
            )

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertTrue(
            any(error.startswith("STALE_PLAN:") for error in result.errors),
            result.errors,
        )
        self.assertEqual(open_spy.call_count, 1)
        self.assertEqual(backend.opened_sessions[0][1], True)
        self.assertEqual(apply_spy.call_count, 0)
        self.assertFalse(out.exists())
        self.assertFalse(out.parent.exists())

    def test_tampered_approval_fields_are_stale_plans_and_never_apply(self) -> None:
        source = self.make_source("tampered-approval")
        approval = self.approval_for(source, l3_board())
        tampered_fields: dict[str, dict[str, object]] = {
            "canonical_plan_hash": {"canonical_plan_hash": "0" * 64},
            "options_hash": {"options_hash": "0" * 64},
            "pcb_uuid": {"pcb_uuid": "pcb-other"},
            "board_name": {"board_name": "OtherBoard"},
        }
        for label, changes in tampered_fields.items():
            with self.subTest(field=label):
                backend = FakeDftBackend(l3_board())
                out = self.root / "deliveries" / f"{label}.eprj3"
                with mock.patch.object(backend, "apply", wraps=backend.apply) as apply_spy:
                    result = run_dft_apply(
                        source, out_project=out, backend=backend,
                        approval=approval.model_copy(update=changes),
                        **self.delivery_options(),
                    )

                self.assertEqual(result.status, "rejected")
                self.assertFalse(result.delivered)
                self.assertTrue(
                    any(error.startswith("STALE_PLAN:") for error in result.errors),
                    result.errors,
                )
                self.assertEqual(apply_spy.call_count, 0)
                self.assertFalse(out.exists())

    def test_matching_approval_delivers_the_verified_snapshot(self) -> None:
        source = self.make_source("delivered")
        before = source_sha256(source)
        approval = self.approval_for(source, l3_board())
        backend = FakeDftBackend(l3_board())
        out = self.root / "deliveries" / "delivered.eprj3"

        result = run_dft_apply(
            source, out_project=out, backend=backend, approval=approval,
            **self.delivery_options(),
        )

        self.assertEqual(result.status, "delivered")
        self.assertTrue(result.delivered)
        self.assertEqual(result.errors, ())
        self.assertIsNotNone(result.output_snapshot_id)
        self.assertNotEqual(result.output_snapshot_id, "")
        self.assertEqual(result.approved_plan_hash, approval.canonical_plan_hash)
        self.assertEqual(source_sha256(source), before)
        self.assertTrue(out.is_dir())
        self.assertIsNotNone(result.verification)
        if result.verification is None:
            self.fail("A delivered transaction must retain its verification report")
        self.assertTrue(result.verification.passed)
        self.assertEqual(
            tuple(gate.gate_id for gate in result.verification.results), GATE_IDS,
        )
        self.assertTrue(
            all(gate.status == "pass" and gate.complete for gate in result.verification.results),
            result.verification.results,
        )


class PathGrantStoreTest(unittest.TestCase):
    """Path grants must fail closed around links, escapes and stale bytes."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.store = PathGrantStore()
        self.source = self.root / "SourceProject"
        (self.source / "pcb").mkdir(parents=True)
        self.manifest = self.source / "SourceProject.eprj3"
        self.manifest.write_text('{"name": "SourceProject"}', encoding="utf-8")
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.project = self.store.register_project(self.manifest)
        self.workspace_grant = self.store.register_workspace(self.workspace)

    def test_register_project_rejects_a_link_in_the_path_chain(self) -> None:
        with mock.patch("boardbringup.application.paths._is_link", return_value=True):
            with self.assertRaises(ApplicationError) as caught:
                PathGrantStore().register_project(self.manifest)
        self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")
        self.assertIn("symlink", str(caught.exception).lower())

    def test_register_project_binds_grant_identity_to_source_and_selector(self) -> None:
        same_path = self.store.register_project(self.manifest)
        same_again = self.store.register_project(self.manifest)
        named = self.store.register_project(self.manifest, board_name="BoardA")
        named_uuid = self.store.register_project(
            self.manifest, board_name="BoardA", pcb_uuid="pcb-board-a",
        )
        other_uuid = self.store.register_project(
            self.manifest, board_name="BoardA", pcb_uuid="pcb-board-b",
        )

        other_source = self.root / "OtherProject"
        (other_source / "pcb").mkdir(parents=True)
        other_manifest = other_source / "OtherProject.eprj3"
        other_manifest.write_text('{"name": "OtherProject"}', encoding="utf-8")
        other_path = self.store.register_project(
            other_manifest, board_name="BoardA", pcb_uuid="pcb-board-a",
        )

        self.assertEqual(same_path.grant_id, same_again.grant_id)
        grant_ids = {
            same_path.grant_id,
            named.grant_id,
            named_uuid.grant_id,
            other_uuid.grant_id,
            other_path.grant_id,
        }
        self.assertEqual(len(grant_ids), 5)
        self.assertEqual(other_path.source_root, other_source.resolve())
        self.assertNotEqual(same_path.source_root, other_path.source_root)

    def test_register_workspace_rejects_a_link_anywhere_in_the_chain(self) -> None:
        temp_root = self.root.resolve()

        def is_link(candidate: Path) -> bool:
            return candidate == temp_root

        with mock.patch(
            "boardbringup.application.paths._is_link", side_effect=is_link,
        ):
            with self.assertRaises(ApplicationError) as caught:
                self.store.register_workspace(self.workspace)
        self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")
        self.assertIn(str(temp_root), str(caught.exception))

    def test_allocate_output_path_rejects_unsafe_segments(self) -> None:
        unsafe_names = ("..", "a..b", "../escape", "nested/name", "nested\\name", "/absolute")
        for name in unsafe_names:
            with self.subTest(name=name):
                with self.assertRaises(ApplicationError) as caught:
                    self.store.allocate_output_path(
                        self.workspace_grant.workspace_id, self.project.grant_id, name,
                    )
                self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")
                self.assertIn("single path segment", str(caught.exception))

    def test_allocate_output_path_rejects_windows_reserved_and_illegal_names(self) -> None:
        unsafe_names = (
            "bad<name>",
            "bad>name",
            "bad:name",
            'bad"name',
            "bad/name",
            "bad\\name",
            "bad|name",
            "bad?name",
            "bad*name",
            "CON",
            "con.txt",
            "aux.txt",
            "PRN.log",
            "NUL",
            "COM1",
            "LPT9.txt",
            "name.",
            "name ",
            "control\x01name",
            "delete\x7fname",
        )
        for name in unsafe_names:
            with self.subTest(name=name):
                with self.assertRaises(ApplicationError) as caught:
                    self.store.allocate_output_path(
                        self.workspace_grant.workspace_id, self.project.grant_id, name,
                    )
                self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")

    def test_allocate_output_path_refuses_any_target_inside_the_source(self) -> None:
        inside = self.source / "workspace_inside_source"
        inside.mkdir()
        grant = self.store.register_workspace(inside)
        with self.assertRaises(ApplicationError) as caught:
            self.store.allocate_output_path(
                grant.workspace_id, self.project.grant_id, "copy",
            )
        self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")
        self.assertIn("outside the source project", str(caught.exception))

    def test_allocate_output_path_never_overwrites_existing_files_or_directories(self) -> None:
        existing_file = self.workspace / "report.html"
        existing_file.write_text("keep this file", encoding="utf-8")
        existing_dir = self.workspace / "build"
        existing_dir.mkdir()
        sentinel = existing_dir / "keep.txt"
        sentinel.write_text("keep this directory", encoding="utf-8")

        first_file = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "report", suffix=".html",
        )
        second_file = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "report", suffix=".html",
        )
        first_dir = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "build",
        )
        second_dir = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "build",
        )
        fresh = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "fresh",
        )
        reused = self.store.allocate_output_path(
            self.workspace_grant.workspace_id, self.project.grant_id, "fresh",
        )

        self.assertEqual(first_file.name, "report_1.html")
        self.assertEqual(second_file.name, "report_2.html")
        self.assertNotEqual(first_file, second_file)
        self.assertEqual(first_dir.name, "build_1")
        self.assertEqual(second_dir.name, "build_2")
        self.assertNotEqual(first_dir, second_dir)
        self.assertEqual(fresh.name, "fresh")
        self.assertEqual(reused.name, "fresh_1")
        for allocated in (first_file, second_file, first_dir, second_dir, fresh, reused):
            self.assertEqual(allocated.parent, self.workspace.resolve())
            self.assertFalse(allocated.exists())
        self.assertEqual(existing_file.read_text(encoding="utf-8"), "keep this file")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep this directory")

    def test_verify_artifact_detects_tampered_bytes(self) -> None:
        artifact_path = self.workspace / "report.json"
        artifact_path.write_text('{"state": "verified"}', encoding="utf-8")
        record = self.store.register_artifact(
            kind="report_json", path=artifact_path, snapshot_id="snapshot-a",
            source_grant_id=self.project.grant_id,
        )

        self.assertEqual(self.store.verify_artifact(record.artifact_id).sha256, record.sha256)

        artifact_path.write_text('{"state": "tampered"}', encoding="utf-8")
        with self.assertRaises(ApplicationError) as caught:
            self.store.verify_artifact(record.artifact_id)
        self.assertEqual(caught.exception.code, "SOURCE_CHANGED")
        self.assertIn("SHA256", str(caught.exception))

    def test_register_artifact_requires_the_expected_digest(self) -> None:
        artifact_path = self.workspace / "delivery.json"
        artifact_path.write_text('{"state": "verified"}', encoding="utf-8")
        digest = source_sha256(artifact_path)

        with self.assertRaises(ApplicationError) as caught:
            self.store.register_artifact(
                kind="report_json", path=artifact_path, expected_sha256="0" * 64,
            )
        self.assertEqual(caught.exception.code, "VERIFICATION_INCOMPLETE")
        self.assertIn("SHA256", str(caught.exception))

        record = self.store.register_artifact(
            kind="report_json", path=artifact_path, expected_sha256=digest,
        )
        self.assertEqual(record.sha256, digest)

    def test_list_recent_projects_only_returns_explicitly_registered_grants(self) -> None:
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        (unrelated / "Other.eprj3").write_text('{"name": "Unrelated"}', encoding="utf-8")
        (self.root / "loose.eprj3").write_text('{"name": "Loose"}', encoding="utf-8")

        self.assertEqual(self.store.list_recent_projects(), (self.project,))

        second_source = self.root / "SecondProject"
        (second_source / "pcb").mkdir(parents=True)
        second_manifest = second_source / "SecondProject.eprj3"
        second_manifest.write_text('{"name": "SecondProject"}', encoding="utf-8")
        second = self.store.register_project(second_manifest)

        self.assertEqual(self.store.list_recent_projects(), (second, self.project))
        self.assertNotIn(
            unrelated.name,
            {grant.source_root.name for grant in self.store.list_recent_projects()},
        )


class ExecutionCoordinatorTest(unittest.TestCase):
    """The coordinator serializes EDA work and exposes cancellable jobs."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.coordinators: list[ExecutionCoordinator] = []

    def tearDown(self) -> None:
        for coordinator in self.coordinators:
            coordinator.shutdown(timeout=0.2)

    def new_coordinator(
        self, *, max_queue: int = 16, lock_path: Path | None = None,
        lock_timeout_s: float = 5.0,
    ) -> ExecutionCoordinator:
        coordinator = ExecutionCoordinator(
            max_queue=max_queue,
            lock_path=lock_path or self.root / f"eda-{len(self.coordinators)}.lock",
            lock_timeout_s=lock_timeout_s,
        )
        self.coordinators.append(coordinator)
        return coordinator

    def test_jobs_run_strictly_serial(self) -> None:
        coordinator = self.new_coordinator()
        guard = threading.Lock()
        state = {"active": 0, "max_active": 0}

        def task(index: int) -> Callable[[JobContext], dict[str, object]]:
            def run(context: JobContext) -> dict[str, object]:
                with guard:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                try:
                    time.sleep(0.02)
                    context.emit("step", f"task {index}")
                finally:
                    with guard:
                        state["active"] -= 1
                return {"index": index}
            return run

        snapshots = [
            coordinator.submit("serial", task(index), requires_eda=False)
            for index in range(4)
        ]
        for snapshot in snapshots:
            _wait_for_job(coordinator, snapshot.job_id)
            self.assertEqual(coordinator.get_job(snapshot.job_id).status, "completed")

        self.assertEqual(state["max_active"], 1)

    def test_idempotency_key_returns_the_same_completed_job(self) -> None:
        coordinator = self.new_coordinator()
        calls: list[str] = []

        def run(context: JobContext) -> dict[str, object]:
            calls.append(context.job_id)
            return {"value": "done"}

        first = coordinator.submit("idempotent", run, idempotency_key="same-key", requires_eda=False)
        _wait_for_job(coordinator, first.job_id)
        second = coordinator.submit("idempotent", run, idempotency_key="same-key", requires_eda=False)

        self.assertEqual(first.job_id, second.job_id)
        self.assertEqual(second.status, "completed")
        self.assertEqual(calls, [first.job_id])

    def test_running_cancellation_retains_delivered_result(self) -> None:
        coordinator = self.new_coordinator()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        delivered = {"artifact": {"path": "committed-copy"}}

        def commit(context: JobContext) -> dict[str, object]:
            started.set()
            release.wait(5.0)
            context.set_status("delivered")
            return delivered

        job = coordinator.submit("commit", commit, requires_eda=False)
        _wait_for_event(started, message="The commit task never started")
        self.assertEqual(coordinator.cancel(job.job_id).status, "cancelling")
        release.set()

        final = _wait_for_job(coordinator, job.job_id)
        self.assertEqual(final.status, "delivered")
        self.assertEqual(final.result, delivered)
        self.assertTrue(any("retaining the delivered result" in event.message for event in final.events))

    def test_terminal_status_and_result_are_published_atomically(self) -> None:
        coordinator = self.new_coordinator()
        delivered = {"artifact": {"path": "committed-copy"}}
        completed = {"value": "done"}
        violations: list[str] = []
        terminal_seen = threading.Event()

        def deliver(context: JobContext) -> dict[str, object]:
            context.set_status("delivered")
            time.sleep(0.05)
            return delivered

        def complete(context: JobContext) -> dict[str, object]:
            return completed

        job = coordinator.submit("atomic-delivery", deliver, requires_eda=False)

        def poll() -> None:
            while True:
                snapshot = coordinator.get_job(job.job_id)
                if snapshot.status in _TERMINAL_STATUSES:
                    if snapshot.result is None:
                        violations.append(snapshot.status)
                    terminal_seen.set()
                    return

        poller = threading.Thread(target=poll, name="atomic-status-poller")
        poller.start()
        final = _wait_for_job(coordinator, job.job_id)
        self.assertTrue(terminal_seen.wait(5.0), "The poller never observed the terminal state")
        poller.join(timeout=5.0)

        self.assertEqual(final.status, "delivered")
        self.assertEqual(final.result, delivered)
        self.assertFalse(poller.is_alive(), "The atomic status poller did not finish")
        self.assertEqual(violations, [])

        completed_job = coordinator.submit("atomic-completion", complete, requires_eda=False)
        completed_final = _wait_for_job(coordinator, completed_job.job_id)
        self.assertEqual(completed_final.status, "completed")
        self.assertEqual(completed_final.result, completed)

    def test_idempotency_key_rejects_different_request_scope(self) -> None:
        coordinator = self.new_coordinator()
        first = coordinator.submit(
            "first-kind", lambda context: {"value": "first"},
            idempotency_key="scoped-key", request_fingerprint="request-a", requires_eda=False,
        )
        with self.assertRaises(ApplicationError) as different_kind:
            coordinator.submit(
                "second-kind", lambda context: {"value": "second"},
                idempotency_key="scoped-key", request_fingerprint="request-a", requires_eda=False,
            )
        self.assertEqual(different_kind.exception.code, "INVALID_REQUEST")
        with self.assertRaises(ApplicationError) as different_fingerprint:
            coordinator.submit(
                "first-kind", lambda context: {"value": "other"},
                idempotency_key="scoped-key", request_fingerprint="request-b", requires_eda=False,
            )
        self.assertEqual(different_fingerprint.exception.code, "INVALID_REQUEST")
        self.assertEqual(_wait_for_job(coordinator, first.job_id).status, "completed")

    def test_full_queue_is_rejected_with_job_busy(self) -> None:
        coordinator = self.new_coordinator(max_queue=1)
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def blocker(context: JobContext) -> dict[str, object]:
            started.set()
            release.wait(5.0)
            return {"value": "released"}

        first = coordinator.submit("blocking", blocker, requires_eda=False)
        _wait_for_event(started, message="The blocking job never started")
        second = coordinator.submit(
            "queued", lambda context: {"value": "queued"}, requires_eda=False,
        )

        with self.assertRaises(ApplicationError) as caught:
            coordinator.submit(
                "overflow", lambda context: {"value": "overflow"}, requires_eda=False,
            )

        self.assertEqual(caught.exception.code, "JOB_BUSY")
        self.assertTrue(caught.exception.retryable)
        release.set()
        self.assertEqual(_wait_for_job(coordinator, first.job_id).status, "completed")
        self.assertEqual(_wait_for_job(coordinator, second.job_id).status, "completed")

    def test_get_job_returns_incremental_events(self) -> None:
        coordinator = self.new_coordinator()

        def run(context: JobContext) -> dict[str, object]:
            for index in range(3):
                context.emit("stage", f"message {index}")
            return {"value": True}

        snapshot = coordinator.submit("events", run, requires_eda=False)
        final = _wait_for_job(coordinator, snapshot.job_id)
        events = final.events
        self.assertEqual([event.seq for event in events], list(range(1, len(events) + 1)))
        self.assertGreaterEqual(len(events), 4)

        incremental = coordinator.get_job(snapshot.job_id, after_seq=2)
        self.assertEqual(
            [event.seq for event in incremental.events],
            [event.seq for event in events if event.seq > 2],
        )
        self.assertTrue(all(event.seq > 2 for event in incremental.events))
        self.assertEqual(coordinator.get_job(snapshot.job_id, after_seq=events[-1].seq).events, ())

        with self.assertRaises(ApplicationError) as caught:
            coordinator.get_job("job-does-not-exist")
        self.assertEqual(caught.exception.code, "JOB_NOT_FOUND")

    def test_cancelling_a_queued_job_prevents_execution(self) -> None:
        coordinator = self.new_coordinator()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        executed: list[str] = []

        def blocker(context: JobContext) -> dict[str, object]:
            started.set()
            release.wait(5.0)
            return {"value": "released"}

        def queued(context: JobContext) -> dict[str, object]:
            executed.append(context.job_id)
            return {"value": "ran"}

        first = coordinator.submit("blocking", blocker, requires_eda=False)
        _wait_for_event(started, message="The blocking job never started")
        second = coordinator.submit("queued", queued, requires_eda=False)

        cancelled = coordinator.cancel(second.job_id)
        self.assertEqual(cancelled.status, "cancelled")
        release.set()

        self.assertEqual(_wait_for_job(coordinator, first.job_id).status, "completed")
        self.assertEqual(_wait_for_job(coordinator, second.job_id).status, "cancelled")
        self.assertEqual(executed, [])

    def test_shared_lock_path_excludes_a_second_coordinator(self) -> None:
        lock_path = self.root / "shared-eda.lock"
        holder_coordinator = self.new_coordinator(lock_path=lock_path, lock_timeout_s=5.0)
        second_coordinator = self.new_coordinator(lock_path=lock_path, lock_timeout_s=0.2)
        holding, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        executed: list[str] = []

        def hold(context: JobContext) -> dict[str, object]:
            holding.set()
            release.wait(5.0)
            return {"value": "held"}

        def blocked(context: JobContext) -> dict[str, object]:
            executed.append(context.job_id)
            return {"value": "blocked"}

        first = holder_coordinator.submit("hold", hold, requires_eda=True)
        _wait_for_event(holding, message="The holding job never acquired the EDA lock")
        second = second_coordinator.submit("blocked", blocked, requires_eda=True)

        failed = _wait_for_job(second_coordinator, second.job_id)
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.error_code, "JOB_BUSY")
        self.assertEqual(executed, [])

        release.set()
        self.assertEqual(_wait_for_job(holder_coordinator, first.job_id).status, "completed")


class BoardBringupServiceTest(unittest.TestCase):
    """The service façade must keep the example board read-only end to end."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.coordinator = ExecutionCoordinator(
            max_queue=8, lock_path=self.root / "service.lock", lock_timeout_s=10.0,
        )
        self.addCleanup(self.coordinator.shutdown, 0.5)
        self.backend = _OnlineInspectionBackend(l3_board())
        self.service = BoardBringupService(
            grants=PathGrantStore(), coordinator=self.coordinator, backend=self.backend,
        )

    def test_example_board_flow_stays_offline_and_read_only(self) -> None:
        source_root = _BOARD_A_MANIFEST.parent
        before = source_sha256(source_root)
        project = self.service.register_project(_BOARD_A_MANIFEST)
        workspace = self.service.register_workspace(self.workspace)
        self.assertEqual(project.source_root.resolve(), source_root.resolve())
        self.assertEqual(project.source_sha256, before)

        offline = self.service.inspect_grant(project.grant_id, mode="offline")
        self.assertEqual(offline.source_sha256, before)
        self.assertEqual(offline.ir.source_kind, "offline_eprj3")

        with mock.patch.object(
            self.coordinator, "submit", wraps=self.coordinator.submit,
        ) as submit_spy:
            online = self.service.inspect_grant(project.grant_id, mode="auto")
        self.assertEqual(submit_spy.call_count, 1)
        self.assertEqual(submit_spy.call_args.args[0], "inspect")
        self.assertIs(submit_spy.call_args.kwargs["requires_eda"], True)
        self.assertEqual(online.ir.board_name, "ContractBoard")
        self.assertEqual(online.ir.source_kind, "online_cli")
        self.assertEqual(self.backend.opened_sessions, [("fake-session-1", False)])
        self.assertEqual(self.backend.closed_sessions, ["fake-session-1"])

        inspection, plan, approval = self.service.plan_dft_preview(
            project.grant_id, mode="offline", net_names=_BOARD_A_NETS,
        )
        self.assertEqual(approval.source_sha256, before)
        self.assertEqual(approval.snapshot_id, inspection.ir.snapshot_id)
        self.assertEqual(approval.canonical_plan_hash, canonical_plan_hash(plan))
        self.assertEqual(
            approval.options_hash,
            canonical_options_hash(
                net_names=_BOARD_A_NETS, allowed_levels=("L0", "L1", "L3", "L4"),
                side="top", prefer_reuse=True,
            ),
        )
        self.assertEqual(plan.completeness, "partial")
        self.assertIsNone(plan.write_plan)
        self.assertTrue(plan.refusals)
        self.assertEqual(
            {refusal.reason_code for refusal in plan.refusals}, {"PARTIAL_SNAPSHOT"},
        )

        state = self.service.diagnose(inspection.ir)
        artifact = self.service.export_workbench_artifact(
            grant_id=project.grant_id, workspace_id=workspace.workspace_id,
            output_name="board_a_workbench", ir=inspection.ir, state=state,
            dft_plan=plan,
        )

        self.assertEqual(artifact.kind, "workbench_html")
        self.assertEqual(artifact.path.name, "board_a_workbench.html")
        self.assertEqual(artifact.path.parent, self.workspace.resolve())
        self.assertEqual(artifact.source_grant_id, project.grant_id)
        self.assertEqual(artifact.snapshot_id, inspection.ir.snapshot_id)
        self.assertTrue(artifact.path.is_file())
        document = artifact.path.read_text(encoding="utf-8")
        self.assertIn("<svg", document)
        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)
        self.assertEqual(self.service.grants.verify_artifact(artifact.artifact_id), artifact)
        self.assertEqual(source_sha256(source_root), before)
        self.assertEqual(source_sha256(source_root), project.source_sha256)


    def test_queued_apply_cancellation_skips_run_dft_apply(self) -> None:
        project = self.service.register_project(_BOARD_A_MANIFEST)
        workspace = self.service.register_workspace(self.workspace)
        _, _, approval = self.service.plan_dft_preview(project.grant_id, mode="offline")
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def blocker(context: JobContext) -> dict[str, object]:
            started.set()
            release.wait(5.0)
            return {"value": "released"}

        blocking_job = self.coordinator.submit("blocker", blocker, requires_eda=False)
        _wait_for_event(started, message="The blocker never started")
        with mock.patch("boardbringup.application.services.run_dft_apply") as apply_spy:
            apply_job = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                approval=approval, output_name="cancel-before-write",
            )
            self.assertEqual(self.coordinator.cancel(apply_job.job_id).status, "cancelled")
            release.set()
            self.assertEqual(_wait_for_job(self.coordinator, blocking_job.job_id).status, "completed")
            self.assertEqual(_wait_for_job(self.coordinator, apply_job.job_id).status, "cancelled")
        apply_spy.assert_not_called()

    def test_apply_idempotency_fingerprint_includes_output_name(self) -> None:
        project = self.service.register_project(_BOARD_A_MANIFEST)
        workspace = self.service.register_workspace(self.workspace)
        _, _, approval = self.service.plan_dft_preview(project.grant_id, mode="offline")
        result = mock.Mock(status="refused", delivered=False, errors=())
        result.model_dump.return_value = {"status": "refused"}
        with mock.patch("boardbringup.application.services.run_dft_apply", return_value=result) as apply_spy:
            first = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                approval=approval, output_name="first-output", idempotency_key="apply-key",
            )
            self.assertEqual(_wait_for_job(self.coordinator, first.job_id).status, "refused")
            with self.assertRaises(ApplicationError) as caught:
                self.service.submit_dft_apply(
                    grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                    approval=approval, output_name="different-output", idempotency_key="apply-key",
                )
        self.assertEqual(caught.exception.code, "INVALID_REQUEST")
        self.assertEqual(apply_spy.call_count, 1)

    def test_single_file_source_keeps_its_extension_in_the_allocated_output(self) -> None:
        source = self.root / "single-file" / "board.eprj2"
        source.parent.mkdir()
        source.write_text('{"name": "single-file-board"}', encoding="utf-8")
        project = self.service.register_project(source)
        workspace = self.service.register_workspace(self.workspace)
        plan = plan_dft(normalize_raw_board(l3_board()))
        approval = create_plan_approval(
            source_sha256=project.source_sha256, plan=plan,
            pcb_uuid="pcb-contract", board_name="ContractBoard",
        )
        result = mock.Mock(status="refused", delivered=False, errors=())
        result.model_dump.return_value = {"status": "refused"}

        with mock.patch(
            "boardbringup.application.services.run_dft_apply", return_value=result,
        ) as apply_spy:
            job = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                approval=approval, output_name="single-file", idempotency_key="file-source-key",
            )
            completed = _wait_for_job(self.coordinator, job.job_id)

        self.assertEqual(completed.status, "refused")
        out_project = apply_spy.call_args.kwargs["out_project"]
        self.assertIsInstance(out_project, Path)
        if not isinstance(out_project, Path):
            self.fail("run_dft_apply did not receive an output path")
        self.assertEqual(out_project.suffix, ".eprj2")
        self.assertEqual(out_project.name, "single-file.eprj2")
        self.assertEqual(out_project.parent, self.workspace.resolve())

    def test_apply_idempotency_reuses_the_job_and_output_allocation(self) -> None:
        project = self.service.register_project(_BOARD_A_MANIFEST)
        workspace = self.service.register_workspace(self.workspace)
        _, _, approval = self.service.plan_dft_preview(project.grant_id, mode="offline")
        result = mock.Mock(status="refused", delivered=False, errors=())
        result.model_dump.return_value = {"status": "refused"}

        with mock.patch(
            "boardbringup.application.services.run_dft_apply", return_value=result,
        ) as apply_spy, mock.patch.object(
            self.service.grants, "allocate_output_path",
            wraps=self.service.grants.allocate_output_path,
        ) as allocate_spy:
            first = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                approval=approval, output_name="reused-output",
                idempotency_key="same-apply-key",
            )
            second = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=workspace.workspace_id,
                approval=approval, output_name="reused-output",
                idempotency_key="same-apply-key",
            )
            completed = _wait_for_job(self.coordinator, first.job_id)

        self.assertEqual(second.job_id, first.job_id)
        self.assertEqual(completed.status, "refused")
        self.assertEqual(allocate_spy.call_count, 1)
        self.assertEqual(apply_spy.call_count, 1)
        allocated = allocate_spy.call_args.args
        self.assertEqual(allocated[1], project.grant_id)
        self.assertEqual(allocated[2], "reused-output")

    def test_apply_retains_preview_board_selector_when_grant_has_no_board_binding(self) -> None:
        project = self.service.register_project(_BOARD_A_MANIFEST)
        target_selector = BoardSelector(board_name="TargetBoard", pcb_uuid="pcb-target")
        target_ir = normalize_raw_board(l3_board()).model_copy(update={
            "board_name": target_selector.board_name,
            "pcb_uuid": target_selector.pcb_uuid,
        })
        inspection = InspectionResult(
            ir=target_ir, source_path=project.source_path, source_root=project.source_root,
            source_sha256=project.source_sha256,
        )
        with mock.patch.object(self.service, "inspect_grant", return_value=inspection):
            _, _, approval = self.service.plan_dft_preview(
                project.grant_id, mode="offline", selector=target_selector,
            )

        self.assertEqual(approval.board_name, target_selector.board_name)
        self.assertEqual(approval.pcb_uuid, target_selector.pcb_uuid)
        result = mock.Mock(status="refused", delivered=False, errors=())
        result.model_dump.return_value = {"status": "refused"}
        with mock.patch(
            "boardbringup.application.services.run_dft_apply", return_value=result,
        ) as apply_spy:
            job = self.service.submit_dft_apply(
                grant_id=project.grant_id, workspace_id=self.service.register_workspace(
                    self.workspace,
                ).workspace_id,
                approval=approval, output_name="selected-board",
            )
            completed = _wait_for_job(self.service.coordinator, job.job_id)

        self.assertEqual(completed.status, "refused")
        self.assertEqual(apply_spy.call_args.kwargs["selector"], target_selector)
        with mock.patch("boardbringup.application.services.run_dft_apply") as apply_spy:
            with self.assertRaises(ApplicationError) as caught:
                self.service.submit_dft_apply(
                    grant_id=project.grant_id,
                    workspace_id=self.service.grants.register_workspace(self.workspace).workspace_id,
                    approval=approval, output_name="conflicting-board",
                    selector=BoardSelector(board_name="OtherBoard", pcb_uuid="pcb-other"),
                )
        self.assertEqual(caught.exception.code, "STALE_PLAN")
        apply_spy.assert_not_called()


class CliCompatibilityTest(unittest.TestCase):
    """The legacy inspection helpers and ``inspect`` command stay compatible."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.manifest = _BOARD_A_MANIFEST
        self.selector = BoardSelector()
        self.expected_snapshot_id = normalize_raw_board(
            read_project(self.manifest, self.selector),
        ).snapshot_id

    def test_inspect_command_keeps_working_offline(self) -> None:
        before = source_sha256(self.manifest.parent)
        out = self.root / "ir.json"
        code, stdout, stderr = _run_cli([
            "inspect", str(self.manifest), "--mode", "offline", "--json", "--out", str(out),
        ])

        self.assertEqual(code, 0, stderr)
        printed = CircuitIR.model_validate_json(stdout)
        self.assertEqual(printed.snapshot_id, self.expected_snapshot_id)
        written = CircuitIR.model_validate_json(out.read_text(encoding="utf-8"))
        self.assertEqual(written.snapshot_id, self.expected_snapshot_id)
        self.assertEqual(source_sha256(self.manifest.parent), before)

    def test_inspect_helper_uses_the_shared_inspector_and_rejects_unknown_modes(self) -> None:
        backend = mock.MagicMock()
        result = mock.MagicMock()
        result.ir = normalize_raw_board(l3_board())
        with mock.patch("boardbringup.cli.LcedaCliBackend", return_value=backend), \
                mock.patch("boardbringup.cli.inspect_project", return_value=result) as inspect:
            ir = cli._inspect(self.manifest, self.selector, "auto")

        self.assertIs(ir, result.ir)
        inspect.assert_called_once_with(
            self.manifest, self.selector, "auto", backend=backend,
        )
        with self.assertRaises(ValueError) as caught:
            cli._inspect(self.manifest, self.selector, "bogus")
        self.assertIn("Unknown inspection mode", str(caught.exception))

    def test_read_online_helper_delegates_to_the_shared_reader(self) -> None:
        raw = l3_board()
        backend = mock.MagicMock()
        with mock.patch("boardbringup.cli.read_online_project", return_value=raw) as read:
            result = cli._read_online(self.manifest, self.selector, backend)

        self.assertIs(result, raw)
        read.assert_called_once_with(self.manifest, self.selector, backend)

    def test_cleanup_error_alias_remains_the_shared_cleanup_error(self) -> None:
        self.assertIs(cli._CleanupError, CleanupError)
        self.assertTrue(issubclass(cli._CleanupError, RuntimeError))

        with mock.patch(
            "boardbringup.cli._inspect",
            side_effect=cli._CleanupError("staging cleanup failed"),
        ):
            code, _, stderr = _run_cli(["inspect", str(self.manifest), "--mode", "offline"])

        self.assertEqual(code, 1)
        self.assertIn("staging cleanup failed", stderr)

    def test_inspect_helper_still_reads_the_example_board_offline(self) -> None:
        ir = cli._inspect(self.manifest, self.selector, "offline")
        self.assertEqual(ir.snapshot_id, self.expected_snapshot_id)
        self.assertEqual(ir.source_kind, "offline_eprj3")

    def test_cancelling_queued_job_immediately_releases_idempotency_key(self) -> None:
        coordinator = ExecutionCoordinator(
            max_queue=8, lock_path=self.root / "cancel-idemp.lock", lock_timeout_s=5.0,
        )
        self.addCleanup(coordinator.shutdown, 0.5)
        gate = threading.Event()
        entered = threading.Event()

        def blocking_job(_ctx: JobContext) -> dict[str, str]:
            entered.set()
            gate.wait(timeout=5.0)
            return {"ok": "blocker"}

        blocker = coordinator.submit("dft_apply", blocking_job)
        self.assertTrue(entered.wait(timeout=2.0))

        queued = coordinator.submit(
            "dft_apply",
            lambda _ctx: {"ok": "first"},
            idempotency_key="reuse-after-cancel",
            request_fingerprint="fp-1",
        )
        self.assertEqual(queued.status, "queued")
        cancelled = coordinator.cancel(queued.job_id)
        self.assertEqual(cancelled.status, "cancelled")

        # While the blocker still holds the worker thread, resubmitting the same key must create a new job.
        requeued = coordinator.submit(
            "dft_apply",
            lambda _ctx: {"ok": "second"},
            idempotency_key="reuse-after-cancel",
            request_fingerprint="fp-1",
        )
        self.assertNotEqual(requeued.job_id, queued.job_id)
        gate.set()
        done_blocker = _wait_for_job(coordinator, blocker.job_id)
        done_requeued = _wait_for_job(coordinator, requeued.job_id)
        self.assertEqual(done_blocker.status, "completed")
        self.assertEqual(done_requeued.status, "completed")

    def test_register_artifact_rejects_paths_outside_authorized_workspace(self) -> None:
        store = PathGrantStore()
        workspace_dir = self.root / "ws-only"
        workspace_dir.mkdir()
        workspace = store.register_workspace(workspace_dir)
        outside = self.root / "outside.html"
        outside.write_text("<html></html>", encoding="utf-8")

        with self.assertRaises(ApplicationError) as caught:
            store.register_artifact(
                kind="workbench_html",
                path=outside,
                workspace_id=workspace.workspace_id,
            )
        self.assertEqual(caught.exception.code, "UNSAFE_OUTPUT_PATH")


if __name__ == "__main__":
    unittest.main()
