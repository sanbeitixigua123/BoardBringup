"""Contract tests for the fail-closed DFT verification gates and apply transaction.

The fixtures below model a complete, independently verifiable native transaction:
one planned TEST pad, one short branch and one silkscreen label written to an
in-memory board, then reopened, read back, re-checked for ratlines and DRC and
exported as a testpoint report.  Every gate is exercised with both the passing
evidence and a deliberately broken injection.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from boardbringup.dft.workflow import DftApplyResult, run_dft_apply
from boardbringup.eda.lceda_cli import source_sha256
from boardbringup.eda.ports import (
    BackendCapabilities, DrcProfile, DrcReport, DrcViolation, EDABackend, EditorSession,
    NetRef, RatlinePage, Readback, SilkscreenWrite, StagedProject, TestPointEntry,
    TestPointReport, ValidatedWritePlan, WriteReceipt,
)
from boardbringup.ir.models import (
    CircuitIR, IrPad, IrTestPoint, IrTrack, RawBoard, RawNet, RawPad, RawPour, RawRatline,
    RawTestPoint, RawTrack,
)
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.verification import (
    DetailedDrcGate, ExplicitSaveGate, GateContext, GatePipeline, GateResult, GateStatus,
    RatlineZeroGate, ReopenReadbackGate, TestPointExportGate, build_default_gate_pipeline,
    drc_violation_key,
)

GATE_IDS = ("explicit_save", "reopen_readback", "ratline_zero", "detailed_drc", "testpoint_export")
TOLERANCE_MIL = 0.11
_OUTLINE_CORNERS: tuple[tuple[float, float], ...] = (
    (0.0, 0.0), (1000.0, 0.0), (1000.0, 800.0), (0.0, 800.0),
)


def outline_records() -> tuple[dict[str, object], ...]:
    """A closed rectangular board outline accepted by the geometry index."""

    corners = _OUTLINE_CORNERS
    return tuple(
        {
            "layer": "BoardOutline", "kind": "line",
            "start": [start[0], start[1]], "end": [end[0], end[1]],
        }
        for start, end in zip(corners, corners[1:] + corners[:1], strict=True)
    )


def l3_board() -> RawBoard:
    """A clean single-net board whose top track accepts a direct L3 test pad."""

    return RawBoard(
        board_name="ContractBoard", source_kind="online_cli", completeness="full",
        pcb_uuid="pcb-contract", unit="mil",
        nets=(RawNet(name="SIG", id="net-sig", pad_ids=("P1", "P2")),),
        tracks=(RawTrack(id="T1", net="SIG", layer="TopLayer",
                         start=(100.0, 400.0), end=(500.0, 400.0), width=10.0),),
        opaque_records=outline_records(),
    )


def l4_board() -> RawBoard:
    """A congested net that only a bounded L4 short branch plus silkscreen can probe."""

    obstacles = tuple(
        RawPad(id=f"OB{index}", net="OTHER", layer="TopLayer",
               x=centre[0], y=centre[1], width=30.0, height=30.0)
        for index, centre in enumerate(
            ((140.0, 380.0), (340.0, 380.0), (460.0, 380.0)), start=1,
        )
    )
    return RawBoard(
        board_name="ContractBoard", source_kind="online_cli", completeness="full",
        pcb_uuid="pcb-contract", unit="mil",
        nets=(RawNet(name="SIG", id="net-sig", pad_ids=("P1", "P2")),),
        pads=obstacles,
        tracks=(RawTrack(id="T1", net="SIG", layer="TopLayer",
                         start=(100.0, 400.0), end=(500.0, 400.0), width=10.0),),
        opaque_records=outline_records(),
    )


def reuse_board() -> RawBoard:
    """A board that already owns a native TEST pad, so V1 only reuses it."""

    return RawBoard(
        board_name="ContractBoard", source_kind="online_cli", completeness="full",
        pcb_uuid="pcb-contract", unit="mil",
        nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P0", "P1")),),
        pads=(RawPad(id="P0", net="GND", layer="TopLayer", x=100.0, y=400.0,
                     width=40.0, height=40.0, pad_type="TEST"),),
        testpoints=(RawTestPoint(id="TP0", pad_id="P0", net="GND", layer="TopLayer",
                                 x=100.0, y=400.0, pad_type="TEST"),),
        tracks=(RawTrack(id="T1", net="GND", layer="TopLayer",
                         start=(100.0, 400.0), end=(500.0, 400.0), width=10.0),),
        opaque_records=outline_records(),
    )


def refused_board() -> RawBoard:
    """A net fully covered by a pour, so no write can be safely placed."""

    return RawBoard(
        board_name="ContractBoard", source_kind="online_cli", completeness="full",
        pcb_uuid="pcb-contract", unit="mil",
        nets=(RawNet(name="SIG", id="net-sig", pad_ids=("P1", "P2")),),
        tracks=(RawTrack(id="T1", net="SIG", layer="TopLayer",
                         start=(100.0, 400.0), end=(500.0, 400.0), width=10.0),),
        pours=(RawPour(id="PO1", net="SIG", layer="TopLayer",
                       bounding_box=(0.0, 0.0, 1000.0, 800.0), clearance=0.0),),
        opaque_records=outline_records(),
    )


def make_receipt(ir: CircuitIR) -> WriteReceipt:
    """A receipt whose primitives must survive an independent reopen."""

    point = IrTestPoint(
        id="dft-tp-contract", pad_id="dft-pad-contract", net="SIG", layer="TopLayer",
        x=100.0, y=400.0, pad_type="TEST",
    )
    track = IrTrack(
        id="dft-stub-contract", net="SIG", layer="TopLayer",
        start=(100.0, 400.0), end=(100.0, 465.0), width=10.0,
    )
    silk = SilkscreenWrite(
        id="dft-silk-contract", text="TP1", layer="TopSilkscreen",
        x=100.0, y=550.0, height=40.0,
    )
    return WriteReceipt(
        plan_id="dft-contract", snapshot_id=ir.snapshot_id,
        created_ids=(point.pad_id, track.id, silk.id),
        testpoints=(point,), tracks=(track,), silkscreen=(silk,),
        evidence_ids=(f"{ir.snapshot_id}:tracks:T1",),
    )


def complete_drc() -> DrcReport:
    return DrcReport(status="COMPLETE", checked_rule_ids=("Clearance",))


def violation(identifier: str, rule: str, message: str, *objects: str) -> DrcViolation:
    return DrcViolation(id=identifier, rule_id=rule, message=message, object_ids=objects)


class FakeDftBackend:
    """In-memory ``EDABackend`` double; every fault is injected explicitly."""

    def __init__(
        self, board: RawBoard, *, receipt: WriteReceipt | None = None,
        drc_reports: Sequence[DrcReport] | None = None, save_result: bool = True,
        ratlines: Sequence[RawRatline] = (), pagination_incomplete: bool = False,
        stalled_cursor: bool = False, foreign_net: bool = False,
        ratline_page_error: str | None = None,
        readback_complete: bool = True, readback_errors: tuple[str, ...] = (),
        readback_shift: float | None = None, readback_missing: tuple[str, ...] = (),
        readback_pad_type: str | None = None,
        export_drop_count: int = 0, export_duplicate: bool = False,
        export_complete: bool = True, export_errors: tuple[str, ...] = (),
        tamper_path: Path | None = None, tamper_stage: str | None = None,
    ) -> None:
        self._committed = board
        self._working = board
        self.receipt = receipt
        self._drc_reports = tuple(drc_reports) if drc_reports is not None else (complete_drc(),)
        self._drc_index = 0
        self._save_result = save_result
        self._ratlines = tuple(ratlines)
        self._pagination_incomplete = pagination_incomplete
        self._stalled_cursor = stalled_cursor
        self._foreign_net = foreign_net
        self._ratline_page_error = ratline_page_error
        self._readback_complete = readback_complete
        self._readback_errors = readback_errors
        self._readback_shift = readback_shift
        self._readback_missing = frozenset(readback_missing)
        self._readback_pad_type = readback_pad_type
        self._export_drop_count = export_drop_count
        self._export_duplicate = export_duplicate
        self._export_complete = export_complete
        self._export_errors = export_errors
        self._tamper_path = tamper_path
        self._tamper_stage = tamper_stage
        self.opened_sessions: list[tuple[str, bool]] = []
        self.closed_sessions: list[str] = []
        self.ratline_calls: list[tuple[str, str | None]] = []

    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            read=True, write_testpoints=True, write_short_branches=True, write_silkscreen=True,
            save=True, persistent_readback=True, paginated_ratlines=True, detailed_drc=True,
            export_testpoints=True,
        )

    def _tamper(self, stage: str) -> None:
        if self._tamper_path is None or self._tamper_stage != stage:
            return
        with self._tamper_path.open("ab") as stream:
            stream.write(b"tampered")

    def open(self, project: StagedProject, *, writable: bool = False) -> EditorSession:
        session = EditorSession(
            session_id=f"fake-session-{len(self.opened_sessions) + 1}",
            project=project, writable=writable,
        )
        self.opened_sessions.append((session.session_id, writable))
        return session

    def read_board(self, session: EditorSession) -> RawBoard:
        return self._committed

    def apply(self, session: EditorSession, plan: ValidatedWritePlan) -> WriteReceipt:
        if not session.writable:
            raise AssertionError("The fake backend must only write to a writable session")
        self._tamper("apply")
        receipt = WriteReceipt(
            plan_id=plan.plan_id, snapshot_id=plan.snapshot_id,
            created_ids=tuple(
                [point.pad_id for point in plan.testpoints]
                + [track.id for track in plan.tracks]
                + [silk.id for silk in plan.silkscreen]
            ),
            testpoints=plan.testpoints, tracks=plan.tracks, silkscreen=plan.silkscreen,
            evidence_ids=plan.evidence_ids,
        )
        self.receipt = receipt
        payload = self._committed.model_dump()
        payload["testpoints"] = (
            *self._committed.testpoints,
            *(RawTestPoint.model_validate(point.model_dump()) for point in plan.testpoints),
        )
        payload["pads"] = (
            *self._committed.pads,
            *(
                RawPad(id=point.pad_id, net=point.net, layer=point.layer, x=point.x, y=point.y,
                       width=40.0, height=40.0, pad_type="TEST")
                for point in plan.testpoints
            ),
        )
        payload["tracks"] = (
            *self._committed.tracks,
            *(RawTrack.model_validate(track.model_dump()) for track in plan.tracks),
        )
        self._working = RawBoard.model_validate(payload)
        return receipt

    def save(self, session: EditorSession) -> bool:
        if not session.writable:
            raise AssertionError("The fake backend must only save a writable session")
        self._tamper("save")
        if not self._save_result:
            return False
        self._committed = self._working
        return True

    def close_destroy(self, session: EditorSession) -> None:
        self.closed_sessions.append(session.session_id)

    def abort(self, session: EditorSession) -> None:
        self.closed_sessions.append(session.session_id)

    def readback(self, session: EditorSession, receipt: WriteReceipt) -> Readback:
        self._tamper("readback")
        if not self._readback_complete:
            return Readback(
                snapshot_id=receipt.snapshot_id, complete=False,
                errors=self._readback_errors or ("Native receipt readback was incomplete",),
            )
        testpoints: list[IrTestPoint] = []
        missing: list[str] = []
        for point in receipt.testpoints:
            if point.id in self._readback_missing or point.pad_id in self._readback_missing:
                missing.append(point.pad_id)
                continue
            update: dict[str, object] = {}
            if self._readback_shift is not None:
                update.update({"x": point.x + self._readback_shift,
                               "y": point.y + self._readback_shift})
            if self._readback_pad_type is not None:
                update["pad_type"] = self._readback_pad_type
            testpoints.append(point.model_copy(update=update))
        return Readback(
            snapshot_id=receipt.snapshot_id, testpoints=tuple(testpoints),
            tracks=receipt.tracks, silkscreen=receipt.silkscreen,
            complete=True, missing_ids=tuple(missing), errors=self._readback_errors,
        )

    def ratline_page(
        self, session: EditorSession, net: NetRef, cursor: str | None,
    ) -> RatlinePage:
        self.ratline_calls.append((net.name, cursor))
        if self._ratline_page_error is not None:
            return RatlinePage(net=net, complete=False, errors=(self._ratline_page_error,))
        if self._foreign_net:
            return RatlinePage(
                net=net, complete=True,
                ratlines=(RawRatline(id="R-foreign", net="OTHER",
                                     start=(0.0, 0.0), end=(1.0, 1.0)),),
            )
        items = tuple(item for item in self._ratlines if item.net == net.name)
        if cursor is None:
            if self._pagination_incomplete:
                return RatlinePage(net=net, complete=False, next_cursor="page-1")
            return RatlinePage(net=net, ratlines=items[:1], complete=False, next_cursor="page-1")
        if self._stalled_cursor:
            return RatlinePage(net=net, complete=False, next_cursor="page-1")
        if self._pagination_incomplete:
            return RatlinePage(net=net, ratlines=(), complete=False, next_cursor=None)
        return RatlinePage(net=net, ratlines=items[1:], complete=True, next_cursor=None)

    def detailed_drc(self, session: EditorSession, profile: DrcProfile) -> DrcReport:
        report = self._drc_reports[min(self._drc_index, len(self._drc_reports) - 1)]
        self._drc_index += 1
        return report

    def export_testpoints(self, session: EditorSession) -> TestPointReport:
        if not self._export_complete or self._export_errors:
            return TestPointReport(
                complete=self._export_complete,
                errors=self._export_errors or ("Testpoint export was incomplete",),
            )
        source = self.receipt.testpoints if self.receipt is not None else tuple()
        entries = [
            TestPointEntry(pad_id=point.pad_id, net=point.net, layer=point.layer,
                           x=point.x, y=point.y)
            for point in source
        ]
        if self._export_drop_count:
            entries = entries[self._export_drop_count:]
        if self._export_duplicate and entries:
            entries = [entries[0], *entries]
        return TestPointReport(entries=tuple(entries), complete=True)


class StubVerificationGate:
    """A caller-supplied gate that reports a fixed status and records its calls."""

    def __init__(self, gate_id: str, *, status: GateStatus = "pass", message: str = "") -> None:
        self._gate_id = gate_id
        self._status = status
        self._message = message
        self.calls: list[GateContext] = []

    @property
    def gate_id(self) -> str:
        return self._gate_id

    def run(self, context: GateContext) -> GateResult:
        self.calls.append(context)
        return GateResult(gate_id=self._gate_id, status=self._status, message=self._message)


class RecordingDrcBackend(FakeDftBackend):
    """Backend double that records every native DRC profile it is asked to run."""

    def __init__(self, board: RawBoard) -> None:
        super().__init__(board)
        self.drc_profiles: list[DrcProfile] = []

    def detailed_drc(self, session: EditorSession, profile: DrcProfile) -> DrcReport:
        self.drc_profiles.append(profile)
        return super().detailed_drc(session, profile)


class ReopenedUuidBackend(FakeDftBackend):
    """Backend double whose non-writable reopen session observes another PCB UUID."""

    def __init__(self, board: RawBoard, *, reopened_pcb_uuid: str) -> None:
        super().__init__(board)
        self._reopened_pcb_uuid = reopened_pcb_uuid

    def read_board(self, session: EditorSession) -> RawBoard:
        board = super().read_board(session)
        if session.writable:
            return board
        return board.model_copy(update={"pcb_uuid": self._reopened_pcb_uuid})


class PadDiameterReadbackBackend(FakeDftBackend):
    """Backend double whose reopened pads carry an explicitly sized diameter."""

    def __init__(self, board: RawBoard, *, pad_width_mil: float, pad_height_mil: float) -> None:
        super().__init__(board)
        self._pad_width_mil = pad_width_mil
        self._pad_height_mil = pad_height_mil

    def readback(self, session: EditorSession, receipt: WriteReceipt) -> Readback:
        readback = super().readback(session, receipt)
        pads = tuple(
            IrPad(
                id=point.pad_id, net=point.net, layer=point.layer, x=point.x, y=point.y,
                width=self._pad_width_mil, height=self._pad_height_mil, pad_type=point.pad_type,
            )
            for point in receipt.testpoints
        )
        return readback.model_copy(update={"pads": pads})


def staged_project(root: Path) -> StagedProject:
    return StagedProject(
        source_path=root / "source.eprj3",
        staged_path=root / "staged" / "copy.eprj3",
        source_sha256="0" * 64,
    )


class GateFixture(unittest.TestCase):
    """Shared snapshot, receipt and session for direct gate checks."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.board = l3_board()
        self.ir = normalize_raw_board(self.board)
        self.project = staged_project(self.root)
        self.session = EditorSession(session_id="contract-session", project=self.project)
        self.receipt = make_receipt(self.ir)

    def context(self, **overrides: object) -> GateContext:
        values: dict[str, object] = {
            "ir": self.ir, "backend": None, "project": self.project,
            "session": self.session, "receipt": self.receipt,
            "baseline_drc_ids": (), "saved": True, "reopened_from_disk": True,
            "reopened_ir": self.ir, "drc_profile": DrcProfile(),
        }
        values.update(overrides)
        return GateContext.model_validate(values)


