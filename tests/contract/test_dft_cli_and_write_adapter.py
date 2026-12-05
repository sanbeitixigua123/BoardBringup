"""Contract tests for the ``boardbringup dft`` CLI and its report writer.

The CLI is driven end-to-end through ``boardbringup.cli.main``.  Native reads are
replaced with a fixed snapshot and the native adapter is replaced with the
in-memory backend from the verification-gate contract tests, so the real
planner, transaction and reporting code paths still run.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from boardbringup.cli import main
from boardbringup.dft.planner import DftPlanReport
from boardbringup.dft.workflow import DftApplyResult
from boardbringup.eda.lceda_cli import DoctorReport, source_sha256
from boardbringup.ir.models import CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board

from .test_verification_gates import (
    FakeDftBackend, l3_board, l4_board, refused_board, reuse_board,
)

_APPLY_BACKEND = "boardbringup.dft.workflow.LcedaCliBackend"
_INSPECT = "boardbringup.cli._inspect"
_DOCTOR_BACKEND = "boardbringup.cli.LcedaCliBackend"


def _json_object(text: str) -> dict[str, object]:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise AssertionError("CLI output must be a JSON object")
    return {str(key): item for key, item in value.items()}


def _apply_result(payload: dict[str, object]) -> DftApplyResult:
    """Re-validate the transaction payload.

    ``VerificationReport.status`` and ``.passed`` are pydantic computed fields:
    they are serialized for reviewers but are derived, not accepted input.  The
    helper removes exactly those two values before model validation and the
    callers assert their serialized values separately.
    """

    clean = {key: value for key, value in payload.items()}
    verification = clean.get("verification")
    if isinstance(verification, dict):
        clean["verification"] = {
            key: value for key, value in verification.items()
            if key not in ("status", "passed")
        }
    return DftApplyResult.model_validate(clean)


def _verification_field(payload: dict[str, object], field: str) -> object:
    verification = payload.get("verification")
    if not isinstance(verification, dict):
        raise AssertionError("A transaction payload must carry its verification report")
    return verification.get(field)


class _DoctorStub:
    """Minimal ``LcedaCliBackend`` surface used by ``boardbringup doctor``."""

    def __init__(self, report: DoctorReport) -> None:
        self._report = report

    def doctor(self) -> DoctorReport:
        return self._report


class CliContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.project = self.root / "board.eprj3"
        self.project.write_text('{"board": "contract"}', encoding="utf-8")
        self.ir = normalize_raw_board(l3_board())

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(list(arguments))
        return code, stdout.getvalue(), stderr.getvalue()

    def plan(self, ir: CircuitIR, *arguments: str) -> tuple[int, str, str]:
        with mock.patch(_INSPECT, return_value=ir):
            return self.run_main("dft", "plan", str(self.project), *arguments)

    def apply(
        self, board: RawBoard, *arguments: str, **backend_options: object,
    ) -> tuple[int, str, str]:
        fake = FakeDftBackend(board, **backend_options)
        with mock.patch(_APPLY_BACKEND, return_value=fake):
            return self.run_main("dft", "apply", str(self.project), *arguments)


class DftPlanCommandTest(CliContractTest):
    def test_json_plan_is_printed_and_written_to_out(self) -> None:
        out = self.root / "plan.json"
        code, stdout, _ = self.plan(self.ir, "--json", "--out", str(out))

        self.assertEqual(code, 0)
        plan = DftPlanReport.model_validate_json(stdout)
        self.assertEqual(plan.snapshot_id, self.ir.snapshot_id)
        self.assertTrue(plan.decisions)
        self.assertIsNotNone(plan.write_plan)
        written = DftPlanReport.model_validate_json(out.read_text(encoding="utf-8"))
        self.assertEqual(written.model_dump(), plan.model_dump())

    def test_human_readable_plan_summary_exits_zero(self) -> None:
        code, stdout, _ = self.plan(self.ir)
        self.assertEqual(code, 0)
        self.assertIn("Selected nets:", stdout)
        self.assertIn("SIG: L3 (add_l3)", stdout)

    def test_no_decisions_and_refusals_exit_two(self) -> None:
        refused = normalize_raw_board(refused_board())
        out = self.root / "refused.json"
        code, stdout, _ = self.plan(refused, "--json", "--out", str(out))

        self.assertEqual(code, 2)
        plan = DftPlanReport.model_validate_json(stdout)
        self.assertEqual(plan.decisions, ())
        self.assertTrue(plan.refusals)
        self.assertEqual(
            DftPlanReport.model_validate_json(out.read_text(encoding="utf-8")).refusals[0],
            plan.refusals[0],
        )

    def test_invalid_allow_levels_exit_one(self) -> None:
        code, _, stderr = self.plan(self.ir, "--allow-levels", "L9")
        self.assertEqual(code, 1)
        self.assertIn("L9", stderr)

    def test_missing_project_argument_exits_one(self) -> None:
        code, _, stderr = self.run_main("dft", "plan")
        self.assertEqual(code, 1)
        self.assertIn("project_path", stderr)

    def test_unknown_net_exits_one(self) -> None:
        code, _, stderr = self.plan(self.ir, "--net", "NOPE")
        self.assertEqual(code, 1)
        self.assertIn("Unknown net names: NOPE", stderr)

    def test_out_equal_to_the_source_project_exits_one(self) -> None:
        code, _, stderr = self.plan(self.ir, "--out", str(self.project))
        self.assertEqual(code, 1)
        self.assertIn("--out must be outside the source project", stderr)


class DftApplyCommandTest(CliContractTest):
    def test_delivered_transaction_exits_zero_and_writes_report(self) -> None:
        source = self.project
        before = source_sha256(source)
        out = self.root / "delivery" / "copy.eprj3"
        report = self.root / "apply.json"
        code, stdout, _ = self.apply(
            l3_board(), "--out-project", str(out), "--report", str(report),
            "--json", "--net", "SIG",
        )

        self.assertEqual(code, 0)
        payload = _json_object(stdout)
        result = _apply_result(payload)
        self.assertEqual(result.status, "delivered")
        self.assertTrue(result.delivered)
        self.assertEqual(_verification_field(payload, "status"), "pass")
        self.assertIs(_verification_field(payload, "passed"), True)
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_text(encoding="utf-8"), '{"board": "contract"}')
        self.assertEqual(source_sha256(source), before)
        self.assertIsNotNone(result.output_sha256)
        self.assertEqual(source_sha256(out), result.output_sha256)
        written_payload = _json_object(report.read_text(encoding="utf-8"))
        written = _apply_result(written_payload)
        self.assertEqual(written.status, "delivered")
        self.assertEqual(written.output_sha256, result.output_sha256)
        self.assertEqual(_verification_field(written_payload, "passed"), True)

    def test_l4_delivery_exits_zero(self) -> None:
        out = self.root / "delivery" / "stub.eprj3"
        code, stdout, _ = self.apply(
            l4_board(), "--out-project", str(out), "--json", "--net", "SIG",
        )
        self.assertEqual(code, 0)
        result = _apply_result(_json_object(stdout))
        self.assertEqual(result.status, "delivered")
        self.assertTrue(out.is_file())

    def test_reuse_only_transaction_exits_zero_without_output(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        report = self.root / "reuse.json"
        code, stdout, _ = self.apply(
            reuse_board(), "--out-project", str(out), "--report", str(report),
            "--json", "--net", "GND",
        )

        self.assertEqual(code, 0)
        payload = _json_object(stdout)
        result = _apply_result(payload)
        self.assertEqual(result.status, "reuse_only")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertIsNone(result.output_path)
        self.assertIsNone(payload.get("verification"))
        self.assertEqual(
            _apply_result(_json_object(report.read_text(encoding="utf-8"))).status,
            "reuse_only",
        )

    def test_refused_transaction_exits_two_without_output(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        report = self.root / "refused.json"
        code, stdout, _ = self.apply(
            refused_board(), "--out-project", str(out), "--report", str(report),
            "--json", "--net", "SIG",
        )

        self.assertEqual(code, 2)
        result = _apply_result(_json_object(stdout))
        self.assertEqual(result.status, "refused")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertEqual(
            _apply_result(_json_object(report.read_text(encoding="utf-8"))).status,
            "refused",
        )

    def test_rejected_transaction_exits_two_and_keeps_the_target_absent(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        report = self.root / "rejected.json"
        code, stdout, _ = self.apply(
            l3_board(), "--out-project", str(out), "--report", str(report),
            "--json", "--net", "SIG", save_result=False,
        )

        self.assertEqual(code, 2)
        payload = _json_object(stdout)
        result = _apply_result(payload)
        self.assertEqual(result.status, "rejected")
        self.assertFalse(result.delivered)
        self.assertFalse(out.exists())
        self.assertEqual(_verification_field(payload, "status"), "error")
        self.assertIs(_verification_field(payload, "passed"), False)
        written_payload = _json_object(report.read_text(encoding="utf-8"))
        written = _apply_result(written_payload)
        self.assertEqual(written.status, "rejected")
        self.assertTrue(written.errors)
        self.assertEqual(_verification_field(written_payload, "passed"), False)

    def test_output_equal_to_source_exits_one(self) -> None:
        code, _, stderr = self.apply(
            l3_board(), "--out-project", str(self.project), "--net", "SIG",
        )
        self.assertEqual(code, 1)
        self.assertIn("Output must be outside the source project", stderr)

    def test_missing_out_project_exits_one(self) -> None:
        code, _, stderr = self.run_main("dft", "apply", str(self.project))
        self.assertEqual(code, 1)
        self.assertIn("out-project", stderr)

    def test_report_equal_to_out_project_exits_one(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        code, _, stderr = self.apply(
            l3_board(), "--out-project", str(out), "--report", str(out), "--net", "SIG",
        )
        self.assertEqual(code, 1)
        self.assertIn("--report must be separate from --out-project", stderr)
        self.assertFalse(out.exists())

    def test_report_inside_out_project_exits_one(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        report = out / "report.json"
        code, _, stderr = self.apply(
            l3_board(), "--out-project", str(out), "--report", str(report), "--net", "SIG",
        )
        self.assertEqual(code, 1)
        self.assertIn("--report must be separate from --out-project", stderr)
        self.assertFalse(out.exists())

    def test_report_equal_to_source_project_exits_one(self) -> None:
        out = self.root / "delivery" / "copy.eprj3"
        code, _, stderr = self.apply(
            l3_board(), "--out-project", str(out), "--report", str(self.project), "--net", "SIG",
        )
        self.assertEqual(code, 1)
        self.assertIn("--out must be outside the source project", stderr)
        self.assertEqual(self.project.read_text(encoding="utf-8"), '{"board": "contract"}')


class ExistingCommandsTest(CliContractTest):
    def test_doctor_json_still_reports_the_discovered_binary(self) -> None:
        report = DoctorReport(
            available=True, executable="lceda-pro", version="LCEDA Pro 3.2.1",
        )
        with mock.patch(_DOCTOR_BACKEND, return_value=_DoctorStub(report)):
            code, stdout, _ = self.run_main("doctor", "--json")

        self.assertEqual(code, 0)
        self.assertEqual(DoctorReport.model_validate_json(stdout), report)

    def test_doctor_human_output_still_reports_the_version(self) -> None:
        report = DoctorReport(
            available=True, executable="lceda-pro", version="LCEDA Pro 3.2.1",
        )
        with mock.patch(_DOCTOR_BACKEND, return_value=_DoctorStub(report)):
            code, stdout, _ = self.run_main("doctor")

        self.assertEqual(code, 0)
        self.assertIn("lceda-pro: lceda-pro", stdout)
        self.assertIn("Version: LCEDA Pro 3.2.1", stdout)

    def test_inspect_json_and_out_file_still_round_trip(self) -> None:
        out = self.root / "ir.json"
        with mock.patch(_INSPECT, return_value=self.ir):
            code, stdout, _ = self.run_main(
                "inspect", str(self.project), "--json", "--out", str(out),
            )

        self.assertEqual(code, 0)
        printed = CircuitIR.model_validate_json(stdout)
        self.assertEqual(printed.snapshot_id, self.ir.snapshot_id)
        canonical = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(canonical["snapshot_id"], self.ir.snapshot_id)
        self.assertEqual(canonical["board_name"], self.ir.board_name)


if __name__ == "__main__":
    unittest.main()
