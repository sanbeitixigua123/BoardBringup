"""Native evidence checks for the DFT transaction."""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from collections.abc import Callable
from typing import TypeVar

from boardbringup.eda.ports import (
    DrcViolation, EDABackend, EditorSession, NetRef, Readback, SilkscreenWrite, WriteReceipt,
)
from boardbringup.ir.models import Coordinate, IrTestPoint, IrTrack
from boardbringup.ir.normalize import normalize_raw_board

from .ports import GateContext, GatePipeline, GateResult

_TOLERANCE_MIL = 0.11
_Record = TypeVar("_Record", IrTestPoint, IrTrack, SilkscreenWrite)


def _near(first: Coordinate, second: Coordinate) -> bool:
    return math.dist(first, second) <= _TOLERANCE_MIL


def _testpoint_matches(actual: IrTestPoint, expected: IrTestPoint) -> bool:
    return (
        actual.pad_id == expected.pad_id and actual.pad_type == expected.pad_type == "TEST"
        and actual.net == expected.net and actual.layer == expected.layer
        and _near((actual.x, actual.y), (expected.x, expected.y))
    )


def _track_matches(actual: IrTrack, expected: IrTrack) -> bool:
    return (
        actual.net == expected.net and actual.layer == expected.layer
        and abs(actual.width - expected.width) <= _TOLERANCE_MIL
        and ((_near(actual.start, expected.start) and _near(actual.end, expected.end))
             or (_near(actual.start, expected.end) and _near(actual.end, expected.start)))
    )


def _silkscreen_matches(actual: SilkscreenWrite, expected: SilkscreenWrite) -> bool:
    return (
        actual.text == expected.text and actual.layer == expected.layer
        and abs(actual.height - expected.height) <= _TOLERANCE_MIL
        and _near((actual.x, actual.y), (expected.x, expected.y))
    )


def _matches_by_id(
    actual: tuple[_Record, ...], expected: tuple[_Record, ...],
    matches: Callable[[_Record, _Record], bool],
) -> bool:
    actual_by_id = {item.id: item for item in actual}
    expected_ids = {item.id for item in expected}
    return (
        len(actual) == len(actual_by_id) == len(expected) == len(expected_ids)
        and actual_by_id.keys() == expected_ids
        and all(matches(actual_by_id[item.id], item) for item in expected)
    )


def _readback_matches(readback: Readback, receipt: WriteReceipt) -> bool:
    if readback.pads:
        expected_pad_ids = {point.pad_id for point in receipt.testpoints}
        if (len(readback.pads) != len(expected_pad_ids)
                or {pad.id for pad in readback.pads} != expected_pad_ids
                or any(abs(pad.width - receipt.pad_diameter_mil) > _TOLERANCE_MIL
                       or abs(pad.height - receipt.pad_diameter_mil) > _TOLERANCE_MIL
                       for pad in readback.pads)):
            return False
    return (
        not readback.missing_ids
        and _matches_by_id(readback.testpoints, receipt.testpoints, _testpoint_matches)
        and _matches_by_id(readback.tracks, receipt.tracks, _track_matches)
        and _matches_by_id(readback.silkscreen, receipt.silkscreen, _silkscreen_matches)
    )


class ExplicitSaveGate:
    gate_id = "explicit_save"

    def run(self, context: GateContext) -> GateResult:
        if context.receipt is None:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="A write receipt is required")
        if type(context.saved) is not bool or context.saved is not True:
            return GateResult(gate_id=self.gate_id, status="fail",
                              message="Native save did not return boolean true",
                              evidence_ids=context.receipt.evidence_ids)
        return GateResult(gate_id=self.gate_id, status="pass", evidence_ids=context.receipt.evidence_ids)


class ReopenReadbackGate:
    gate_id = "reopen_readback"

    def run(self, context: GateContext) -> GateResult:
        backend, session, receipt = context.backend, context.session, context.receipt
        if context.reopened_from_disk is not True or backend is None or session is None or receipt is None:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="A reopened disk session and write receipt are required")
        readback = backend.readback(session, receipt)
        if not readback.complete or readback.errors:
            return GateResult(gate_id=self.gate_id, status="fail" if readback.complete else "error",
                              complete=readback.complete, evidence_ids=receipt.evidence_ids,
                              message="; ".join(readback.errors) or "Persistent readback was incomplete")
        if not _readback_matches(readback, receipt):
            return GateResult(gate_id=self.gate_id, status="fail", evidence_ids=receipt.evidence_ids,
                              message="Persistent readback does not match the write receipt")
        return GateResult(gate_id=self.gate_id, status="pass", evidence_ids=receipt.evidence_ids)


