"""Contract tests for the official ``lceda-pro`` CLI adapter."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import boardbringup.eda.lceda_cli as lceda_cli
from boardbringup.eda.lceda_cli import (
    LcedaCliBackend,
    LcedaCliError,
    parse_cli_json,
    source_sha256,
    stage_readonly_copy,
    stage_writable_copy,
)
from boardbringup.eda.ports import (
    DrcProfile,
    EDABackend,
    EditorSession,
    NetRef,
    Readback,
    SilkscreenWrite,
    StagedProject,
    ValidatedWritePlan,
    WriteReceipt,
)
from boardbringup.ir.models import BoardSelector, IrTestPoint, IrTrack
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


def _dual_layer_board_payload() -> dict[str, object]:
    payload = _board_payload()
    payload["nets"] = [
        {"name": "GND", "id": "net-gnd", "pad_ids": ["P1"]},
        {"name": "VCC", "id": "net-vcc", "pad_ids": ["P2"]},
    ]
    payload["pads"] = [
        {
            "id": "P1", "number": "1", "net": "GND", "layer": "TopLayer",
            "x": 100.0, "y": 200.0, "width": 40.0, "height": 40.0,
            "hole_diameter": 0.0, "pad_type": "TEST",
        },
        {
            "id": "P2", "number": "2", "net": "VCC", "layer": "BottomLayer",
            "x": 150.0, "y": 220.0, "width": 40.0, "height": 40.0,
            "hole_diameter": 0.0, "pad_type": "TEST",
        },
    ]
    payload["testpoints"] = [
        {
            "id": "TP1", "pad_id": "P1", "net": "GND", "layer": "TopLayer",
            "x": 100.0, "y": 200.0, "pad_type": "TEST",
        },
        {
            "id": "TP2", "pad_id": "P2", "net": "VCC", "layer": "BottomLayer",
            "x": 150.0, "y": 220.0, "pad_type": "TEST",
        },
    ]
    return payload


def _native_pad(
    pad_id: str, x: float, y: float, *, net: str = "GND", layer: str = "TopLayer",
    pad_type: str = "TEST", hole_diameter: float = 0.0,
    width: float = 40.0, height: float = 40.0,
) -> dict[str, object]:
    return {
        "id": pad_id, "net": net, "layer": layer, "x": x, "y": y,
        "width": width, "height": height, "hole_diameter": hole_diameter, "pad_type": pad_type,
    }


def _native_testpoint(
    pad_id: str, x: float, y: float, *, net: str = "GND", layer: str = "TopLayer",
) -> dict[str, object]:
    return {
        "id": f"tp:{pad_id}", "pad_id": pad_id, "net": net, "layer": layer,
        "x": x, "y": y, "pad_type": "TEST",
    }


def _native_track(
    track_id: str, start: tuple[float, float], end: tuple[float, float], *,
    net: str = "GND", layer: str = "TopLayer", width: float = 10.0,
) -> dict[str, object]:
    return {
        "id": track_id, "net": net, "layer": layer,
        "start": [start[0], start[1]], "end": [end[0], end[1]], "width": width,
    }


def _native_silk(
    silk_id: str, text: str, x: float, y: float, *, height: float = 40.0,
    layer: str = "TopSilkscreen",
) -> dict[str, object]:
    return {"id": silk_id, "text": text, "layer": layer, "x": x, "y": y, "height": height}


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
        self.assertTrue(capabilities.write_testpoints)
        self.assertTrue(capabilities.write_short_branches)
        self.assertTrue(capabilities.write_silkscreen)
        self.assertTrue(capabilities.persistent_readback)
        self.assertFalse(capabilities.via_mask_opening)
        self.assertFalse(capabilities.bottom_placement)
        self.assertFalse(capabilities.pour_rebuild)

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

    def test_list_user_sessions_probes_a_pathless_local_project(self) -> None:
        team_root = self.root / "LocalTeam"
        project_dir = team_root / "DemoBoard"
        project_dir.mkdir(parents=True)
        (project_dir / "DemoBoard.eprj3").write_bytes(b"synthetic folder project")
        records = [{
            "status": "alive",
            "origin": "user",
            "sessionId": "sess-probe",
            "path": None,
            "title": "Demo | 嘉立创EDA(专业版) - V4.1.100",
        }]
        probe_value = {
            "uuid": "uuid-123",
            "friendlyName": "DemoBoard",
            "name": "/DemoBoard",
            "teamUuid": str(team_root),
        }
        backend = self._backend()
        with mock.patch.object(
            backend, "session_list", return_value={"ok": True, "value": records},
        ), mock.patch.object(
            backend, "_command", return_value={"ok": True, "value": probe_value},
        ) as command:
            sessions = backend.list_user_sessions()

        self.assertEqual(len(sessions), 1)
        record = sessions[0]
        self.assertIs(record.get("importable"), True)
        self.assertEqual(record.get("storage"), "local")
        self.assertEqual(record.get("kind"), "dir")
        self.assertEqual(record.get("project_uuid"), "uuid-123")
        self.assertEqual(Path(str(record.get("path"))), project_dir.resolve())
        arguments = command.call_args.args[0]
        self.assertEqual(arguments[0], "invoke")
        self.assertEqual(arguments[arguments.index("--ext-uuid") + 1], "eda")
        bridge = arguments[arguments.index("--code-file") + 1]
        self.assertTrue(bridge.endswith("probe_user_project.js"))

    def test_list_user_sessions_probes_a_pathless_single_file_eprj2(self) -> None:
        team_root = self.root / "LocalTeam"
        team_root.mkdir(parents=True)
        project_file = team_root / "SingleFileBoard.eprj2"
        project_file.write_bytes(b"SQLite format 3\x00")
        records = [{
            "status": "alive",
            "origin": "user",
            "sessionId": "sess-eprj2",
            "path": None,
            "title": "SingleFileBoard | 嘉立创EDA(专业版) - V4.1.100",
        }]
        probe_value = {
            "uuid": "uuid-eprj2-1",
            "friendlyName": "SingleFileBoard",
            "name": "/SingleFileBoard",
            "teamUuid": str(team_root),
        }
        backend = self._backend()
        with mock.patch.object(
            backend, "session_list", return_value={"ok": True, "value": records},
        ), mock.patch.object(
            backend, "_command", return_value={"ok": True, "value": probe_value},
        ):
            sessions = backend.list_user_sessions()

        self.assertEqual(len(sessions), 1)
        record = sessions[0]
        self.assertIs(record.get("importable"), True)
        self.assertEqual(record.get("storage"), "local")
        self.assertEqual(record.get("kind"), "file")
        self.assertEqual(record.get("project_uuid"), "uuid-eprj2-1")
        self.assertEqual(Path(str(record.get("path"))), project_file.resolve())

    def test_list_user_sessions_rejects_unsafe_project_names(self) -> None:
        team_root = self.root / "LocalTeam"
        project_dir = team_root / "DemoBoard"
        project_dir.mkdir(parents=True)
        (project_dir / "DemoBoard.eprj3").write_bytes(b"synthetic folder project")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "outside.eprj3").write_bytes(b"outside project")

        backend = self._backend()
        for name in ("/../outside", "../outside", "Demo:Board"):
            with self.subTest(name=name):
                records = [{
                    "status": "alive",
                    "origin": "user",
                    "sessionId": "sess-probe",
                    "path": None,
                    "title": "Demo",
                }]
                probe_value = {
                    "uuid": "uuid-outside",
                    "friendlyName": "DemoBoard",
                    "name": name,
                    "teamUuid": str(team_root),
                }
                with mock.patch.object(
                    backend, "session_list", return_value={"ok": True, "value": records},
                ), mock.patch.object(
                    backend, "_command", return_value={"ok": True, "value": probe_value},
                ):
                    sessions = backend.list_user_sessions()
                self.assertEqual(sessions, [])
                self.assertNotIn(str(outside.resolve()), repr(sessions))

    def test_list_user_sessions_keeps_cloud_projects_visible(self) -> None:
        records = [{
            "status": "alive",
            "origin": "user",
            "sessionId": "sess-cloud",
            "path": None,
            "title": "CloudBoard | 嘉立创EDA(专业版)",
        }]
        probe_value = {
            "uuid": "uuid-cloud-1",
            "friendlyName": "CloudBoard",
            "name": "/CloudBoard",
            "teamUuid": "cloud-team-uuid",
        }
        backend = self._backend()
        with mock.patch.object(
            backend, "session_list", return_value={"ok": True, "value": records},
        ), mock.patch.object(
            backend, "_command", return_value={"ok": True, "value": probe_value},
        ):
            sessions = backend.list_user_sessions()

        self.assertEqual(len(sessions), 1)
        record = sessions[0]
        self.assertIs(record.get("importable"), False)
        self.assertEqual(record.get("kind"), "cloud")
        self.assertEqual(record.get("storage"), "cloud")
        self.assertEqual(record.get("path"), "")
        self.assertEqual(record.get("project_uuid"), "uuid-cloud-1")
        note = record.get("note")
        self.assertIsInstance(note, str)
        if not isinstance(note, str):
            self.fail("cloud session note must be text")
        self.assertIn("云端", note)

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

    def test_stage_writable_copy_creates_independent_verified_copy(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        source = self.root / "Source.eprj3"
        source.write_bytes(b"synthetic writable project bytes")
        fingerprint = source_sha256(source)
        selector = BoardSelector(board_name="SyntheticBoard")
        staged, cleanup = stage_writable_copy(source, selector, base_dir=staging)
        try:
            self.assertEqual(staged.source_path, source.resolve())
            self.assertNotEqual(staged.source_path, staged.staged_path)
            self.assertTrue(staged.staged_path.is_file())
            self.assertEqual(staged.staged_path.read_bytes(), source.read_bytes())
            self.assertEqual(staged.source_sha256, fingerprint)
            self.assertEqual(source_sha256(staged.staged_path), fingerprint)
            self.assertEqual(staged.selector, selector)
            temporary = staged.staged_path.parent
            self.assertEqual(temporary.parent, staging.resolve())
            staged.staged_path.write_bytes(b"modified copy bytes")
            self.assertEqual(source.read_bytes(), b"synthetic writable project bytes")
        finally:
            warnings = cleanup()
        self.assertEqual(warnings, ())
        self.assertFalse(temporary.exists())
        self.assertEqual(source_sha256(source), fingerprint)

    def test_open_target_and_writable_staging_preserve_eprj3_projects(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        project = self.root / "ManifestProject"
        pcb_dir = project / "pcb"
        pcb_dir.mkdir(parents=True)
        manifest = project / f"{project.name}.eprj3"
        manifest.write_text(
            json.dumps({"name": project.name, "format": "folder"}), encoding="utf-8",
        )
        board = pcb_dir / "Board1.epcb2"
        board.write_text('{"type":"DOCHEAD"}||{"docType":"PCB"}\n', encoding="utf-8")
        fingerprint = source_sha256(project)
        board_bytes = board.read_bytes()

        self.assertEqual(lceda_cli._resolve_open_target(project), manifest)
        self.assertEqual(lceda_cli._resolve_open_target(manifest), manifest)
        self.assertEqual(lceda_cli._resolve_open_target(pcb_dir), pcb_dir)

        staged, cleanup = stage_writable_copy(manifest, base_dir=staging)
        try:
            self.assertEqual(staged.source_path, project.resolve())
            self.assertTrue(staged.staged_path.is_dir())
            self.assertEqual(staged.staged_path.name, project.name)
            self.assertNotEqual(staged.staged_path, project.resolve())
            self.assertTrue((staged.staged_path / f"{project.name}.eprj3").is_file())
            self.assertEqual(
                (staged.staged_path / "pcb" / "Board1.epcb2").read_bytes(),
                board.read_bytes(),
            )
            self.assertEqual(staged.source_sha256, fingerprint)
            self.assertEqual(source_sha256(staged.staged_path), fingerprint)
            self.assertEqual(
                lceda_cli._resolve_open_target(staged.staged_path),
                staged.staged_path / f"{project.name}.eprj3",
            )
            temporary = staged.staged_path.parent
            staged.staged_path.joinpath("pcb", "Board1.epcb2").write_bytes(b"edited copy")
        finally:
            warnings = cleanup()
        self.assertEqual(warnings, ())
        self.assertFalse(temporary.exists())
        self.assertEqual(source_sha256(project), fingerprint)
        self.assertEqual(board.read_bytes(), board_bytes)

    def test_stage_writable_copy_detects_source_tampering_during_cleanup(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        source = self.root / "Source.eprj2"
        source.write_bytes(b"original writable bytes")
        staged, cleanup = stage_writable_copy(source, base_dir=staging)
        temporary = staged.staged_path.parent
        source.write_bytes(b"tampered writable bytes")
        with self.assertRaises(LcedaCliError):
            cleanup()
        self.assertFalse(temporary.exists())
        self.assertEqual(source.read_bytes(), b"tampered writable bytes")
        self.assertFalse(staged.staged_path.exists())

    def test_stage_writable_copy_warns_when_staging_removal_keeps_failing(self) -> None:
        staging = self.root / "staging"
        staging.mkdir()
        source = self.root / "Source.eprj3"
        source.write_bytes(b"locked staging bytes")
        staged, cleanup = stage_writable_copy(source, base_dir=staging)
        temporary = staged.staged_path.parent
        with mock.patch(
            "boardbringup.eda.lceda_cli.shutil.rmtree",
            side_effect=OSError("staging handle is still open"),
        ), mock.patch("boardbringup.eda.lceda_cli.time.sleep") as sleep:
            warnings = cleanup()
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(len(warnings), 1)
        self.assertIn("Writable staging cleanup warning", warnings[0])
        self.assertIn("remains after 4 attempts", warnings[0])
        self.assertIn("staging handle is still open", warnings[0])
        self.assertTrue(temporary.exists())
        self.assertEqual(source_sha256(source), staged.source_sha256)
        shutil.rmtree(temporary)
        self.assertFalse(temporary.exists())

    def _prepared_backend(self) -> tuple[LcedaCliBackend, EditorSession, str]:
        project = self._project()
        backend = self._backend()
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok({"sessionId": "sess-1"}), _ok(_board_payload()),
        ]):
            session = backend.open(project, writable=True)
            raw = backend.read_board(session)
        return backend, session, normalize_raw_board(raw).snapshot_id

    def _write_plan(self, snapshot_id: str) -> ValidatedWritePlan:
        net = NetRef(snapshot_id=snapshot_id, name="GND", id="net-gnd")
        point = IrTestPoint(
            id="tp:PAD-9", pad_id="PAD-9", net="GND", layer="TopLayer",
            x=300.0, y=250.0, pad_type="TEST",
        )
        track = IrTrack(
            id="TRK-9", net="GND", layer="TopLayer",
            start=(300.0, 250.0), end=(300.0, 315.0), width=10.0,
        )
        silk = SilkscreenWrite(
            id="SILK-9", text="TP1", layer="TopSilkscreen", x=300.0, y=180.0, height=40.0,
        )
        return ValidatedWritePlan(
            plan_id="plan-1", snapshot_id=snapshot_id, nets=(net,), testpoints=(point,),
            tracks=(track,), silkscreen=(silk,), evidence_ids=(f"{snapshot_id}:tracks:T1",),
        )

    def test_apply_rejects_a_read_only_session_without_invoking_the_cli(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project, writable=False)
        plan = ValidatedWritePlan(
            plan_id="plan-readonly", snapshot_id="stale-snapshot", evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "read-only"):
                backend.apply(session, plan)
        run.assert_not_called()

    def test_apply_rejects_missing_or_mismatched_snapshots_and_bad_plans(self) -> None:
        backend, session, snapshot_id = self._prepared_backend()
        point = IrTestPoint(
            id="tp:PAD-9", pad_id="PAD-9", net="GND", layer="TopLayer",
            x=300.0, y=250.0, pad_type="TEST",
        )
        unknown_session = EditorSession(
            session_id="sess-missing", project=session.project, writable=True, pcb_uuid="pcb-alpha",
        )
        missing_snapshot = ValidatedWritePlan(
            plan_id="plan-missing", snapshot_id=snapshot_id, testpoints=(point,),
            evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "not bound"):
                backend.apply(unknown_session, missing_snapshot)
        run.assert_not_called()

        stale_plan = ValidatedWritePlan(
            plan_id="plan-stale", snapshot_id="stale-snapshot", testpoints=(point,),
            evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "not bound"):
                backend.apply(session, stale_plan)
        run.assert_not_called()

        empty_plan = ValidatedWritePlan(
            plan_id="plan-empty", snapshot_id=snapshot_id, evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "at least one primitive"):
                backend.apply(session, empty_plan)
        run.assert_not_called()

        unknown_net_plan = ValidatedWritePlan(
            plan_id="plan-unknown-net", snapshot_id=snapshot_id,
            nets=(NetRef(snapshot_id=snapshot_id, name="VCC"),),
            testpoints=(point,), evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "network reference does not exist"):
                backend.apply(session, unknown_net_plan)
        run.assert_not_called()

        unknown_primitive_plan = ValidatedWritePlan(
            plan_id="plan-unknown-primitive", snapshot_id=snapshot_id,
            testpoints=(point.model_copy(update={"net": "VCC"}),),
            evidence_ids=("evidence",),
        )
        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "target network does not exist"):
                backend.apply(session, unknown_primitive_plan)
        run.assert_not_called()

    def test_apply_writes_the_validated_plan_and_returns_a_receipt(self) -> None:
        backend, session, snapshot_id = self._prepared_backend()
        plan = self._write_plan(snapshot_id)
        native = {
            "created_ids": ["PAD-9", "TRK-9", "SILK-9"],
            "testpoints": [_native_testpoint("PAD-9", 300.05, 250.0)],
            "tracks": [_native_track("TRK-9", (300.0, 250.0), (300.0, 315.04), width=10.06)],
            "silkscreen": [_native_silk("SILK-9", "TP1", 300.0, 180.06, height=40.05)],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(native)) as run:
            receipt = backend.apply(session, plan)

        self.assertIsInstance(receipt, WriteReceipt)
        self.assertEqual(receipt.plan_id, "plan-1")
        self.assertEqual(receipt.snapshot_id, snapshot_id)
        self.assertEqual(receipt.created_ids, ("PAD-9", "TRK-9", "SILK-9"))
        self.assertEqual(receipt.evidence_ids, plan.evidence_ids)
        self.assertEqual(len(receipt.testpoints), 1)
        self.assertEqual(receipt.testpoints[0].pad_type, "TEST")
        self.assertAlmostEqual(receipt.testpoints[0].x, 300.05, places=4)
        self.assertEqual(len(receipt.tracks), 1)
        self.assertAlmostEqual(receipt.tracks[0].width, 10.06, places=4)
        self.assertEqual(len(receipt.silkscreen), 1)
        self.assertAlmostEqual(receipt.silkscreen[0].height, 40.05, places=4)

        invoke_argv = run.call_args.args[0]
        self.assertEqual(invoke_argv[1], "invoke")
        payload = json.loads(invoke_argv[9])
        self.assertEqual(payload["operation"], "apply_write_plan")
        self.assertEqual(payload["plan"]["plan_id"], "plan-1")
        self.assertEqual(len(payload["plan"]["testpoints"]), 1)
        self.assertEqual(len(payload["plan"]["tracks"]), 1)
        self.assertEqual(len(payload["plan"]["silkscreen"]), 1)

    def test_apply_fails_closed_when_native_results_drift_beyond_tolerance(self) -> None:
        backend, session, snapshot_id = self._prepared_backend()
        plan = self._write_plan(snapshot_id)
        native = {
            "created_ids": ["PAD-9", "TRK-9", "SILK-9"],
            "testpoints": [_native_testpoint("PAD-9", 300.5, 250.0)],
            "tracks": [_native_track("TRK-9", (300.0, 250.0), (300.0, 315.04), width=10.06)],
            "silkscreen": [_native_silk("SILK-9", "TP1", 300.0, 180.06, height=40.05)],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(native)):
            with self.assertRaisesRegex(LcedaCliError, "does not match the plan"):
                backend.apply(session, plan)

        mismatched_counts = {
            "created_ids": ["PAD-9"],
            "testpoints": [_native_testpoint("PAD-9", 300.0, 250.0)],
            "tracks": [], "silkscreen": [],
        }
        # A failed native batch still leaves the session dirty, so refresh the
        # snapshot before applying another plan; applying twice is rejected.
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok(_board_payload()), _ok(mismatched_counts),
        ]):
            backend.read_board(session)
            with self.assertRaisesRegex(LcedaCliError, "counts do not match"):
                backend.apply(session, plan)

    def _clean_native_write_result(self) -> dict[str, object]:
        return {
            "created_ids": ["PAD-9", "TRK-9", "SILK-9"],
            "testpoints": [_native_testpoint("PAD-9", 300.0, 250.0)],
            "tracks": [_native_track("TRK-9", (300.0, 250.0), (300.0, 315.0), width=10.0)],
            "silkscreen": [_native_silk("SILK-9", "TP1", 300.0, 180.0, height=40.0)],
        }

    def test_apply_refuses_a_dirty_session_until_read_board_refreshes_it(self) -> None:
        backend, session, snapshot_id = self._prepared_backend()
        plan = self._write_plan(snapshot_id)
        native = self._clean_native_write_result()

        with mock.patch(_CLI_MODULE, return_value=_ok(native)) as run:
            receipt = backend.apply(session, plan)
        self.assertEqual(receipt.plan_id, "plan-1")
        self.assertEqual(run.call_count, 1)

        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "Session snapshot is stale after writes"):
                backend.apply(session, plan)
        run.assert_not_called()

        with mock.patch(_CLI_MODULE, side_effect=[
            _ok(_board_payload()), _ok(native),
        ]) as run:
            raw = backend.read_board(session)
            refreshed = backend.apply(session, plan)
        self.assertEqual(raw.completeness, "full")
        self.assertEqual(refreshed.plan_id, "plan-1")
        self.assertEqual(run.call_count, 2)

        with mock.patch(_CLI_MODULE) as run:
            with self.assertRaisesRegex(LcedaCliError, "Session snapshot is stale after writes"):
                backend.apply(session, plan)
        run.assert_not_called()

    def test_apply_propagates_pad_diameter_and_rejects_pad_geometry_drift(self) -> None:
        backend, session, snapshot_id = self._prepared_backend()
        plan = self._write_plan(snapshot_id).model_copy(update={"pad_diameter_mil": 55.0})
        native = self._clean_native_write_result()
        native["pads"] = [_native_pad("PAD-9", 300.0, 250.0, width=55.05, height=55.05)]

        with mock.patch(_CLI_MODULE, return_value=_ok(native)) as run:
            receipt = backend.apply(session, plan)
        self.assertEqual(receipt.pad_diameter_mil, 55.0)
        payload = json.loads(run.call_args.args[0][9])
        self.assertEqual(payload["padDiameterMil"], 55.0)
        self.assertEqual(payload["plan"]["pad_diameter_mil"], 55.0)

        drifted = dict(native)
        drifted["pads"] = [_native_pad("PAD-9", 300.0, 250.0, width=55.12, height=55.0)]
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok(_board_payload()), _ok(drifted),
        ]):
            backend.read_board(session)
            with self.assertRaisesRegex(LcedaCliError, "pad geometry does not match the plan"):
                backend.apply(session, plan)

        receipt_with_diameter = self._receipt().model_copy(update={"pad_diameter_mil": 55.0})
        accepted_payload = self._readback_payload()
        accepted_payload["pads"] = [_native_pad("PAD-9", 300.02, 250.0, width=55.05, height=55.05)]
        with mock.patch(_CLI_MODULE, return_value=_ok(accepted_payload)):
            accepted = backend.readback(session, receipt_with_diameter)
        self.assertTrue(accepted.complete)
        self.assertEqual(accepted.errors, ())
        self.assertEqual(len(accepted.pads), 1)

        rejected_payload = self._readback_payload()
        rejected_payload["pads"] = [_native_pad("PAD-9", 300.02, 250.0, width=55.12, height=55.0)]
        with mock.patch(_CLI_MODULE, return_value=_ok(rejected_payload)):
            rejected = backend.readback(session, receipt_with_diameter)
        self.assertFalse(rejected.complete)
        self.assertEqual(rejected.pads, ())
        self.assertTrue(any(
            "Persistent TEST pad does not match the receipt" in error for error in rejected.errors
        ))

    def test_large_plans_and_receipts_are_chunked_into_bounded_invocations(self) -> None:
        limit = 600
        backend, session, snapshot_id = self._prepared_backend()
        plan = self._bulk_plan(snapshot_id)
        apply_calls: list[tuple[str, int]] = []
        readback_calls: list[tuple[str, int]] = []
        runner = self._chunk_runner(apply_calls, readback_calls)

        with mock.patch.object(lceda_cli, "_MAX_PRIMITIVE_ARGS_LENGTH", limit), mock.patch(
            _CLI_MODULE, side_effect=runner,
        ):
            receipt = backend.apply(session, plan)
            readback = backend.readback(session, receipt)

        self.assertIsInstance(receipt, WriteReceipt)
        self.assertEqual(receipt.plan_id, "bulk-plan")
        self.assertEqual(receipt.snapshot_id, snapshot_id)
        self.assertEqual(receipt.evidence_ids, plan.evidence_ids)
        self.assertEqual(
            {point.id for point in receipt.testpoints}, {point.id for point in plan.testpoints},
        )
        self.assertEqual(
            {track.id for track in receipt.tracks}, {track.id for track in plan.tracks},
        )
        self.assertEqual(
            {silk.id for silk in receipt.silkscreen}, {silk.id for silk in plan.silkscreen},
        )
        self.assertEqual(len(receipt.created_ids), 14)

        self.assertIsInstance(readback, Readback)
        self.assertTrue(readback.complete)
        self.assertEqual(readback.errors, ())
        self.assertEqual(readback.snapshot_id, snapshot_id)
        self.assertEqual(len(readback.pads), len(plan.testpoints))
        self.assertEqual(len(readback.testpoints), len(plan.testpoints))
        self.assertEqual(len(readback.tracks), len(plan.tracks))
        self.assertEqual(len(readback.silkscreen), len(plan.silkscreen))

        self.assertGreater(len(apply_calls), 1)
        self.assertGreater(len(readback_calls), 1)
        order = {"tracks": 0, "testpoints": 1, "silkscreen": 2}
        for label, calls, key in (
            ("apply", apply_calls, "plan"), ("readback", readback_calls, "receipt"),
        ):
            with self.subTest(label=label):
                self.assertTrue(all(size <= limit for _, size in calls), calls)
                fields = [self._batch_field(arg_text, key) for arg_text, _ in calls]
                self.assertEqual(fields, sorted(fields, key=order.__getitem__))
                for field in ("tracks", "testpoints", "silkscreen"):
                    self.assertGreaterEqual(fields.count(field), 2, (label, fields))

    def _bulk_plan(
        self, snapshot_id: str, *, tracks: int = 5, testpoints: int = 5, silkscreen: int = 4,
    ) -> ValidatedWritePlan:
        net = NetRef(snapshot_id=snapshot_id, name="GND", id="net-gnd")
        points = tuple(
            IrTestPoint(
                id=f"tp:BULK-TP-{index}", pad_id=f"BULK-TP-{index}", net="GND",
                layer="TopLayer", x=400.0 + index * 20.0, y=300.0, pad_type="TEST",
            )
            for index in range(testpoints)
        )
        track_records = tuple(
            IrTrack(
                id=f"BULK-TRK-{index}", net="GND", layer="TopLayer",
                start=(400.0 + index * 20.0, 300.0),
                end=(400.0 + index * 20.0, 360.0), width=10.0,
            )
            for index in range(tracks)
        )
        silk_records = tuple(
            SilkscreenWrite(
                id=f"BULK-SILK-{index}", text=f"TP{index}", layer="TopSilkscreen",
                x=400.0 + index * 20.0, y=260.0, height=40.0,
            )
            for index in range(silkscreen)
        )
        return ValidatedWritePlan(
            plan_id="bulk-plan", snapshot_id=snapshot_id, nets=(net,),
            testpoints=points, tracks=track_records, silkscreen=silk_records,
            evidence_ids=(f"{snapshot_id}:tracks:BULK-TRK-0",),
        )

    def _chunk_runner(
        self, apply_calls: list[tuple[str, int]], readback_calls: list[tuple[str, int]],
    ) -> Callable[..., subprocess.CompletedProcess[str]]:
        def runner(arguments: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            args_text = arguments[9]
            payload = json.loads(args_text)
            size = len(args_text.encode("utf-16-le")) // 2
            if payload["operation"] == "readback_receipt":
                readback_calls.append((args_text, size))
                wire = payload["receipt"]
                testpoints = list(wire["testpoints"])
                diameter = wire["pad_diameter_mil"]
                return _ok({
                    "pads": [
                        _native_pad(
                            point["pad_id"], point["x"], point["y"], net=point["net"],
                            layer=point["layer"], width=diameter, height=diameter,
                        )
                        for point in testpoints
                    ],
                    "testpoints": testpoints,
                    "tracks": list(wire["tracks"]),
                    "silkscreen": list(wire["silkscreen"]),
                    "missing_ids": [], "errors": [], "complete": True,
                })
            apply_calls.append((args_text, size))
            wire = payload["plan"]
            testpoints = list(wire["testpoints"])
            tracks = list(wire["tracks"])
            silkscreen = list(wire["silkscreen"])
            diameter = wire["pad_diameter_mil"]
            return _ok({
                "created_ids": (
                    [point["pad_id"] for point in testpoints]
                    + [track["id"] for track in tracks]
                    + [silk["id"] for silk in silkscreen]
                ),
                "testpoints": testpoints,
                "tracks": tracks,
                "silkscreen": silkscreen,
                "pads": [
                    _native_pad(
                        point["pad_id"], point["x"], point["y"], net=point["net"],
                        layer=point["layer"], width=diameter, height=diameter,
                    )
                    for point in testpoints
                ],
            })
        return runner

    def _batch_field(self, args_text: str, key: str) -> str:
        payload = json.loads(args_text)
        wire = payload[key]
        nonempty = [field for field in ("tracks", "testpoints", "silkscreen") if wire[field]]
        self.assertEqual(len(nonempty), 1, f"expected exactly one primitive family: {nonempty}")
        return nonempty[0]

    def _receipt(self, snapshot_id: str = "snap-1") -> WriteReceipt:
        point = IrTestPoint(
            id="tp:PAD-9", pad_id="PAD-9", net="GND", layer="TopLayer",
            x=300.0, y=250.0, pad_type="TEST",
        )
        track = IrTrack(
            id="TRK-9", net="GND", layer="TopLayer",
            start=(300.0, 250.0), end=(300.0, 315.0), width=10.0,
        )
        silk = SilkscreenWrite(
            id="SILK-9", text="TP1", layer="TopSilkscreen", x=300.0, y=180.0, height=40.0,
        )
        return WriteReceipt(
            plan_id="plan-1", snapshot_id=snapshot_id,
            created_ids=("PAD-9", "TRK-9", "SILK-9"), testpoints=(point,),
            tracks=(track,), silkscreen=(silk,), evidence_ids=("evidence",),
        )

    def _readback_payload(self) -> dict[str, object]:
        return {
            "pads": [_native_pad("PAD-9", 300.02, 250.0)],
            "testpoints": [_native_testpoint("PAD-9", 300.0, 250.0)],
            "tracks": [_native_track("TRK-9", (300.0, 250.0), (300.0, 315.0))],
            "silkscreen": [_native_silk("SILK-9", "TP1", 300.0, 180.0)],
            "missing_ids": [], "errors": [], "complete": True,
        }

    def test_readback_verifies_persistent_receipt_primitives(self) -> None:
        backend = self._backend()
        session = self._session(self._project())
        receipt = self._receipt()
        with mock.patch(_CLI_MODULE, return_value=_ok(self._readback_payload())) as run:
            result = backend.readback(session, receipt)

        self.assertIsInstance(result, Readback)
        self.assertTrue(result.complete)
        self.assertEqual(result.snapshot_id, "snap-1")
        self.assertEqual(result.errors, ())
        self.assertEqual(result.missing_ids, ())
        self.assertEqual(len(result.pads), 1)
        self.assertEqual(result.pads[0].pad_type, "TEST")
        self.assertEqual(result.pads[0].hole_diameter, 0.0)
        self.assertEqual(result.pads[0].net, "GND")
        self.assertEqual(result.pads[0].layer, "TopLayer")
        self.assertAlmostEqual(result.pads[0].x, 300.02, places=4)
        self.assertEqual(len(result.testpoints), 1)
        self.assertEqual(result.testpoints[0].id, "tp:PAD-9")
        self.assertEqual(result.testpoints[0].layer, "TopLayer")
        self.assertEqual(len(result.tracks), 1)
        self.assertEqual(len(result.silkscreen), 1)

        invoke_argv = run.call_args.args[0]
        payload = json.loads(invoke_argv[9])
        self.assertEqual(payload["operation"], "readback_receipt")
        self.assertEqual(payload["receipt"]["plan_id"], "plan-1")

    def test_readback_marks_incomplete_missing_mistyped_or_drifted_primitives(self) -> None:
        backend = self._backend()
        session = self._session(self._project())
        receipt = self._receipt()
        base = self._readback_payload()

        missing_payload = dict(base)
        missing_payload["pads"] = []
        missing_payload["testpoints"] = []
        missing_payload["missing_ids"] = ["PAD-9"]
        with mock.patch(_CLI_MODULE, return_value=_ok(missing_payload)):
            missing = backend.readback(session, receipt)
        self.assertFalse(missing.complete)
        self.assertIn("PAD-9", missing.missing_ids)
        self.assertEqual(len(missing.tracks), 1)
        self.assertEqual(len(missing.silkscreen), 1)

        mistyped_payload = dict(base)
        mistyped_payload["pads"] = [
            _native_pad("PAD-9", 300.0, 250.0, pad_type="SMD", hole_diameter=12.0),
        ]
        with mock.patch(_CLI_MODULE, return_value=_ok(mistyped_payload)):
            mistyped = backend.readback(session, receipt)
        self.assertFalse(mistyped.complete)
        self.assertTrue(mistyped.errors)
        self.assertIn("does not match the receipt", mistyped.errors[0])

        drifted_payload = dict(base)
        drifted_payload["pads"] = [_native_pad("PAD-9", 300.6, 250.0)]
        drifted_payload["testpoints"] = [_native_testpoint("PAD-9", 300.6, 250.0)]
        with mock.patch(_CLI_MODULE, return_value=_ok(drifted_payload)):
            drifted = backend.readback(session, receipt)
        self.assertFalse(drifted.complete)
        self.assertTrue(any("does not match the receipt" in error for error in drifted.errors))

        incomplete_payload = dict(base)
        incomplete_payload["complete"] = False
        with mock.patch(_CLI_MODULE, return_value=_ok(incomplete_payload)):
            incomplete = backend.readback(session, receipt)
        self.assertFalse(incomplete.complete)
        self.assertTrue(any("explicitly incomplete" in error for error in incomplete.errors))

        with mock.patch(_CLI_MODULE, return_value=_fail("readback failed")):
            failed = backend.readback(session, receipt)
        self.assertFalse(failed.complete)
        self.assertEqual(failed.testpoints, ())
        self.assertEqual(set(failed.missing_ids), {"PAD-9", "TRK-9", "SILK-9"})
        self.assertTrue(failed.errors)

    def test_export_testpoints_binds_canvas_positions_and_layer_aliases(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        csv_text = (
            "TestPoint,Net,PadId,X,Y,Layer\n"
            "TP1,GND,P1,500.14,600.10,Top Layer\n"
            "TP2,VCC,P2,899.90,1000.00,Bottom Layer\n"
        )
        with mock.patch(_CLI_MODULE, side_effect=[
            _ok(_dual_layer_board_payload()),
            _ok({
                "csv": csv_text,
                "pad_canvas_positions": {"P1": [500.0, 600.0], "P2": [900.0, 1000.0]},
            }),
        ]) as run:
            backend.read_board(session)
            report = backend.export_testpoints(session)

        self.assertTrue(report.complete)
        self.assertEqual(report.errors, ())
        self.assertEqual([entry.pad_id for entry in report.entries], ["P1", "P2"])
        entries = {entry.pad_id: entry for entry in report.entries}
        self.assertEqual(entries["P1"].net, "GND")
        self.assertEqual(entries["P1"].layer, "TopLayer")
        self.assertEqual(entries["P1"].name, "TP1")
        self.assertAlmostEqual(entries["P1"].x, 500.14, places=4)
        self.assertAlmostEqual(entries["P1"].y, 600.10, places=4)
        self.assertEqual(entries["P2"].net, "VCC")
        self.assertEqual(entries["P2"].layer, "BottomLayer")
        self.assertAlmostEqual(entries["P2"].x, 899.90, places=4)
        self.assertAlmostEqual(entries["P2"].y, 1000.0, places=4)
        self.assertEqual(json.loads(run.call_args.args[0][9])["operation"], "export_testpoints")

    def test_export_testpoints_stays_compatible_without_canvas_positions(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, side_effect=[_ok(_dual_layer_board_payload())]):
            backend.read_board(session)

        snapshot_csv = (
            "TestPoint,Net,PadId,X,Y,Layer\n"
            "TP1,GND,P1,100.0,200.0,Top Layer\n"
            "TP2,VCC,P2,150.0,220.0,Bottom Layer\n"
        )
        with mock.patch(_CLI_MODULE, return_value=_ok({"csv": snapshot_csv})):
            report = backend.export_testpoints(session)
        self.assertTrue(report.complete)
        self.assertEqual(report.errors, ())
        entries = {entry.pad_id: entry for entry in report.entries}
        self.assertEqual((entries["P1"].x, entries["P1"].y), (100.0, 200.0))
        self.assertEqual((entries["P2"].x, entries["P2"].y), (150.0, 220.0))

        canvas_only_csv = (
            "TestPoint,Net,PadId,X,Y,Layer\n"
            "TP1,GND,P1,500.0,600.0,Top Layer\n"
            "TP2,VCC,P2,900.0,1000.0,Bottom Layer\n"
        )
        with mock.patch(_CLI_MODULE, return_value=_ok({"csv": canvas_only_csv})):
            unbound = backend.export_testpoints(session)
        self.assertFalse(unbound.complete)
        self.assertEqual(unbound.entries, ())
        self.assertTrue(any("uniquely bound" in error for error in unbound.errors))

    def test_native_drc_failed_with_zero_count_is_incomplete(self) -> None:
        project = self._project()
        backend = self._backend()
        session = self._session(project)
        with mock.patch(_CLI_MODULE, return_value=_ok(_board_payload())):
            backend.read_board(session)

        value = {
            "state": "failed",
            "failedItems": 0,
            "totalCount": 0,
            "violations": [],
        }
        with mock.patch(_CLI_MODULE, return_value=_ok(value)):
            report = backend.detailed_drc(session, DrcProfile())
        self.assertFalse(report.complete)
        self.assertEqual(report.status, "INCOMPLETE_RESULT")
        self.assertTrue(any("conflicts with zero violations" in err for err in report.errors))

    def test_list_user_sessions_direct_path_rejects_unc_devices_and_non_project_files(self) -> None:
        non_project = self.root / "notes.txt"
        non_project.write_text("not a project", encoding="utf-8")
        empty_dir = self.root / "empty_dir"
        empty_dir.mkdir()
        valid_eprj2 = self.root / "SampleBoard.eprj2"
        valid_eprj2.write_bytes(b"SQLite format 3\x00")

        records = [
            {
                "status": "alive",
                "origin": "user",
                "sessionId": "sess-unc",
                "path": r"\\server\share\board.eprj2",
                "title": "UNC",
            },
            {
                "status": "alive",
                "origin": "user",
                "sessionId": "sess-dev",
                "path": r"\\.\PhysicalDrive0",
                "title": "Dev",
            },
            {
                "status": "alive",
                "origin": "user",
                "sessionId": "sess-txt",
                "path": str(non_project),
                "title": "Text",
            },
            {
                "status": "alive",
                "origin": "user",
                "sessionId": "sess-empty-dir",
                "path": str(empty_dir),
                "title": "EmptyDir",
            },
            {
                "status": "alive",
                "origin": "user",
                "sessionId": "sess-ok",
                "path": str(valid_eprj2),
                "title": "SampleBoard",
            },
        ]
        backend = self._backend()
        with mock.patch.object(
            backend, "session_list", return_value={"ok": True, "value": records},
        ), mock.patch.object(backend, "_command", side_effect=AssertionError("should not probe")):
            sessions = backend.list_user_sessions()

        self.assertEqual([item["session_id"] for item in sessions], ["sess-ok"])
        self.assertEqual(sessions[0]["kind"], "file")
        self.assertEqual(Path(str(sessions[0]["path"])), valid_eprj2.resolve())


if __name__ == "__main__":
    unittest.main()