class ExplicitSaveGateTest(GateFixture):
    def test_missing_receipt_is_a_contract_error(self) -> None:
        result = ExplicitSaveGate().run(self.context(receipt=None))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("receipt", result.message)

    def test_boolean_false_save_fails(self) -> None:
        result = ExplicitSaveGate().run(self.context(saved=False))
        self.assertEqual(result.status, "fail")
        self.assertIn("boolean true", result.message)

    def test_truthy_non_boolean_save_is_rejected(self) -> None:
        for value in ("true", 1):
            with self.subTest(value=value):
                context = GateContext.model_construct(
                    ir=self.ir, receipt=self.receipt, saved=value,
                )
                result = ExplicitSaveGate().run(context)
                self.assertEqual(result.status, "fail")
                self.assertIn("boolean true", result.message)

    def test_boolean_true_with_receipt_passes(self) -> None:
        self.assertEqual(ExplicitSaveGate().run(self.context()).status, "pass")


class ReopenReadbackGateTest(GateFixture):
    def test_missing_reopen_session_is_an_error(self) -> None:
        result = ReopenReadbackGate().run(self.context(reopened_from_disk=False))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)

    def test_incomplete_readback_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, readback_complete=False)
        result = ReopenReadbackGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)

    def test_readback_errors_with_a_complete_flag_fail(self) -> None:
        backend = FakeDftBackend(self.board, readback_errors=("unexpected pad identity",))
        result = ReopenReadbackGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("unexpected pad identity", result.message)

    def test_missing_primitive_identity_fails(self) -> None:
        backend = FakeDftBackend(self.board, readback_missing=("dft-pad-contract",))
        result = ReopenReadbackGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("does not match", result.message)

    def test_non_test_pad_type_fails(self) -> None:
        backend = FakeDftBackend(self.board, readback_pad_type="SMD")
        result = ReopenReadbackGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("does not match", result.message)

    def test_coordinate_drift_beyond_tolerance_fails(self) -> None:
        backend = FakeDftBackend(self.board, readback_shift=TOLERANCE_MIL + 0.1)
        result = ReopenReadbackGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("does not match", result.message)

    def test_coordinate_within_tolerance_and_exact_evidence_passes(self) -> None:
        backend = FakeDftBackend(self.board, readback_shift=TOLERANCE_MIL / 2)
        self.assertEqual(ReopenReadbackGate().run(self.context(backend=backend)).status, "pass")

    def test_pad_diameter_drift_beyond_tolerance_fails(self) -> None:
        expected = self.receipt.pad_diameter_mil
        drift = TOLERANCE_MIL + 0.01
        cases = {
            "width": (expected + drift, expected),
            "height": (expected, expected + drift),
        }
        for label, (width, height) in cases.items():
            with self.subTest(axis=label):
                backend = PadDiameterReadbackBackend(
                    self.board, pad_width_mil=width, pad_height_mil=height,
                )
                result = ReopenReadbackGate().run(self.context(backend=backend))
                self.assertEqual(result.status, "fail")
                self.assertIn("does not match", result.message)

    def test_pad_diameter_within_tolerance_passes(self) -> None:
        expected = self.receipt.pad_diameter_mil
        offset = TOLERANCE_MIL / 2
        backend = PadDiameterReadbackBackend(
            self.board, pad_width_mil=expected + offset, pad_height_mil=expected - offset,
        )
        self.assertEqual(ReopenReadbackGate().run(self.context(backend=backend)).status, "pass")