class RatlineZeroGate:
    gate_id = "ratline_zero"

    def __init__(self, poll_attempts: int = 3, poll_delay_s: float = 0.5, max_pages_per_net: int = 100) -> None:
        if poll_attempts < 1 or max_pages_per_net < 1:
            raise ValueError("Ratline attempt and page limits must be positive")
        if not math.isfinite(poll_delay_s) or poll_delay_s < 0:
            raise ValueError("Ratline poll delay must be finite and non-negative")
        self.poll_attempts = poll_attempts
        self.poll_delay_s = poll_delay_s
        self.max_pages_per_net = max_pages_per_net

    def _count_ratlines(self, backend: EDABackend, session: EditorSession, net: NetRef) -> int:
        cursor: str | None = None
        seen: set[str] = set()
        count = 0
        for _ in range(self.max_pages_per_net):
            page = backend.ratline_page(session, net, cursor)
            if page.errors:
                raise ValueError(f"{net.name}: {'; '.join(page.errors)}")
            if page.net != net or any(item.net != net.name for item in page.ratlines):
                raise ValueError(f"{net.name}: ratline page contains foreign network evidence")
            count += len(page.ratlines)
            cursor = page.next_cursor
            if page.complete:
                if cursor is not None:
                    raise ValueError(f"{net.name}: completed ratline page has a remaining cursor")
                return count
            if not cursor or cursor in seen:
                raise ValueError(f"{net.name}: ratline pagination did not advance")
            seen.add(cursor)
        raise ValueError(f"{net.name}: ratline pagination exceeded {self.max_pages_per_net} pages")

    def run(self, context: GateContext) -> GateResult:
        backend, session, receipt = context.backend, context.session, context.receipt
        if backend is None or session is None or receipt is None:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="An editor session and write receipt are required")
        affected = {point.net for point in receipt.testpoints}
        for track in receipt.tracks:
            if not track.net:
                return GateResult(gate_id=self.gate_id, status="fail", evidence_ids=receipt.evidence_ids,
                                  message=f"Receipt track {track.id} has no network")
            affected.add(track.net)
        try:
            ir = context.reopened_ir or normalize_raw_board(backend.read_board(session))
            nets = {item.name: item for item in ir.nets}
            missing = sorted(affected.difference(nets))
            if missing:
                return GateResult(gate_id=self.gate_id, status="fail", evidence_ids=receipt.evidence_ids,
                                  message=f"Affected nets missing on reopen: {', '.join(missing)}")
            refs = tuple(NetRef(snapshot_id=ir.snapshot_id, name=name, id=nets[name].id)
                         for name in sorted(affected))
            remaining: list[str] = []
            for attempt in range(self.poll_attempts):
                counts = {net.name: self._count_ratlines(backend, session, net) for net in refs}
                remaining = [f"{name} ({count})" for name, count in counts.items() if count]
                if not remaining:
                    return GateResult(gate_id=self.gate_id, status="pass", evidence_ids=receipt.evidence_ids)
                if attempt + 1 < self.poll_attempts:
                    time.sleep(self.poll_delay_s)
        except Exception as error:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message=f"{type(error).__name__}: {error}", evidence_ids=receipt.evidence_ids)
        return GateResult(gate_id=self.gate_id, status="fail", evidence_ids=receipt.evidence_ids,
                          message=f"Remaining ratlines: {', '.join(remaining)}")


def drc_violation_key(violation: DrcViolation) -> str:
    """Use stable violation content and retain multiplicity across native runs."""

    return "vkey:" + json.dumps(
        (violation.rule_id, violation.severity, sorted(violation.net_names),
         sorted(violation.object_ids), violation.message), separators=(",", ":"),
    )


class DetailedDrcGate:
    gate_id = "detailed_drc"

    def run(self, context: GateContext) -> GateResult:
        backend, session = context.backend, context.session
        if backend is None or session is None:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="An editor session is required")
        report = backend.detailed_drc(session, context.drc_profile)
        if not report.complete or report.status != "COMPLETE":
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message=": ".join((report.status, *report.errors)))
        baseline = Counter(context.baseline_drc_ids)
        new_ids: list[str] = []
        for violation in report.violations:
            key = drc_violation_key(violation)
            if baseline[key] > 0:
                baseline[key] -= 1
            elif not violation.id.startswith("vkey:") and baseline[violation.id] > 0:
                baseline[violation.id] -= 1
            else:
                new_ids.append(violation.id)
        if new_ids:
            return GateResult(gate_id=self.gate_id, status="fail",
                              message=f"New DRC violations: {', '.join(new_ids)}")
        return GateResult(gate_id=self.gate_id, status="pass")


class TestPointExportGate:
    gate_id = "testpoint_export"

    def run(self, context: GateContext) -> GateResult:
        backend, session, receipt = context.backend, context.session, context.receipt
        if backend is None or session is None or receipt is None:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="An editor session and write receipt are required")
        report = backend.export_testpoints(session)
        if not report.complete or report.errors:
            return GateResult(gate_id=self.gate_id, status="error", complete=False,
                              message="; ".join(report.errors) or "Testpoint export was incomplete",
                              evidence_ids=receipt.evidence_ids)
        counts = Counter(entry.pad_id for entry in report.entries)
        matching = {(entry.pad_id, entry.net, entry.layer) for entry in report.entries}
        invalid = [point.pad_id for point in receipt.testpoints
                   if counts[point.pad_id] != 1 or (point.pad_id, point.net, point.layer) not in matching]
        if invalid:
            return GateResult(gate_id=self.gate_id, status="fail", evidence_ids=receipt.evidence_ids,
                              message=f"Missing, mismatched or duplicate testpoint export: {', '.join(invalid)}")
        return GateResult(gate_id=self.gate_id, status="pass", evidence_ids=receipt.evidence_ids)


_REQUIRED_GATE_IDS = frozenset({
    ExplicitSaveGate.gate_id, ReopenReadbackGate.gate_id, RatlineZeroGate.gate_id,
    DetailedDrcGate.gate_id, TestPointExportGate.gate_id,
})


def build_default_gate_pipeline(*, poll_attempts: int = 3, poll_delay_s: float = 0.5) -> GatePipeline:
    pipeline = GatePipeline()
    pipeline.register(ExplicitSaveGate())
    pipeline.register(ReopenReadbackGate())
    pipeline.register(RatlineZeroGate(poll_attempts=poll_attempts, poll_delay_s=poll_delay_s))
    pipeline.register(DetailedDrcGate())
    pipeline.register(TestPointExportGate())
    return pipeline
