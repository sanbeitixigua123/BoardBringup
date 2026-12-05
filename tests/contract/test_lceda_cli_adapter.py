"""Contract tests for the official ``lceda-pro`` CLI adapter."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from boardbringup.eda.lceda_cli import (
    LcedaCliBackend,
    LcedaCliError,
    parse_cli_json,
    source_sha256,
    stage_readonly_copy,
)
from boardbringup.eda.ports import DrcProfile, EDABackend, EditorSession, NetRef, StagedProject
from boardbringup.ir.models import BoardSelector
from boardbringup.ir.normalize import normalize_raw_board

_CLI_MODULE = "boardbringup.eda.lceda_cli.subprocess.run"


def _process(stdout: str, returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["lceda-pro"], returncode=returncode, stdout=stdout, stderr=stderr,
    )


def _ok(value: object) -> subprocess.CompletedProcess[str]:
    return _process(json.dumps({"ok": True, "value": value}))


def _fail(message: str) -> subprocess.CompletedProcess[str]:
    return _process(json.dumps({"ok": False, "error": message}), returncode=1)


def _board_payload() -> dict[str, object]:
    return {
        "board_name": "SyntheticBoard",
        "source_kind": "online_cli",
        "completeness": "full",
        "pcb_uuid": "pcb-alpha",
        "unit": "mil",
        "components": [],
        "nets": [{"name": "GND", "id": "net-gnd", "pad_ids": ["P1"]}],
        "pads": [{
            "id": "P1", "number": "1", "net": "GND", "layer": "TopLayer",
            "x": 100.0, "y": 200.0, "width": 10.0, "height": 10.0,
            "pad_type": "TEST",
        }],
        "tracks": [],
        "vias": [],
        "pours": [],
        "poured_regions": [],
        "fills": [],
        "regions": [],
        "ratlines": [],
        "testpoints": [{
            "id": "TP1", "pad_id": "P1", "net": "GND", "layer": "TopLayer",
            "x": 100.0, "y": 200.0, "pad_type": "TEST",
        }],
        "opaque_records": [],
        "warnings": [],
    }


def _placed_board_payload(pad_id: str, x: float, y: float) -> dict[str, object]:
    payload = _board_payload()
    payload["pads"] = [{
        "id": pad_id, "number": "1", "net": "GND", "layer": "TopLayer",
        "x": x, "y": y, "width": 10.0, "height": 10.0, "pad_type": "TEST",
    }]
    payload["testpoints"] = [{
        "id": f"TP-{pad_id}", "pad_id": pad_id, "net": "GND", "layer": "TopLayer",
        "x": x, "y": y, "pad_type": "TEST",
    }]
    return payload


def _native_violation() -> dict[str, object]:
    return {
        "ruleName": "Clearance",
        "errorType": "track_pad",
        "layerIds": [1],
        "obj1": "p1",
        "obj2": "p2",
        "position": {"x": 10, "y": 20},
    }


class LcedaCliAdapterContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.executable = self.root / "lceda-pro.exe"

    def _backend(self) -> LcedaCliBackend:
        return LcedaCliBackend(executable=self.executable)

    def _project(self) -> StagedProject:
        source = self.root / "Source.eprj3"
        staged = self.root / "Staged.eprj3"
        source.write_bytes(b"synthetic project bytes")
        staged.write_bytes(source.read_bytes())
        return StagedProject(
            source_path=source,
            staged_path=staged,
            source_sha256=source_sha256(source),
            selector=BoardSelector(board_name="SyntheticBoard", pcb_uuid="pcb-alpha"),
        )

    def _session(self, project: StagedProject, *, writable: bool = False) -> EditorSession:
        return EditorSession(
            session_id="sess-1", project=project, writable=writable, pcb_uuid="pcb-alpha",
        )

    def test_backend_satisfies_eda_backend_runtime_protocol(self) -> None:
        backend = self._backend()
        self.assertIsInstance(backend, EDABackend)
        capabilities = backend.capabilities()
        self.assertTrue(capabilities.read)
        self.assertTrue(capabilities.save)
        self.assertTrue(capabilities.paginated_ratlines)
        self.assertTrue(capabilities.detailed_drc)
        self.assertTrue(capabilities.export_testpoints)
        self.assertFalse(capabilities.write_testpoints)
        self.assertFalse(capabilities.via_mask_opening)

    def test_doctor_parses_the_first_help_line(self) -> None:
        backend = self._backend()
        banner = "JLCEDA Pro 4.1.100\nUsage: lceda-pro [options]\n"
        with mock.patch(_CLI_MODULE, return_value=_process(banner)) as run:
            report = backend.doctor()
        self.assertTrue(report.available)
        self.assertEqual(report.version, "JLCEDA Pro 4.1.100")
        self.assertEqual(report.executable, str(self.executable))
        self.assertEqual(report.errors, ())
        self.assertEqual(run.call_args.args[0], [str(self.executable), "--help"])

    def test_doctor_fails_closed_on_missing_binary_or_bad_banner(self) -> None:
        with mock.patch(
            "boardbringup.eda.lceda_cli.discover_executable", return_value=None,
        ):
            missing_backend = LcedaCliBackend()
        with mock.patch(_CLI_MODULE) as run:
            missing = missing_backend.doctor()
        self.assertFalse(missing.available)
        self.assertTrue(missing.errors)
        run.assert_not_called()

        backend = self._backend()
        bad_cases = {
            "bad_banner": _process("Mystery Editor 9.0\nUsage: mystery\n"),
            "nonzero_exit": _process("JLCEDA Pro 4.1.100\n", returncode=1, stderr="boom"),
            "empty_output": _process(""),
        }
        for label, process in bad_cases.items():
            with self.subTest(label=label), mock.patch(_CLI_MODULE, return_value=process):
                report = backend.doctor()
            self.assertFalse(report.available)
            self.assertTrue(report.errors)

    def test_parse_cli_json_ignores_surrounding_log_lines(self) -> None:
        response = {
            "ok": True,
            "value": {"sessionId": "s-1", "nested": {"x": 1}},
        }
        output = (
            "[2026-01-01 INFO] starting CLI\n"
            + json.dumps(response)
            + "\n[2026-01-01 INFO] finished CLI\n"
        )
        parsed = parse_cli_json(output)
        self.assertIs(parsed["ok"], True)
        self.assertEqual(parsed["value"]["sessionId"], "s-1")
        self.assertEqual(parsed["value"]["nested"], {"x": 1})

        with self.assertRaises(LcedaCliError):
            parse_cli_json("no json object here")
        with self.assertRaises(LcedaCliError):
            parse_cli_json("[1, 2, 3]")

    def test_stage_readonly_copy_creates_an_isolated_verified_copy(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        source = self.root / "Source.eprj2"
        source.write_bytes(b"synthetic board bytes")
        selector = BoardSelector(board_name="SyntheticBoard")
        staged, cleanup = stage_readonly_copy(source, selector, base_dir=staging)
        try:
            self.assertEqual(staged.source_path, source.resolve())
            self.assertNotEqual(staged.source_path, staged.staged_path)
            self.assertTrue(staged.staged_path.is_file())
            self.assertEqual(staged.staged_path.read_bytes(), source.read_bytes())
            self.assertEqual(source_sha256(staged.staged_path), staged.source_sha256)
            self.assertEqual(staged.selector, selector)
            temporary = staged.staged_path.parent
            self.assertEqual(temporary.parent, staging.resolve())
        finally:
            cleanup()
        self.assertFalse(temporary.exists())
        self.assertEqual(source.read_bytes(), b"synthetic board bytes")

    def test_stage_readonly_copy_handles_directories(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        source = self.root / "SourceDir"
        source.mkdir()
        (source / "project.json").write_text("{}", encoding="utf-8")
        (source / "board.epcb").write_text("{}", encoding="utf-8")
        staged, cleanup = stage_readonly_copy(source, base_dir=staging)
        try:
            self.assertTrue(staged.staged_path.is_dir())
            self.assertEqual(
                (staged.staged_path / "project.json").read_text(encoding="utf-8"), "{}",
            )
            self.assertEqual(source_sha256(staged.staged_path), staged.source_sha256)
        finally:
            cleanup()
        self.assertFalse(staged.staged_path.parent.exists())

    def test_stage_readonly_copy_detects_source_modification(self) -> None:
        source = self.root / "Source.eprj2"
        source.write_bytes(b"original bytes")
        staged, cleanup = stage_readonly_copy(source)
        temporary = staged.staged_path.parent
        source.write_bytes(b"tampered bytes")
        with self.assertRaises(LcedaCliError):
            cleanup()
        self.assertFalse(temporary.exists())

    def test_stage_readonly_copy_rejects_links_and_unsafe_base_dirs(self) -> None:
        source = self.root / "Source.eprj2"
        source.write_bytes(b"board")
        real_is_symlink = Path.is_symlink

        def fake_is_symlink(candidate: Path) -> bool:
            if candidate == source:
                return True
            return real_is_symlink(candidate)

        with mock.patch.object(Path, "is_symlink", fake_is_symlink):
            with self.assertRaises(ValueError):
                stage_readonly_copy(source)

        source_dir = self.root / "Inside"
        source_dir.mkdir()
        (source_dir / "board.epcb").write_text("{}", encoding="utf-8")
        unsafe_base = source_dir / "staging"
        unsafe_base.mkdir()
        with self.assertRaises(ValueError):
            stage_readonly_copy(source_dir, base_dir=unsafe_base)

        with self.assertRaises(FileNotFoundError):
            stage_readonly_copy(self.root / "Missing.eprj2")

    def test_open_read_board_and_close_destroy_lifecycle(self) -> None:
        project = self._project()
        backend = self._backend()
        payload = _board_payload()
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok({"sessionId": "session-1"}), _ok(payload), _ok(True),
        ]) as run:
            session = backend.open(project, writable=True)
            raw = backend.read_board(session)
            backend.close_destroy(session)

        self.assertEqual(session.session_id, "session-1")
        self.assertTrue(session.writable)
        self.assertEqual(session.pcb_uuid, "pcb-alpha")
        self.assertEqual(raw.source_kind, "online_cli")
        self.assertEqual(raw.completeness, "full")
        self.assertEqual(raw.pcb_uuid, "pcb-alpha")
        self.assertEqual(run.call_count, 3)

        open_argv = run.call_args_list[0].args[0]
        self.assertEqual(
            open_argv,
            [str(self.executable), "open", "--path", str(project.staged_path), "--headless"],
        )
        invoke_argv = run.call_args_list[1].args[0]
        self.assertEqual(invoke_argv[0], str(self.executable))
        self.assertEqual(invoke_argv[1], "invoke")
        self.assertEqual(invoke_argv[2], "--session")
        self.assertEqual(invoke_argv[3], "session-1")
        self.assertEqual(invoke_argv[4], "--ext-uuid")
        self.assertEqual(invoke_argv[5], "eda")
        self.assertEqual(invoke_argv[6], "--code-file")
        self.assertTrue(invoke_argv[7].endswith("read_board.js"))
        self.assertEqual(invoke_argv[8], "--args")
        invoke_payload = json.loads(invoke_argv[9])
        self.assertEqual(invoke_payload["operation"], "read_board")
        self.assertEqual(invoke_payload["pcbUuid"], "pcb-alpha")
        self.assertEqual(invoke_payload["pcbName"], "SyntheticBoard")
        self.assertEqual(invoke_argv[10], "--timeout")

        close_argv = run.call_args_list[2].args[0]
        self.assertEqual(
            close_argv,
            [str(self.executable), "session", "close", "--session", "session-1", "--destroy"],
        )

    def test_open_requires_session_id_and_matching_staged_sha(self) -> None:
        project = self._project()
        backend = self._backend()
        for value in ({}, {"sessionId": ""}, {"sessionId": 7}):
            with self.subTest(value=value), mock.patch(_CLI_MODULE, return_value=_ok(value)):
                with self.assertRaises(LcedaCliError):
                    backend.open(project)

        project.source_path.write_bytes(b"changed after staging")
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaises(LcedaCliError):
                backend.open(project)
        run.assert_not_called()

    def test_read_board_rejects_partial_or_mismatched_snapshots(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        partial = dict(_board_payload(), completeness="partial")
        with mock.patch(_CLI_MODULE, return_value=_ok(partial)):
            with self.assertRaises(LcedaCliError):
                backend.read_board(session)

        mismatched = dict(_board_payload(), pcb_uuid="pcb-beta")
        with mock.patch(_CLI_MODULE, return_value=_ok(mismatched)):
            with self.assertRaises(LcedaCliError):
                backend.read_board(session)

    def test_close_destroy_calls_abort_when_close_fails(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, side_effect=[_fail("close failed"), _ok(True)]) as run:
            with self.assertRaises(LcedaCliError):
                backend.close_destroy(session)
        calls = [call.args[0] for call in run.call_args_list]
        self.assertEqual(
            calls[0],
            [str(self.executable), "session", "close", "--session", "sess-1", "--destroy"],
        )
        self.assertEqual(
            calls[1],
            [str(self.executable), "session", "abort", "--session", "sess-1"],
        )

    def test_close_destroy_calls_abort_when_close_returns_false(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, side_effect=[_ok(False), _ok(True)]) as run:
            with self.assertRaises(LcedaCliError):
                backend.close_destroy(session)
        calls = [call.args[0] for call in run.call_args_list]
        self.assertEqual(
            calls[0],
            [str(self.executable), "session", "close", "--session", "sess-1", "--destroy"],
        )
        self.assertEqual(
            calls[1],
            [str(self.executable), "session", "abort", "--session", "sess-1"],
        )

    def test_close_destroy_reports_abort_failures(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, side_effect=[
            _fail("close failed"), _fail("abort failed"),
        ]):
            with self.assertRaisesRegex(LcedaCliError, "abort also failed"):
                backend.close_destroy(session)

    def test_save_requires_a_writable_session_and_boolean_true(self) -> None:
        project = self._project()
        backend = self._backend()
        read_only = self._session(project, writable=False)
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaises(LcedaCliError):
                backend.save(read_only)
        run.assert_not_called()

        writable = self._session(project, writable=True)
        with mock.patch(_CLI_MODULE, return_value=_ok(True)) as run:
            self.assertIs(backend.save(writable), True)
        save_argv = run.call_args.args[0]
        self.assertEqual(save_argv[0], str(self.executable))
        self.assertEqual(save_argv[1], "invoke")
        self.assertEqual(save_argv[2], "--session")
        self.assertEqual(save_argv[3], "sess-1")
        self.assertEqual(json.loads(save_argv[9])["operation"], "save")

        with mock.patch(_CLI_MODULE, return_value=_ok("true")):
            with self.assertRaises(LcedaCliError):
                backend.save(writable)
        with mock.patch(_CLI_MODULE, return_value=_ok(1)):
            with self.assertRaises(LcedaCliError):
                backend.save(writable)

    def test_detailed_drc_is_fail_closed(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        profile = DrcProfile(rule_ids=("r1",))
        fail_closed_cases = {
            "missing_status": {"violations": [], "checked_rule_ids": ["r1"]},
            "incomplete_code": {
                "status": "COMPLETE", "code": "INCOMPLETE_RESULT",
                "violations": [], "checked_rule_ids": ["r1"],
            },
            "complete_false": {
                "status": "COMPLETE", "complete": False,
                "violations": [], "checked_rule_ids": ["r1"],
            },
            "missing_requested_rule": {
                "status": "COMPLETE", "violations": [], "checked_rule_ids": [],
            },
            "rule_error": {
                "status": "RULE_ERROR", "violations": [], "checked_rule_ids": ["r1"],
            },
        }
        for label, value in fail_closed_cases.items():
            with self.subTest(label=label), mock.patch(_CLI_MODULE, return_value=_ok(value)):
                report = backend.detailed_drc(session, profile)
            self.assertFalse(report.complete)
            self.assertNotEqual(report.status, "COMPLETE")

        complete = {
            "status": "COMPLETE", "violations": [], "checked_rule_ids": ["r1"],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(complete)) as run:
            report = backend.detailed_drc(session, profile)
        self.assertTrue(report.complete)
        self.assertEqual(report.status, "COMPLETE")
        self.assertEqual(report.errors, ())
        invoke_payload = json.loads(run.call_args.args[0][9])
        self.assertEqual(invoke_payload["operation"], "detailed_drc")
        self.assertEqual(invoke_payload["profile"], {"ruleIds": ["r1"]})

    def test_detailed_drc_translates_native_passed_state(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        native_passed = {
            "state": "passed", "failedItems": 0, "totalCount": 0, "violations": [],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(native_passed)) as run:
            report = backend.detailed_drc(session, DrcProfile())
        self.assertEqual(report.status, "COMPLETE")
        self.assertTrue(report.complete)
        self.assertEqual(report.violations, ())
        self.assertEqual(report.errors, ())
        invoke_payload = json.loads(run.call_args.args[0][9])
        self.assertEqual(invoke_payload["operation"], "detailed_drc")
        self.assertEqual(invoke_payload["profile"], {})

    def test_detailed_drc_translates_native_violations(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        native_failed = {
            "state": "failed", "failedItems": 0, "totalCount": 1,
            "violations": [_native_violation()],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(native_failed)):
            report = backend.detailed_drc(session, DrcProfile())
        self.assertEqual(report.status, "COMPLETE")
        self.assertTrue(report.complete)
        self.assertEqual(report.errors, ())
        self.assertEqual(len(report.violations), 1)
        violation = report.violations[0]
        self.assertEqual(violation.rule_id, "Clearance")
        self.assertEqual(violation.object_ids, ("p1", "p2"))
        self.assertEqual(violation.severity, "error")
        self.assertTrue(violation.id.startswith("native-drc:"))
        self.assertIn("track_pad", violation.message)

    def test_detailed_drc_native_results_fail_closed(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        fail_closed_cases = {
            "incomplete_state": {
                "state": "incomplete", "failedItems": 0, "totalCount": 0, "violations": [],
            },
            "failed_items": {
                "state": "failed", "failedItems": 1, "totalCount": 1,
                "violations": [_native_violation()],
            },
            "count_mismatch": {
                "state": "failed", "failedItems": 0, "totalCount": 2,
                "violations": [_native_violation()],
            },
            "passed_with_violations": {
                "state": "passed", "failedItems": 0, "totalCount": 1,
                "violations": [_native_violation()],
            },
        }
        for label, value in fail_closed_cases.items():
            with self.subTest(label=label), mock.patch(_CLI_MODULE, return_value=_ok(value)):
                report = backend.detailed_drc(session, DrcProfile())
            self.assertFalse(report.complete)
            self.assertEqual(report.status, "INCOMPLETE_RESULT")
            self.assertTrue(report.errors)

    def test_export_testpoints_parses_csv_and_binds_the_snapshot(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        csv_text = (
            "Number,Net,X,Y,Layer,Hole Size\n"
            "1,GND,100,200,TopLayer,10\n"
        )
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok(_board_payload()), _ok({"csv": csv_text}),
        ]) as run:
            backend.read_board(session)
            report = backend.export_testpoints(session)

        self.assertTrue(report.complete)
        self.assertEqual(report.errors, ())
        self.assertEqual(len(report.entries), 1)
        entry = report.entries[0]
        self.assertEqual(entry.pad_id, "P1")
        self.assertEqual(entry.net, "GND")
        self.assertEqual(entry.layer, "TopLayer")
        self.assertEqual((entry.x, entry.y), (100.0, 200.0))
        export_payload = json.loads(run.call_args.args[0][9])
        self.assertEqual(export_payload["operation"], "export_testpoints")

    def test_export_testpoints_parses_native_center_xy_and_units(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        native_cases = {
            "center_mil": (
                _placed_board_payload("P9", -1095.0, 2000.0),
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,-1095 mil,2000 mil,TopLayer,10 mil\n",
                "P9", (-1095.0, 2000.0),
            ),
            "center_mm": (
                _placed_board_payload("P7", 1000.0, 100.0),
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,25.4 mm,2.54 mm,1,10 mil\n",
                "P7", (1000.0, 100.0),
            ),
        }
        for label, (payload, csv_text, pad_id, expected) in native_cases.items():
            with self.subTest(label=label), mock.patch(
                _CLI_MODULE, side_effect=[_ok(payload), _ok({"csv": csv_text})],
            ):
                backend.read_board(session)
                report = backend.export_testpoints(session)
            self.assertTrue(report.complete)
            self.assertEqual(report.errors, ())
            self.assertEqual(len(report.entries), 1)
            entry = report.entries[0]
            self.assertEqual(entry.pad_id, pad_id)
            self.assertEqual(entry.net, "GND")
            self.assertEqual(entry.layer, "TopLayer")
            self.assertAlmostEqual(entry.x, expected[0], places=4)
            self.assertAlmostEqual(entry.y, expected[1], places=4)

    def test_export_testpoints_fails_closed_for_unknown_columns_or_rows(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, return_value=_ok(_board_payload())):
            backend.read_board(session)

        header_cases = {
            "unknown_columns": (
                "Number,Net,UnknownX,UnknownY,Layer,Hole Size\n"
                "1,GND,100,200,TopLayer,10\n",
                "Unsupported testpoint CSV header",
            ),
            "missing_layer": (
                "Number,Net,X,Y,Hole Size\n1,GND,100,200,10\n",
                "Unsupported testpoint CSV header",
            ),
            "ambiguous_x_columns": (
                "Number,Net,X,Center X,Y,Layer\n"
                "1,GND,100,200,200,TopLayer\n",
                "duplicate/ambiguous column headers",
            ),
        }
        for label, (csv_text, expected) in header_cases.items():
            with self.subTest(label=label), mock.patch(
                _CLI_MODULE, return_value=_ok({"csv": csv_text}),
            ):
                report = backend.export_testpoints(session)
            self.assertFalse(report.complete)
            self.assertEqual(report.entries, ())
            self.assertTrue(any(expected in error for error in report.errors))

        row_cases = {
            "unparseable_coordinate": (
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,abc,200 mil,TopLayer,10\n",
                "Invalid testpoint coordinate",
            ),
            "non_finite_coordinate": (
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,1e999 mil,200 mil,TopLayer,10\n",
                "Non-finite testpoint coordinate",
            ),
            "malformed_row": (
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,100 mil\n",
                "Malformed testpoint CSV row",
            ),
            "unbound_coordinate": (
                "Number,Net,Center X,Center Y,Layer,Hole Size\n"
                "1,GND,999 mil,999 mil,TopLayer,10\n",
                "uniquely bound",
            ),
        }
        for label, (csv_text, expected) in row_cases.items():
            with self.subTest(label=label), mock.patch(
                _CLI_MODULE, return_value=_ok({"csv": csv_text}),
            ):
                report = backend.export_testpoints(session)
            self.assertFalse(report.complete)
            self.assertEqual(report.entries, ())
            self.assertTrue(any(expected in error for error in report.errors))

    def test_ratline_page_enforces_snapshot_binding_and_cursor_rules(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, return_value=_ok(_board_payload())):
            raw = backend.read_board(session)
        snapshot_id = normalize_raw_board(raw).snapshot_id
        net = NetRef(snapshot_id=snapshot_id, name="GND", id="net-gnd")

        page_one = {
            "ratlines": [{"id": "R1", "net": "GND", "start": [0, 0], "end": [10, 0]}],
            "next_cursor": "cursor-2",
            "complete": False,
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(page_one)) as run:
            first = backend.ratline_page(session, net, None)
        self.assertFalse(first.complete)
        self.assertEqual(first.next_cursor, "cursor-2")
        self.assertEqual(len(first.ratlines), 1)
        self.assertEqual(json.loads(run.call_args.args[0][9]), {
            "operation": "ratline_page", "pcbUuid": "pcb-alpha",
            "pcbName": "SyntheticBoard", "net": "GND", "cursor": None,
        })

        page_two = {"ratlines": [], "next_cursor": None, "complete": True}
        with mock.patch(_CLI_MODULE, return_value=_ok(page_two)):
            second = backend.ratline_page(session, net, "cursor-2")
        self.assertTrue(second.complete)
        self.assertIsNone(second.next_cursor)

        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaises(LcedaCliError):
                backend.ratline_page(
                    session, NetRef(snapshot_id="stale-snapshot", name="GND"), None,
                )
        run.assert_not_called()

        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaises(LcedaCliError):
                backend.ratline_page(
                    session, NetRef(snapshot_id=snapshot_id, name="VCC"), None,
                )
        run.assert_not_called()

        invalid_pages = {
            "incomplete_without_cursor": {
                "ratlines": [], "next_cursor": None, "complete": False,
            },
            "incomplete_cursor_not_advancing": {
                "ratlines": [], "next_cursor": "cursor-2", "complete": False,
            },
            "complete_with_cursor": {
                "ratlines": [], "next_cursor": "cursor-3", "complete": True,
            },
            "foreign_net": {
                "ratlines": [{"id": "R2", "net": "VCC", "start": [0, 0], "end": [1, 0]}],
                "next_cursor": "cursor-3", "complete": False,
            },
        }
        for label, page in invalid_pages.items():
            with self.subTest(label=label), mock.patch(_CLI_MODULE, return_value=_ok(page)):
                with self.assertRaises(LcedaCliError):
                    backend.ratline_page(session, net, "cursor-2")


if __name__ == "__main__":
    unittest.main()