class RatlineZeroGateTest(GateFixture):
    def gate(self) -> RatlineZeroGate:
        return RatlineZeroGate(poll_attempts=2, poll_delay_s=0.0)

    def test_zero_ratlines_across_more_than_one_page_passes(self) -> None:
        backend = FakeDftBackend(self.board)
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "pass")
        self.assertEqual(len(backend.ratline_calls), 2)
        self.assertEqual([cursor for _, cursor in backend.ratline_calls], [None, "page-1"])

    def test_residual_ratline_fails_after_every_poll(self) -> None:
        backend = FakeDftBackend(self.board, ratlines=(
            RawRatline(id="R1", net="SIG", start=(100.0, 400.0), end=(500.0, 400.0)),
        ))
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("SIG (1)", result.message)
        # Two polling attempts, each counting a two-page pagination.
        self.assertEqual(len(backend.ratline_calls), 4)

    def test_incomplete_pagination_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, pagination_incomplete=True)
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("did not advance", result.message)

    def test_stalled_cursor_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, stalled_cursor=True)
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("did not advance", result.message)

    def test_foreign_net_page_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, foreign_net=True)
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("foreign", result.message)

    def test_page_error_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, ratline_page_error="read timeout")
        result = self.gate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("read timeout", result.message)

    def test_affected_net_missing_on_reopen_fails(self) -> None:
        reopened = normalize_raw_board(l3_board().model_copy(
            update={"nets": (RawNet(name="OTHER", id="net-other"),), "tracks": ()},
        ))
        result = self.gate().run(self.context(
            backend=FakeDftBackend(self.board), reopened_ir=reopened,
        ))
        self.assertEqual(result.status, "fail")
        self.assertIn("missing on reopen", result.message)


class DetailedDrcGateTest(GateFixture):
    def test_complete_report_matching_the_baseline_multiset_passes(self) -> None:
        keyed = violation("native-drc:keyed:0", "Clearance", "track to pad", "T1", "P1")
        by_id = violation("native-drc:plain:0", "Silk", "silk over pad", "S1")
        baseline = (drc_violation_key(keyed), by_id.id)
        report = DrcReport(status="COMPLETE", violations=(keyed, by_id))
        backend = FakeDftBackend(self.board, drc_reports=[report])
        result = DetailedDrcGate().run(self.context(backend=backend, baseline_drc_ids=baseline))
        self.assertEqual(result.status, "pass")
        self.assertIn(drc_violation_key(keyed), baseline)
        self.assertIn(by_id.id, baseline)

    def test_incomplete_result_is_an_error(self) -> None:
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="INCOMPLETE_RESULT", errors=("aborted",))],
        )
        result = DetailedDrcGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("INCOMPLETE_RESULT", result.message)

    def test_rule_error_is_an_error(self) -> None:
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="RULE_ERROR", errors=("rule crashed",))],
        )
        result = DetailedDrcGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("RULE_ERROR", result.message)

    def test_new_violation_fails(self) -> None:
        known = violation("native-drc:known:0", "Clearance", "track to pad", "T1", "P1")
        fresh = violation("native-drc:fresh:0", "Clearance", "new clearance", "T2", "P2")
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="COMPLETE", violations=(known, fresh))],
        )
        result = DetailedDrcGate().run(
            self.context(backend=backend, baseline_drc_ids=(drc_violation_key(known),)),
        )
        self.assertEqual(result.status, "fail")
        self.assertIn(fresh.id, result.message)

    def test_multiset_increase_of_an_existing_rule_fails(self) -> None:
        known = violation("native-drc:known:0", "Clearance", "track to pad", "T1", "P1")
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="COMPLETE", violations=(known, known))],
        )
        result = DetailedDrcGate().run(
            self.context(backend=backend, baseline_drc_ids=(drc_violation_key(known),)),
        )
        self.assertEqual(result.status, "fail")
        self.assertIn(known.id, result.message)

    def test_severity_escalation_fails_even_with_an_otherwise_equal_violation(self) -> None:
        warning = DrcViolation(
            id="native-drc:severity:0", rule_id="Clearance", message="track to pad",
            object_ids=("T1", "P1"), net_names=("SIG",), severity="warning",
        )
        escalated = warning.model_copy(update={"severity": "error"})
        self.assertNotEqual(drc_violation_key(warning), drc_violation_key(escalated))
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="COMPLETE", violations=(escalated,))],
        )
        result = DetailedDrcGate().run(
            self.context(backend=backend, baseline_drc_ids=(drc_violation_key(warning),)),
        )
        self.assertEqual(result.status, "fail")
        self.assertIn(escalated.id, result.message)

    def test_changed_net_names_fail_even_with_an_otherwise_equal_violation(self) -> None:
        baseline = DrcViolation(
            id="native-drc:net:0", rule_id="Clearance", message="track to pad",
            object_ids=("T1", "P1"), net_names=("SIG",), severity="error",
        )
        shifted = baseline.model_copy(update={"net_names": ("OTHER",)})
        self.assertNotEqual(drc_violation_key(baseline), drc_violation_key(shifted))
        backend = FakeDftBackend(
            self.board, drc_reports=[DrcReport(status="COMPLETE", violations=(shifted,))],
        )
        result = DetailedDrcGate().run(
            self.context(backend=backend, baseline_drc_ids=(drc_violation_key(baseline),)),
        )
        self.assertEqual(result.status, "fail")
        self.assertIn(shifted.id, result.message)


class TestPointExportGateTest(GateFixture):
    def test_complete_matching_export_passes(self) -> None:
        backend = FakeDftBackend(self.board, receipt=self.receipt)
        result = TestPointExportGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "pass")

    def test_incomplete_export_is_an_error(self) -> None:
        backend = FakeDftBackend(self.board, receipt=self.receipt, export_complete=False)
        result = TestPointExportGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)

    def test_export_errors_are_an_error(self) -> None:
        backend = FakeDftBackend(
            self.board, receipt=self.receipt, export_errors=("csv writer failed",),
        )
        result = TestPointExportGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "error")
        self.assertFalse(result.complete)
        self.assertIn("csv writer failed", result.message)

    def test_missing_receipt_testpoint_fails(self) -> None:
        backend = FakeDftBackend(self.board, receipt=self.receipt, export_drop_count=1)
        result = TestPointExportGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn(self.receipt.testpoints[0].pad_id, result.message)

    def test_duplicate_pad_id_fails(self) -> None:
        backend = FakeDftBackend(self.board, receipt=self.receipt, export_duplicate=True)
        result = TestPointExportGate().run(self.context(backend=backend))
        self.assertEqual(result.status, "fail")
        self.assertIn("duplicate", result.message)

    def test_net_or_layer_mismatch_fails(self) -> None:
        point = self.receipt.testpoints[0]
        for net, layer in (("OTHER", point.layer), (point.net, "BottomLayer")):
            with self.subTest(net=net, layer=layer):
                backend = FakeDftBackend(self.board, receipt=self.receipt)
                backend.receipt = WriteReceipt.model_validate({
                    **self.receipt.model_dump(),
                    "testpoints": ({**point.model_dump(), "net": net, "layer": layer},),
                })
                result = TestPointExportGate().run(self.context(backend=backend))
                self.assertEqual(result.status, "fail")
                self.assertIn(point.pad_id, result.message)


class DefaultGatePipelineTest(GateFixture):
    def test_all_five_gates_pass_with_matching_evidence(self) -> None:
        keyed = violation("native-drc:keyed:0", "Clearance", "track to pad", "T1", "P1")
        by_id = violation("native-drc:plain:0", "Silk", "silk over pad", "S1")
        drc = DrcReport(status="COMPLETE", violations=(keyed, by_id))
        backend = FakeDftBackend(self.board, receipt=self.receipt, drc_reports=[drc])
        pipeline = build_default_gate_pipeline(poll_attempts=2, poll_delay_s=0.0)

        report = pipeline.run(self.context(
            backend=backend,
            baseline_drc_ids=(drc_violation_key(keyed), by_id.id),
        ))

        self.assertEqual(tuple(result.gate_id for result in report.results), GATE_IDS)
        self.assertTrue(all(result.status == "pass" for result in report.results))
        self.assertTrue(all(result.complete for result in report.results))
        self.assertEqual(report.status, "pass")
        self.assertTrue(report.passed)
        self.assertEqual(report.snapshot_id, self.ir.snapshot_id)
        self.assertIsInstance(backend, EDABackend)


class DftApplyTransactionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self._source_count = 0

    def new_source(self) -> Path:
        self._source_count += 1
        source = self.root / f"source_project_{self._source_count}"
        source.mkdir()
        (source / "board.eprj3").write_text('{"schematic": "contract-board"}', encoding="utf-8")
        return source

    def output_path(self, label: str = "copy.eprj3") -> Path:
        return self.root / "delivery" / label

    def apply(
        self, board: RawBoard, source: Path, out: Path, *,
        net_names: Sequence[str] = ("SIG",), **backend_options: object,
    ) -> DftApplyResult:
        backend = FakeDftBackend(board, **backend_options)
        return run_dft_apply(
            source, out_project=out, backend=backend, net_names=net_names,
            gate_pipeline=build_default_gate_pipeline(poll_attempts=2, poll_delay_s=0.0),
        )

    def assert_delivered(self, result: DftApplyResult, out: Path) -> None:
        self.assertEqual(result.status, "delivered")
        self.assertTrue(result.delivered)
        self.assertFalse(result.errors)
        if result.output_path is None:
            self.fail("A delivered transaction must expose its output path")
        self.assertEqual(result.output_path.resolve(), out.resolve())
        self.assertTrue(result.output_path.is_dir())
        if result.output_sha256 is None:
            self.fail("A delivered transaction must fingerprint its output")
        self.assertRegex(result.output_sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(result.output_sha256, source_sha256(out))
        if result.verification is None:
            self.fail("A delivered transaction must retain its verification report")
        self.assertTrue(result.verification.passed)
        self.assertEqual(
            tuple(gate.gate_id for gate in result.verification.results), GATE_IDS,
        )
        self.assertTrue(all(
            gate.status == "pass" and gate.complete for gate in result.verification.results
        ))

    def assert_rejected(
        self, result: DftApplyResult, source: Path, out: Path, expected: str,
    ) -> None:
        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertEqual(source_sha256(source), result.source_sha256)
        self.assertIn(expected, "\n".join(result.errors))

    def test_clean_l3_board_is_delivered_after_all_gates_pass(self) -> None:
        source = self.new_source()
        before = source_sha256(source)
        out = self.output_path()
        result = self.apply(l3_board(), source, out)

        self.assert_delivered(result, out)
        self.assertEqual(source_sha256(source), before)
        self.assertEqual(result.source_sha256, before)
        delivered_file = out / "board.eprj3"
        self.assertTrue(delivered_file.is_file())
        self.assertEqual(delivered_file.read_text(encoding="utf-8"),
                         '{"schematic": "contract-board"}')
        self.assertIsNotNone(result.plan.write_plan)
        self.assertIsNotNone(result.receipt)
        if result.receipt is None:
            self.fail("A delivered transaction must keep its write receipt")
        self.assertEqual(result.receipt.testpoints[0].pad_type, "TEST")

    def test_clean_l4_board_is_delivered_with_branch_and_silkscreen(self) -> None:
        source = self.new_source()
        before = source_sha256(source)
        out = self.output_path("stub.eprj3")
        result = self.apply(l4_board(), source, out)

        self.assert_delivered(result, out)
        self.assertEqual(source_sha256(source), before)
        if result.plan.write_plan is None:
            self.fail("The congested board must require an L4 write plan")
        self.assertEqual(len(result.plan.write_plan.tracks), 1)
        self.assertEqual(len(result.plan.write_plan.silkscreen), 1)
        if result.receipt is None:
            self.fail("The L4 transaction must keep its write receipt")
        self.assertEqual(len(result.receipt.tracks), 1)
        self.assertEqual(len(result.receipt.silkscreen), 1)

    def test_custom_pipeline_cannot_replace_the_core_testpoint_export_gate(self) -> None:
        source = self.new_source()
        out = self.output_path("bypass-testpoint-export.eprj3")
        fake = StubVerificationGate("testpoint_export")
        pipeline = GatePipeline()
        pipeline.register(fake)

        result = run_dft_apply(
            source, out_project=out, backend=FakeDftBackend(l3_board(), export_complete=False),
            net_names=("SIG",), gate_pipeline=pipeline,
        )

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertEqual(fake.calls, [])
        if result.verification is None:
            self.fail("A rejected transaction must retain its verification report")
        self.assertEqual(tuple(gate.gate_id for gate in result.verification.results), GATE_IDS)
        export = next(
            gate for gate in result.verification.results if gate.gate_id == "testpoint_export"
        )
        self.assertEqual(export.status, "error")
        self.assertFalse(export.complete)
        self.assertIn("Testpoint export was incomplete", export.message)
        self.assertIn("Verification error", "\n".join(result.errors))

    def test_custom_non_core_gate_runs_and_is_retained(self) -> None:
        source = self.new_source()
        out = self.output_path("dfm-extra.eprj3")
        extra = StubVerificationGate("dfm_extra", message="DFM advisory")
        pipeline = GatePipeline()
        pipeline.register(RatlineZeroGate(poll_attempts=2, poll_delay_s=0.0))
        pipeline.register(extra)

        result = run_dft_apply(
            source, out_project=out, backend=FakeDftBackend(l3_board()),
            net_names=("SIG",), gate_pipeline=pipeline,
        )

        self.assertEqual(result.status, "delivered")
        self.assertTrue(result.delivered)
        self.assertTrue(out.is_dir())
        if result.verification is None:
            self.fail("A delivered transaction must retain its verification report")
        self.assertEqual(
            tuple(gate.gate_id for gate in result.verification.results),
            (*GATE_IDS, "dfm_extra"),
        )
        retained = result.verification.results[-1]
        self.assertEqual(retained.status, "pass")
        self.assertEqual(retained.message, "DFM advisory")
        self.assertEqual(len(extra.calls), 1)
        self.assertTrue(extra.calls[0].reopened_from_disk)
        self.assertIsNotNone(extra.calls[0].receipt)

    def test_reopened_pcb_uuid_must_match_the_written_snapshot(self) -> None:
        source = self.new_source()
        out = self.output_path("pcb-uuid.eprj3")
        backend = ReopenedUuidBackend(l3_board(), reopened_pcb_uuid="pcb-other")

        result = run_dft_apply(
            source, out_project=out, backend=backend, net_names=("SIG",),
            gate_pipeline=build_default_gate_pipeline(poll_attempts=2, poll_delay_s=0.0),
        )

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertIn(
            "Reopened PCB UUID differs from the written PCB", "\n".join(result.errors),
        )

    def test_subset_drc_profile_never_replaces_full_native_drc(self) -> None:
        source = self.new_source()
        out = self.output_path("subset-drc.eprj3")
        backend = RecordingDrcBackend(l3_board())
        subset = DrcProfile(rule_ids=("subset-rule",))

        result = run_dft_apply(
            source, out_project=out, backend=backend, net_names=("SIG",),
            drc_profile=subset,
            gate_pipeline=build_default_gate_pipeline(poll_attempts=2, poll_delay_s=0.0),
        )

        self.assertEqual(result.status, "delivered")
        self.assertTrue(result.delivered)
        self.assertEqual(
            [profile.rule_ids for profile in backend.drc_profiles],
            [(), (), ("subset-rule",)],
        )
        if result.verification is None:
            self.fail("A delivered transaction must retain its verification report")
        self.assertEqual(
            tuple(gate.gate_id for gate in result.verification.results),
            (*GATE_IDS, "additional_drc"),
        )
        core = next(
            gate for gate in result.verification.results if gate.gate_id == "detailed_drc"
        )
        additional = next(
            gate for gate in result.verification.results if gate.gate_id == "additional_drc"
        )
        self.assertEqual(core.status, "pass")
        self.assertEqual(additional.status, "pass")

    def test_reuse_only_board_is_not_published(self) -> None:
        source = self.new_source()
        before = source_sha256(source)
        out = self.output_path()
        result = self.apply(reuse_board(), source, out, net_names=("GND",))

        self.assertEqual(result.status, "reuse_only")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertIsNone(result.output_path)
        self.assertIsNone(result.receipt)
        self.assertIsNone(result.verification)
        self.assertTrue(result.plan.decisions)
        self.assertIsNone(result.plan.write_plan)
        self.assertFalse(result.errors)
        self.assertEqual(source_sha256(source), before)

    def test_refused_board_is_not_published(self) -> None:
        source = self.new_source()
        before = source_sha256(source)
        out = self.output_path()
        result = self.apply(refused_board(), source, out)

        self.assertEqual(result.status, "refused")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertIsNone(result.output_path)
        self.assertEqual(result.plan.decisions, ())
        self.assertTrue(result.plan.refusals)
        self.assertIsNone(result.receipt)
        self.assertEqual(source_sha256(source), before)

    def test_incomplete_baseline_drc_is_rejected(self) -> None:
        source = self.new_source()
        out = self.output_path()
        result = self.apply(
            l3_board(), source, out,
            drc_reports=[DrcReport(status="INCOMPLETE_RESULT", errors=("native drc aborted",))],
        )
        self.assert_rejected(result, source, out, "Incomplete baseline DRC")

    def test_save_returning_false_is_rejected(self) -> None:
        source = self.new_source()
        out = self.output_path()
        result = self.apply(l3_board(), source, out, save_result=False)
        self.assert_rejected(result, source, out, "Native save did not return boolean true")

    def test_reopen_gate_failures_are_rejected(self) -> None:
        cases: dict[str, dict[str, object]] = {
            "drc_incomplete": {
                "drc_reports": [
                    complete_drc(),
                    DrcReport(status="INCOMPLETE_RESULT", errors=("reopen drc aborted",)),
                ],
            },
            "residual_ratline": {
                "ratlines": (
                    RawRatline(id="R1", net="SIG", start=(100.0, 400.0), end=(500.0, 400.0)),
                ),
            },
            "missing_csv_row": {"export_drop_count": 1},
            "readback_mismatch": {"readback_shift": TOLERANCE_MIL + 0.1},
        }
        for label, options in cases.items():
            with self.subTest(case=label):
                source = self.new_source()
                out = self.output_path(f"{label}.eprj3")
                result = self.apply(l3_board(), source, out, **options)

                self.assertEqual(result.status, "rejected")
                self.assertFalse(result.delivered)
                self.assertFalse(out.exists())
                if result.verification is None:
                    self.fail(f"{label}: a gate failure must retain its verification report")
                self.assertFalse(result.verification.passed)
                self.assertTrue(any(
                    "Verification" in error for error in result.errors
                ), result.errors)

    def test_tampered_source_during_write_or_readback_is_rejected(self) -> None:
        for stage in ("save", "readback"):
            with self.subTest(tamper_stage=stage):
                source = self.new_source()
                before = source_sha256(source)
                out = self.output_path(f"tampered-{stage}.eprj3")
                result = self.apply(
                    l3_board(), source, out,
                    tamper_path=source / "board.eprj3", tamper_stage=stage,
                )

                self.assertEqual(result.status, "rejected")
                self.assertFalse(result.delivered)
                self.assertFalse(out.exists())
                self.assertNotEqual(source_sha256(source), before)
                self.assertIn("SHA256", "\n".join(result.errors))

    def test_output_equal_to_or_inside_the_source_is_rejected(self) -> None:
        cases: dict[str, str] = {"equal": "", "inside": "published"}
        for label, suffix in cases.items():
            with self.subTest(case=label):
                source = self.new_source()
                before = source_sha256(source)
                out = source / suffix if suffix else source
                result = self.apply(l3_board(), source, out)

                self.assertEqual(result.status, "rejected")
                self.assertFalse(result.delivered)
                self.assertTrue(source.is_dir())
                self.assertTrue((source / "board.eprj3").is_file())
                self.assertEqual(source_sha256(source), before)
                self.assertIn("Output must be outside the source project",
                              "\n".join(result.errors))

    def test_preexisting_directory_target_is_rejected(self) -> None:
        source = self.new_source()
        before = source_sha256(source)
        out = self.output_path()
        out.mkdir(parents=True)
        sentinel = out / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")

        result = self.apply(l3_board(), source, out)

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertTrue(out.is_dir())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
        self.assertNotIn("board.eprj3", {entry.name for entry in out.iterdir()})
        self.assertIn("FileExistsError", "\n".join(result.errors))
        self.assertEqual(source_sha256(source), before)

    def test_post_commit_sha_mismatch_rolls_back_published_target(self) -> None:
        from unittest import mock

        source = self.new_source()
        out = self.output_path("rollback.eprj3")
        real_sha = source_sha256

        def corrupt_target_sha(path: Path) -> str:
            if Path(path).resolve() == out.resolve():
                return "0" * 64
            return real_sha(path)

        with mock.patch("boardbringup.dft.workflow.source_sha256", side_effect=corrupt_target_sha):
            result = self.apply(l3_board(), source, out)

        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertIsNone(result.output_path)
        self.assertIsNone(result.output_sha256)
        self.assertIn("rolled back target", "\n".join(result.errors))


if __name__ == "__main__":
    unittest.main()
