"""HTTP contract and security tests for the local BoardBringup Web Studio.

The tests start a real ``StudioServer(port=0)`` and exercise the documented
routes over a loopback socket.  Native desktop dialogs are replaced through an
injected ``DesktopAdapter`` mock; the DFT apply stage is replaced with a fake
backend that publishes a copied project and a complete five-gate report.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from boardbringup import cli
from boardbringup.application.contracts import InspectionResult, ProjectGrant
from boardbringup.dft.workflow import DftApplyResult, PlanApproval
from boardbringup.eda.lceda_cli import source_sha256
from boardbringup.studio import DesktopAdapter, StudioServer
from boardbringup.studio.security import MAX_BODY_BYTES
from boardbringup.verification import GateResult, VerificationReport

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STATIC_ROOT = _REPO_ROOT / "src" / "boardbringup" / "studio" / "static"
_BOARD_A = _REPO_ROOT / "examples" / "boards" / "BoardA_L3"
_BOARD_A_MANIFEST = _BOARD_A / "BoardA_L3.eprj3"
_BOARD_C = _REPO_ROOT / "examples" / "boards" / "BoardC_Refusal"


class StudioHttpTestCase(unittest.TestCase):
    """Owns one loopback Studio server per test and small HTTP helpers."""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="bb-studio-test-out-"))
        self.desktop = mock.Mock(spec=DesktopAdapter)
        self.server = StudioServer(port=0, workspace_dir=self.workspace, desktop=self.desktop)
        self.server.start()
        self.addCleanup(self._teardown)
        self.base_url = f"http://127.0.0.1:{self.server.port}"
        self.host_header = f"127.0.0.1:{self.server.port}"
        self.session_token: str | None = None

    def _teardown(self) -> None:
        self.server.shutdown()
        shutil.rmtree(self.workspace, ignore_errors=True)

    def _payload(self, data: bytes) -> dict[str, object]:
        try:
            value = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            self.fail(f"Response was not JSON: {error!r}")
        if not isinstance(value, dict):
            self.fail("Response JSON was not an object")
        return value

    def _json_request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        *,
        include_token: bool = True,
        token: str | None = None,
        include_origin: bool = True,
        origin: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if include_origin:
            headers["Origin"] = self.base_url if origin is None else origin
        if include_token:
            headers["X-Studio-Token"] = self.session_token if token is None else token
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=15)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            connection.close()

    def _call(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        *,
        expected: int = 200,
        include_token: bool = True,
        token: str | None = None,
        include_origin: bool = True,
        origin: str | None = None,
    ) -> tuple[dict[str, object], dict[str, str]]:
        status, headers, data = self._json_request(
            method,
            path,
            payload,
            include_token=include_token,
            token=token,
            include_origin=include_origin,
            origin=origin,
        )
        self.assertEqual(status, expected, msg=data.decode("utf-8", "replace"))
        return self._payload(data), headers

    def _raw_request(
        self,
        method: str,
        path: str,
        header_lines: list[tuple[str, str]],
        *,
        body: bytes = b"",
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=15)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in header_lines:
                connection.putheader(name, value)
            if body:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders()
            if body:
                connection.send(body)
            response = connection.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            connection.close()

    def _exchange(self) -> str:
        bootstrap = self.server.security.bootstrap_token
        self.assertIsNotNone(bootstrap)
        if bootstrap is None:
            self.fail("Studio server did not issue a bootstrap token")
        payload, _ = self._call(
            "POST", "/api/v1/auth/exchange", {"token": bootstrap}, include_token=False
        )
        token = payload.get("session_token")
        self.assertIsInstance(token, str)
        if not isinstance(token, str):
            self.fail("auth/exchange did not return a session token")
        self.session_token = token
        return token

    def _sample_board_a(self) -> ProjectGrant:
        payload, _ = self._call("POST", "/api/v1/projects/sample", {"name": "BoardA_L3"})
        return ProjectGrant.model_validate(payload)

    def _inspect(self, grant_id: str, mode: str = "offline") -> dict[str, object]:
        payload, _ = self._call(
            "POST",
            f"/api/v1/projects/{grant_id}/inspect",
            {"mode": mode, "selector": None},
        )
        return payload

    def _plan(self, grant_id: str, mode: str = "offline") -> dict[str, object]:
        payload, _ = self._call(
            "POST",
            "/api/v1/dft/plans",
            {
                "grant_id": grant_id,
                "mode": mode,
                "selector": None,
                "net_names": None,
                "allowed_levels": ["L0", "L1", "L3", "L4"],
                "side": "top",
                "prefer_reuse": True,
            },
        )
        return payload

    def _spec_draft(self, grant_id: str, snapshot_id: str) -> dict[str, object]:
        payload, _ = self._call(
            "POST",
            "/api/v1/spec-drafts",
            {"grant_id": grant_id, "snapshot_id": snapshot_id},
        )
        return payload


class StudioSecurityTest(StudioHttpTestCase):
    def test_invalid_and_duplicate_host_are_rejected(self) -> None:
        status, _, data = self._raw_request(
            "GET", "/", [("Host", "evil.example:80"), ("Connection", "close")]
        )
        self.assertEqual(status, 403, data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "INVALID_HOST")

        status, _, data = self._raw_request(
            "GET",
            "/",
            [("Host", self.host_header), ("Host", "evil.example:80"), ("Connection", "close")],
        )
        self.assertEqual(status, 403, data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "INVALID_HOST")

    def test_cross_origin_null_and_missing_origin_post_are_rejected(self) -> None:
        self._exchange()
        for headers in (
            {"origin": "https://evil.example"},
            {"origin": "null"},
            {"include_origin": False},
        ):
            with self.subTest(headers=headers):
                status, _, data = self._json_request(
                    "POST", "/api/v1/dialogs/workspace", {}, **headers
                )
                self.assertEqual(status, 403, data.decode("utf-8", "replace"))
                self.assertEqual(self._payload(data).get("code"), "INVALID_ORIGIN")

    def test_environment_requires_a_valid_session_token(self) -> None:
        status, _, data = self._json_request("GET", "/api/v1/environment", include_token=False)
        self.assertEqual(status, 401, data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "UNAUTHORIZED")

        status, _, data = self._json_request("GET", "/api/v1/environment", token="wrong-token")
        self.assertEqual(status, 401, data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "UNAUTHORIZED")

        status, _, data = self._json_request("GET", "/api/v1/environment", token="")
        self.assertEqual(status, 401, data.decode("utf-8", "replace"))

        self._exchange()
        payload, _ = self._call("GET", "/api/v1/environment")
        self.assertIn("default_workspace", payload)
        self.assertIn("projects", payload)
        self.assertIn("samples", payload)
        self.assertIn("doctor", payload)

    def test_bootstrap_token_cannot_be_exchanged_twice(self) -> None:
        bootstrap = self.server.security.bootstrap_token
        self.assertIsNotNone(bootstrap)
        if bootstrap is None:
            self.fail("Studio server did not issue a bootstrap token")
        first, _ = self._call(
            "POST", "/api/v1/auth/exchange", {"token": bootstrap}, include_token=False
        )
        self.assertIsInstance(first.get("session_token"), str)

        status, _, data = self._json_request(
            "POST",
            "/api/v1/auth/exchange",
            {"token": bootstrap},
            include_token=False,
        )
        self.assertIn(status, (401, 403), data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "FORBIDDEN")

    def test_multiple_bootstrap_tickets_and_sessions_coexist(self) -> None:
        bootstrap = self.server.security.bootstrap_token
        self.assertIsNotNone(bootstrap)
        if not isinstance(bootstrap, str):
            self.fail("Studio server did not issue a bootstrap token")
        first, _ = self._call(
            "POST", "/api/v1/auth/exchange", {"token": bootstrap}, include_token=False
        )
        first_session = first.get("session_token")
        self.assertIsInstance(first_session, str)
        if not isinstance(first_session, str):
            self.fail("auth/exchange did not return the first session token")

        ticket = self.server.security.issue_bootstrap_ticket()
        second, _ = self._call(
            "POST", "/api/v1/auth/exchange", {"token": ticket}, include_token=False
        )
        second_session = second.get("session_token")
        self.assertIsInstance(second_session, str)
        if not isinstance(second_session, str):
            self.fail("A second bootstrap ticket did not return a session token")
        self.assertNotEqual(first_session, second_session)

        for token in (first_session, second_session):
            with self.subTest(session=token[:6]):
                environment, _ = self._call("GET", "/api/v1/environment", token=token)
                self.assertIn("default_workspace", environment)

        # Every bootstrap credential, the startup token included, is strictly single-use.
        for token in (bootstrap, ticket):
            with self.subTest(ticket=token[:6]):
                status, _, data = self._json_request(
                    "POST", "/api/v1/auth/exchange", {"token": token}, include_token=False
                )
                self.assertEqual(status, 403, data.decode("utf-8", "replace"))
                self.assertEqual(self._payload(data).get("code"), "FORBIDDEN")

    def test_internal_launch_requires_control_header_and_records_the_hint(self) -> None:
        self._exchange()
        secret = self.server.control_secret
        body = json.dumps(
            {"action": "dft", "project": "甲苯", "uuid": "abc_123"}, ensure_ascii=False
        ).encode("utf-8")
        content_type = ("Content-Type", "application/json")
        host = ("Host", self.host_header)
        control = ("X-BoardBringup-Control", secret)

        for label, headers in {
            "browser-origin": [host, ("Origin", self.base_url), control, content_type],
            "browser-referer": [host, ("Referer", self.base_url + "/"), control, content_type],
            "wrong-control": [host, ("X-BoardBringup-Control", "wrong-secret"), content_type],
            "duplicate-control": [host, control, control, content_type],
        }.items():
            with self.subTest(case=label):
                status, _, data = self._raw_request(
                    "POST", "/api/v1/internal/launch", headers, body=body
                )
                self.assertEqual(status, 403, data.decode("utf-8", "replace"))
                self.assertEqual(self._payload(data).get("code"), "FORBIDDEN")
                self.assertNotIn("launch_url", self._payload(data))

        status, _, data = self._raw_request(
            "POST", "/api/v1/internal/launch", [host, control, content_type], body=body
        )
        self.assertEqual(status, 200, data.decode("utf-8", "replace"))
        payload = self._payload(data)
        launch_url = payload.get("launch_url")
        self.assertIsInstance(launch_url, str)
        if not isinstance(launch_url, str):
            self.fail("Internal launch did not return a launch URL")
        self.assertRegex(
            launch_url,
            rf"^http://127\.0\.0\.1:{self.server.port}/#token=[A-Za-z0-9_-]+&action=dft$",
        )

        environment, _ = self._call("GET", "/api/v1/environment")
        self.assertEqual(
            environment.get("launch_hint"),
            {"action": "dft", "project": "甲苯", "uuid": "abc_123"},
        )

    def test_static_path_traversal_is_not_found(self) -> None:
        for path in ("/../cli.py", "/static/../server.py", "/..%2Fcli.py"):
            with self.subTest(path=path):
                status, _, data = self._raw_request(
                    "GET", path, [("Host", self.host_header), ("Connection", "close")]
                )
                self.assertEqual(status, 404, data.decode("utf-8", "replace"))
                self.assertEqual(self._payload(data).get("code"), "NOT_FOUND")

    def test_content_length_above_two_mebibytes_is_rejected(self) -> None:
        self._exchange()
        token = self.session_token
        self.assertIsNotNone(token)
        if token is None:
            self.fail("Session token was not established")
        headers = [
            ("Host", self.host_header),
            ("Origin", self.base_url),
            ("X-Studio-Token", token),
            ("Content-Type", "application/json"),
            ("Content-Length", str(MAX_BODY_BYTES + 1)),
            ("Connection", "close"),
        ]
        status, _, data = self._raw_request("POST", "/api/v1/dialogs/workspace", headers)
        self.assertEqual(status, 413, data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(data).get("code"), "BODY_TOO_LARGE")

    def test_preview_requires_the_session_token(self) -> None:
        self._exchange()
        self._sample_board_a()
        status, _, data = self._json_request(
            "GET", "/api/v1/artifacts/artifact-missing/preview", include_token=False
        )
        self.assertEqual(status, 401, data.decode("utf-8", "replace"))


class StudioEdaSessionTest(StudioHttpTestCase):
    def test_eda_sessions_are_redacted_and_importable(self) -> None:
        self._exchange()
        records = [{
            "session_id": "eda-session-1",
            "title": "BoardA_L3",
            "name": "BoardA_L3.eprj3",
            "kind": "eprj3",
            "path": str(_BOARD_A_MANIFEST),
        }]

        with mock.patch.object(
            self.server.service.backend, "list_user_sessions", return_value=records,
        ):
            payload, _ = self._call("GET", "/api/v1/eda/sessions")
            sessions = payload.get("sessions")
            self.assertIsInstance(sessions, list)
            if not isinstance(sessions, list) or len(sessions) != 1:
                self.fail("eda/sessions did not return the mocked session")
            session = sessions[0]
            self.assertIsInstance(session, dict)
            if not isinstance(session, dict):
                self.fail("eda/sessions returned a non-object session")
            self.assertEqual(session.get("session_id"), "eda-session-1")
            self.assertEqual(
                session.get("path_summary"), str(Path("BoardA_L3") / "BoardA_L3.eprj3")
            )
            self.assertNotIn("path", session)
            self.assertNotIn(str(_BOARD_A.resolve()), json.dumps(payload, ensure_ascii=False))

            grant, _ = self._call(
                "POST",
                "/api/v1/projects/from-eda-session",
                {"session_id": "eda-session-1"},
            )
            self.assertIsInstance(grant.get("grant_id"), str)
            self.assertEqual(
                Path(str(grant.get("source_path"))).resolve(), _BOARD_A_MANIFEST.resolve()
            )
            self.assertEqual(
                Path(str(grant.get("source_root"))).resolve(), _BOARD_A.resolve()
            )

            unknown, _ = self._call(
                "POST",
                "/api/v1/projects/from-eda-session",
                {"session_id": "eda-session-unknown"},
                expected=404,
            )
            self.assertEqual(unknown.get("code"), "GRANT_NOT_FOUND")

    def test_eda_sessions_expose_import_metadata_without_absolute_paths(self) -> None:
        self._exchange()
        team_root = self.workspace / "TeamRoot"
        project_dir = team_root / "DemoBoard"
        project_dir.mkdir(parents=True)
        (project_dir / "DemoBoard.eprj3").write_bytes(b"synthetic folder project")
        records = [
            {
                "session_id": "eda-local-1",
                "title": "DemoBoard",
                "name": "DemoBoard",
                "kind": "dir",
                "path": str(project_dir),
                "project_uuid": "uuid-123",
                "storage": "local",
                "importable": True,
                "note": "",
            },
            {
                "session_id": "eda-cloud-1",
                "title": "CloudBoard",
                "name": "CloudBoard",
                "kind": "cloud",
                "path": "",
                "project_uuid": "uuid-cloud-1",
                "storage": "cloud",
                "importable": False,
                "note": "当前为云端工程（无本地路径）；请先导出本地工程。",
            },
        ]

        with mock.patch.object(
            self.server.service.backend, "list_user_sessions", return_value=records,
        ):
            payload, _ = self._call("GET", "/api/v1/eda/sessions")

        sessions = payload.get("sessions")
        self.assertIsInstance(sessions, list)
        if not isinstance(sessions, list):
            self.fail("eda/sessions did not return a session list")
        self.assertEqual(len(sessions), 2)
        by_id = {
            str(session.get("session_id")): session
            for session in sessions if isinstance(session, dict)
        }
        self.assertEqual(set(by_id), {"eda-local-1", "eda-cloud-1"})

        local = by_id["eda-local-1"]
        self.assertIs(local.get("importable"), True)
        self.assertEqual(local.get("project_uuid"), "uuid-123")
        self.assertEqual(local.get("storage"), "local")
        self.assertEqual(local.get("note"), "")
        self.assertEqual(local.get("kind"), "dir")
        self.assertEqual(local.get("path_summary"), str(Path("TeamRoot") / "DemoBoard"))
        self.assertNotIn("path", local)

        cloud = by_id["eda-cloud-1"]
        self.assertIs(cloud.get("importable"), False)
        self.assertEqual(cloud.get("project_uuid"), "uuid-cloud-1")
        self.assertEqual(cloud.get("storage"), "cloud")
        self.assertEqual(cloud.get("kind"), "cloud")
        self.assertEqual(cloud.get("path_summary"), "")
        self.assertIn("云端", str(cloud.get("note")))

        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(str(project_dir.resolve()), serialized)
        self.assertNotIn(str(team_root.resolve()), serialized)
        self.assertNotIn(str(self.workspace), serialized)

    def test_register_from_eda_session_rejects_a_cloud_session(self) -> None:
        self._exchange()
        records = [{
            "session_id": "eda-cloud-1",
            "title": "CloudBoard",
            "name": "CloudBoard",
            "kind": "cloud",
            "path": "",
            "project_uuid": "uuid-cloud-1",
            "storage": "cloud",
            "importable": False,
            "note": "当前为云端工程（无本地路径）；请先导出或另存为本地 .eprj3/.eprj2。",
        }]

        with mock.patch.object(
            self.server.service.backend, "list_user_sessions", return_value=records,
        ):
            refusal, _ = self._call(
                "POST",
                "/api/v1/projects/from-eda-session",
                {"session_id": "eda-cloud-1"},
                expected=400,
            )

        self.assertEqual(refusal.get("code"), "INVALID_REQUEST")
        message = str(refusal.get("error"))
        self.assertIn("云端", message)
        self.assertIn("本地", message)


class StudioStaticAssetsTest(unittest.TestCase):
    def test_static_assets_are_offline_and_avoid_dynamic_html(self) -> None:
        files = sorted(path for path in _STATIC_ROOT.iterdir() if path.is_file())
        self.assertTrue(files, "static assets must exist")
        for path in files:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name, rule="external-link"):
                self.assertNotRegex(text, r"https?://")
            with self.subTest(file=path.name, rule="innerHtml-assignment"):
                self.assertNotRegex(text, r"\.innerHTML\s*=")

        index = (_STATIC_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("BoardBringup Studio", index)
        self.assertIn("投板前", index)
        self.assertIn("回板后", index)
        script = (_STATIC_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("textContent", script)
        self.assertIn("replaceChildren", script)
        self.assertIn('setAttribute("sandbox", "allow-scripts")', script)
        self.assertIn("sessionStorage", script)
        self.assertIn("/api/v1/eda/sessions", script)
        self.assertIn("eda-sessions-list", index)
        self.assertIn("eda-sessions-list", script)


class StudioDialogsAndCliTest(StudioHttpTestCase):
    def test_project_dialog_returns_cancel_and_selected_path(self) -> None:
        self._exchange()
        self.desktop.pick_project_dir.return_value = None
        payload, _ = self._call("POST", "/api/v1/dialogs/project", {"kind": "directory"})
        self.assertIs(payload.get("cancelled"), True)
        self.assertIsNone(payload.get("project"))
        self.desktop.pick_project_dir.assert_called_once_with()

        self.desktop.pick_project_dir.return_value = _BOARD_A
        payload, _ = self._call("POST", "/api/v1/dialogs/project", {"kind": "directory"})
        self.assertIs(payload.get("cancelled"), False)
        project = payload.get("project")
        self.assertIsInstance(project, dict)
        if not isinstance(project, dict):
            self.fail("dialog did not return a project grant")
        self.assertEqual(Path(str(project.get("source_path"))), _BOARD_A.resolve())

        self.desktop.pick_project_file.return_value = _BOARD_A_MANIFEST
        payload, _ = self._call("POST", "/api/v1/dialogs/project", {"kind": "file"})
        self.assertIs(payload.get("cancelled"), False)
        project = payload.get("project")
        self.assertIsInstance(project, dict)
        if not isinstance(project, dict):
            self.fail("file dialog did not return a project grant")
        self.assertTrue(str(project.get("source_path")).lower().endswith(".eprj3"))
        self.assertEqual(Path(str(project.get("source_root"))), _BOARD_A.resolve())

    def test_workspace_dialog_returns_cancel_and_selected_directory(self) -> None:
        self._exchange()
        self.desktop.pick_workspace_dir.return_value = None
        payload, _ = self._call("POST", "/api/v1/dialogs/workspace", {})
        self.assertIs(payload.get("cancelled"), True)
        self.assertIsNone(payload.get("workspace"))

        replacement = Path(tempfile.mkdtemp(prefix="bb-studio-workspace-"))
        self.addCleanup(shutil.rmtree, replacement, True)
        self.desktop.pick_workspace_dir.return_value = replacement
        payload, _ = self._call("POST", "/api/v1/dialogs/workspace", {})
        self.assertIs(payload.get("cancelled"), False)
        workspace = payload.get("workspace")
        self.assertIsInstance(workspace, dict)
        if not isinstance(workspace, dict):
            self.fail("workspace dialog did not return a grant")
        self.assertEqual(Path(str(workspace.get("root_path"))), replacement.resolve())

    def test_concurrent_dialog_is_rejected_while_environment_stays_responsive(self) -> None:
        self._exchange()
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        first_response: list[tuple[int, dict[str, str], bytes]] = []
        failures: list[BaseException] = []

        def pick_workspace_dir() -> Path | None:
            started.set()
            if not release.wait(10.0):
                raise AssertionError("The first workspace dialog was never released")
            return None

        self.desktop.pick_workspace_dir.side_effect = pick_workspace_dir

        def run_first_dialog() -> None:
            try:
                first_response.append(
                    self._json_request("POST", "/api/v1/dialogs/workspace", {})
                )
            except BaseException as error:
                # Assertion failures inside the worker thread are re-raised on the test thread.
                failures.append(error)

        dialog_thread = threading.Thread(target=run_first_dialog, name="first-workspace-dialog")
        dialog_thread.start()
        try:
            self.assertTrue(started.wait(5.0), "The first workspace dialog never started")
            status, _, data = self._json_request("POST", "/api/v1/dialogs/workspace", {})
            self.assertEqual(status, 409, data.decode("utf-8", "replace"))
            self.assertEqual(self._payload(data).get("code"), "DIALOG_BUSY")

            # The native dialog lock must not serialize read-only environment refreshes.
            status, _, data = self._json_request("GET", "/api/v1/environment")
            self.assertEqual(status, 200, data.decode("utf-8", "replace"))
            environment = self._payload(data)
            self.assertIn("default_workspace", environment)
            self.assertIn("doctor", environment)
        finally:
            release.set()
            dialog_thread.join(timeout=10.0)

        self.assertFalse(dialog_thread.is_alive(), "The first workspace dialog did not finish")
        if failures:
            raise failures[0]
        self.assertEqual(len(first_response), 1)
        status, _, data = first_response[0]
        self.assertEqual(status, 200, data.decode("utf-8", "replace"))
        payload = self._payload(data)
        self.assertIs(payload.get("cancelled"), True)
        self.assertIsNone(payload.get("workspace"))

    def test_cli_ui_help_exits_with_zero(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit) as raised:
                cli.main(["ui", "--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("--port", output.getvalue())
        self.assertIn("--no-browser", output.getvalue())

    def test_windows_launcher_bat_encoding_and_cp936_execution(self) -> None:
        bat_path = _REPO_ROOT / "启动BoardBringup.bat"
        raw = bat_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "BAT file must not contain UTF-8 BOM")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "BAT file must use CRLF line endings")
        if os.name == "nt":
            result = subprocess.run(
                f'cmd.exe /c "chcp 936 >nul & "{bat_path}" --help"',
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=(
                    f"stdout={result.stdout.decode('utf-8', 'replace')!r}\n"
                    f"stderr={result.stderr.decode('gbk', 'replace')!r}"
                ),
            )
            self.assertEqual(result.stderr, b"", msg=result.stderr.decode("gbk", "replace"))
            self.assertIn("--no-browser", result.stdout.decode("utf-8", "replace"))

    def test_cli_ui_prints_url_and_handles_browser_open_failure(self) -> None:
        fake_server = mock.Mock()
        fake_server.url = "http://127.0.0.1:45678"
        fake_server.bootstrap_url = "http://127.0.0.1:45678/#token=test-token"
        fake_server.desktop = mock.Mock()
        fake_server.desktop.open_browser.return_value = True

        output = io.StringIO()
        with mock.patch("boardbringup.studio.launcher.probe_and_launch_existing", return_value=None):
            with mock.patch("boardbringup.studio.StudioServer", return_value=fake_server):
                with contextlib.redirect_stdout(output):
                    rc = cli.main(["ui"])
        self.assertEqual(rc, 0)
        text = output.getvalue()
        self.assertIn(f"BoardBringup Studio 已启动: {fake_server.url}", text)
        self.assertNotIn("#token=", text)
        self.assertNotIn("未能自动拉起默认浏览器", text)
        fake_server.desktop.open_browser.assert_called_once_with(fake_server.bootstrap_url)
        fake_server.shutdown.assert_called_once_with()

        fake_server_fail = mock.Mock()
        fake_server_fail.url = "http://127.0.0.1:45679"
        fake_server_fail.bootstrap_url = "http://127.0.0.1:45679/#token=test-token-2"
        fake_server_fail.desktop = mock.Mock()
        fake_server_fail.desktop.open_browser.return_value = False

        output_fail = io.StringIO()
        with mock.patch("boardbringup.studio.launcher.probe_and_launch_existing", return_value=None):
            with mock.patch("boardbringup.studio.StudioServer", return_value=fake_server_fail):
                with contextlib.redirect_stdout(output_fail):
                    rc_fail = cli.main(["ui"])
        self.assertEqual(rc_fail, 0)
        text_fail = output_fail.getvalue()
        self.assertIn(f"BoardBringup Studio: {fake_server_fail.bootstrap_url}", text_fail)
        self.assertIn("未能自动拉起默认浏览器", text_fail)
        self.assertNotIn("BoardBringup Studio 已启动", text_fail)
        fake_server_fail.desktop.open_browser.assert_called_once_with(fake_server_fail.bootstrap_url)
        fake_server_fail.shutdown.assert_called_once_with()

    def test_cli_ui_reuses_existing_instance_without_overwriting_runtime(self) -> None:
        output = io.StringIO()
        with mock.patch(
            "boardbringup.studio.launcher.probe_and_launch_existing",
            return_value="http://127.0.0.1:45678/#token=existing",
        ) as probe_mock:
            with mock.patch(
                "boardbringup.studio.desktop.DesktopAdapter.open_browser",
                return_value=True,
            ) as open_mock:
                with mock.patch("boardbringup.studio.StudioServer") as server_cls:
                    with contextlib.redirect_stdout(output):
                        rc = cli.main(["ui"])
        self.assertEqual(rc, 0)
        self.assertIn("BoardBringup Studio 已复用", output.getvalue())
        probe_mock.assert_called_once()
        open_mock.assert_called_once_with("http://127.0.0.1:45678/#token=existing")
        server_cls.assert_not_called()


class StudioEndToEndTest(StudioHttpTestCase):
    def test_offline_closed_loop_from_sample_to_verified_workbench(self) -> None:
        before = source_sha256(_BOARD_A)
        self._exchange()

        environment, _ = self._call("GET", "/api/v1/environment")
        workspace = environment.get("default_workspace")
        self.assertIsInstance(workspace, dict)
        if not isinstance(workspace, dict):
            self.fail("environment did not return a workspace grant")
        workspace_id = workspace.get("workspace_id")
        self.assertIsInstance(workspace_id, str)
        samples = environment.get("samples")
        self.assertIsInstance(samples, list)
        if isinstance(samples, list):
            names = {item.get("name") for item in samples if isinstance(item, dict)}
            self.assertIn("BoardA_L3", names)

        grant = self._sample_board_a()
        inspection_payload = self._inspect(grant.grant_id, "offline")
        snapshot_id = inspection_payload.get("snapshot_id")
        self.assertIsInstance(snapshot_id, str)
        inspection = inspection_payload.get("inspection")
        self.assertIsInstance(inspection, dict)
        if not isinstance(inspection, dict):
            self.fail("inspect response has no inspection record")
        self.assertEqual(Path(str(inspection.get("source_root"))), _BOARD_A.resolve())

        board_payload = inspection_payload.get("board_payload")
        self.assertIsInstance(board_payload, dict)
        if not isinstance(board_payload, dict):
            self.fail("inspect response has no board payload")
        ir = board_payload.get("ir")
        self.assertIsInstance(ir, dict)
        if not isinstance(ir, dict):
            self.fail("board payload has no CircuitIR")
        self.assertEqual(ir.get("completeness"), "partial")
        self.assertEqual(ir.get("snapshot_id"), snapshot_id)
        summary = ir.get("summary")
        self.assertIsInstance(summary, dict)
        if isinstance(summary, dict):
            self.assertGreaterEqual(int(summary.get("net_count", 0)), 1)
            self.assertGreaterEqual(int(summary.get("pad_count", 0)), 1)

        plan_payload = self._plan(grant.grant_id, "offline")
        plan_id = plan_payload.get("plan_id")
        self.assertIsInstance(plan_id, str)
        approval = plan_payload.get("approval")
        self.assertIsInstance(approval, dict)
        if isinstance(approval, dict):
            plan_hash = approval.get("canonical_plan_hash")
            self.assertIsInstance(plan_hash, str)
            if isinstance(plan_hash, str):
                self.assertRegex(plan_hash, r"^[0-9a-f]{64}$")
        self.assertEqual(plan_payload.get("snapshot_id"), snapshot_id)

        doc = self._spec_draft(grant.grant_id, str(snapshot_id))
        doc_id = doc.get("doc_id")
        revision = doc.get("revision")
        self.assertIsInstance(doc_id, str)
        self.assertIsInstance(revision, int)
        spec = doc.get("spec")
        coverage = doc.get("coverage")
        self.assertIsInstance(spec, dict)
        self.assertIsInstance(coverage, list)
        if not isinstance(spec, dict) or not isinstance(coverage, list):
            self.fail("spec draft is missing spec or coverage")
        rails = spec.get("rails")
        self.assertIsInstance(rails, list)
        if not isinstance(rails, list) or not rails:
            self.fail("BoardA_L3 inference must produce at least one power rail")

        patched, _ = self._call(
            "PATCH",
            f"/api/v1/spec-drafts/{doc_id}",
            {
                "expected_revision": revision,
                "spec": spec,
                "coverage": coverage,
            },
        )
        patched_revision = patched.get("revision")
        self.assertIsInstance(patched_revision, int)
        self.assertEqual(patched.get("status"), "draft")

        refusal, _ = self._call(
            "POST",
            f"/api/v1/spec-drafts/{doc_id}/confirm",
            {
                "expected_revision": patched_revision,
                "expected_snapshot_id": snapshot_id,
                "acknowledge_defaults": False,
            },
            expected=409,
        )
        self.assertEqual(refusal.get("code"), "SPEC_UNCONFIRMED")

        confirmed, _ = self._call(
            "POST",
            f"/api/v1/spec-drafts/{doc_id}/confirm",
            {
                "expected_revision": patched_revision,
                "expected_snapshot_id": snapshot_id,
                "acknowledge_defaults": True,
            },
        )
        self.assertEqual(confirmed.get("status"), "confirmed")
        confirmation = confirmed.get("confirmation")
        self.assertIsInstance(confirmation, dict)
        if isinstance(confirmation, dict):
            self.assertIs(confirmation.get("acknowledged_defaults"), True)

        artifact, _ = self._call(
            "POST",
            "/api/v1/workbenches",
            {
                "grant_id": grant.grant_id,
                "snapshot_id": snapshot_id,
                "workspace_id": workspace_id,
                "output_name": "boardbringup-workbench",
                "doc_id": doc_id,
                "plan_id": plan_id,
            },
        )
        self.assertEqual(artifact.get("kind"), "workbench_html")
        artifact_id = artifact.get("artifact_id")
        self.assertIsInstance(artifact_id, str)
        artifact_path = artifact.get("path")
        self.assertIsInstance(artifact_path, str)
        if isinstance(artifact_path, str):
            self.assertTrue(Path(artifact_path).is_file())
            self.assertNotIn(str(_BOARD_A.resolve()), artifact_path)

        status, headers, data = self._json_request(
            "GET", f"/api/v1/artifacts/{artifact_id}/preview"
        )
        self.assertEqual(status, 200, data.decode("utf-8", "replace"))
        self.assertIn("text/html", headers.get("Content-Type", "").lower())
        self.assertIn("sandbox", headers.get("Content-Security-Policy", ""))
        html = data.decode("utf-8")
        self.assertIn("<svg", html)
        self.assertIn('"spec_confirmed": true', html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

        ticket_payload, _ = self._call(
            "POST", f"/api/v1/artifacts/{artifact_id}/preview-ticket", {}
        )
        preview_url = ticket_payload.get("preview_url")
        self.assertIsInstance(preview_url, str)
        if not isinstance(preview_url, str):
            self.fail("preview-ticket did not return preview_url")
        self.assertRegex(preview_url, r"^/preview/[A-Za-z0-9_-]{16,128}$")

        p_status, p_headers, p_data = self._json_request(
            "GET", preview_url, include_token=False, include_origin=False
        )
        self.assertEqual(p_status, 200, p_data.decode("utf-8", "replace"))
        self.assertIn("sandbox allow-scripts", p_headers.get("Content-Security-Policy", ""))
        self.assertEqual(p_data.decode("utf-8"), html)

        # Single-use preview ticket cannot be replayed.
        r_status, _, r_data = self._json_request(
            "GET", preview_url, include_token=False, include_origin=False
        )
        self.assertEqual(r_status, 403, r_data.decode("utf-8", "replace"))
        self.assertEqual(self._payload(r_data).get("code"), "FORBIDDEN")

        # Exporting without any SpecDocument (doc_id=None) must keep the power-on gate locked.
        unconfirmed_artifact, _ = self._call(
            "POST",
            "/api/v1/workbenches",
            {
                "grant_id": grant.grant_id,
                "snapshot_id": snapshot_id,
                "workspace_id": workspace_id,
                "output_name": "boardbringup-workbench-unconfirmed",
                "doc_id": None,
                "plan_id": plan_id,
            },
        )
        u_status, _, u_data = self._json_request(
            "GET", f"/api/v1/artifacts/{unconfirmed_artifact['artifact_id']}/preview"
        )
        self.assertEqual(u_status, 200)
        self.assertIn('"spec_confirmed": false', u_data.decode("utf-8"))

        self.assertEqual(source_sha256(_BOARD_A), before)

    def test_cached_inspection_rejects_source_changes_before_spec_or_export(self) -> None:
        self._exchange()
        with tempfile.TemporaryDirectory() as td:
            board_copy = Path(td) / "BoardA_L3"
            shutil.copytree(_BOARD_A, board_copy)
            grant, _ = self._call(
                "POST", "/api/v1/projects/from-eda-session", {"session_id": "missing"}, expected=404
            )
            del grant
            project = self.server.state.service.register_project(board_copy)
            inspection = self._inspect(project.grant_id, "offline")
            snapshot_id = str(inspection["snapshot_id"])
            (board_copy / "BoardA_L3.eprj3").write_text('{"name":"tampered"}', encoding="utf-8")

            err, _ = self._call(
                "POST",
                "/api/v1/spec-drafts",
                {"grant_id": project.grant_id, "snapshot_id": snapshot_id},
                expected=409,
            )
            self.assertEqual(err.get("code"), "SOURCE_CHANGED")


class StudioSnapshotReuseTest(StudioHttpTestCase):
    def test_create_plan_reuses_the_offline_inspection_snapshot(self) -> None:
        self._exchange()
        grant = self._sample_board_a()
        with mock.patch.object(
            self.server.service,
            "inspect_grant",
            wraps=self.server.service.inspect_grant,
        ) as inspect:
            inspection = self._inspect(grant.grant_id, "offline")
            first = self._plan(grant.grant_id, "offline")
            refreshed = self._plan(grant.grant_id, "offline")

        self.assertEqual(inspect.call_count, 1)
        snapshot_id = inspection.get("snapshot_id")
        self.assertIsInstance(snapshot_id, str)
        self.assertEqual(first.get("snapshot_id"), snapshot_id)
        self.assertEqual(refreshed.get("snapshot_id"), snapshot_id)

    def test_create_plan_reuses_an_online_full_inspection_for_auto_mode(self) -> None:
        self._exchange()
        grant = self._sample_board_a()
        offline = self.server.service.inspect_grant(grant.grant_id, mode="offline")
        online_ir = offline.ir.model_copy(
            update={"source_kind": "online_cli", "completeness": "full"},
        )
        online = offline.model_copy(update={"ir": online_ir})
        self.assertEqual(online.ir.source_kind, "online_cli")
        self.assertEqual(online.ir.completeness, "full")

        with mock.patch.object(
            self.server.service, "inspect_grant", return_value=online,
        ) as inspect:
            inspection = self._inspect(grant.grant_id, "auto")
            first = self._plan(grant.grant_id, "auto")
            refreshed = self._plan(grant.grant_id, "auto")

        self.assertEqual(inspect.call_count, 1)
        snapshot_id = online.ir.snapshot_id
        self.assertEqual(inspection.get("snapshot_id"), snapshot_id)
        self.assertEqual(first.get("snapshot_id"), snapshot_id)
        self.assertEqual(refreshed.get("snapshot_id"), snapshot_id)

    def test_online_plan_mode_does_not_reuse_an_offline_snapshot(self) -> None:
        self._exchange()
        grant = self._sample_board_a()
        original = self.server.service.inspect_grant
        offline = original(grant.grant_id, mode="offline")
        fresh_ir = offline.ir.model_copy(
            update={
                "source_kind": "online_cli",
                "completeness": "full",
                "snapshot_id": "snapshot-online-fresh",
            },
        )
        fresh = offline.model_copy(update={"ir": fresh_ir})
        modes: list[str] = []

        def fake_inspect(
            grant_id: str, *, mode: str = "auto", selector: object = None,
        ) -> InspectionResult:
            modes.append(mode)
            if mode == "offline":
                return original(grant_id, mode="offline", selector=selector)
            return fresh

        with mock.patch.object(
            self.server.service, "inspect_grant", side_effect=fake_inspect,
        ) as inspect:
            self._inspect(grant.grant_id, "offline")
            offline_plan = self._plan(grant.grant_id, "offline")
            online_plan = self._plan(grant.grant_id, "online")

        self.assertEqual(modes, ["offline", "online"])
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(offline_plan.get("snapshot_id"), offline.ir.snapshot_id)
        self.assertEqual(online_plan.get("snapshot_id"), "snapshot-online-fresh")
        self.assertNotEqual(online_plan.get("snapshot_id"), offline.ir.snapshot_id)

    def test_boardc_offline_plan_never_returns_zero_outcomes(self) -> None:
        self._exchange()
        grant = self.server.state.service.register_project(_BOARD_C)
        inspection = self._inspect(grant.grant_id, "offline")
        payload = self._plan(grant.grant_id, "offline")
        self.assertEqual(payload.get("snapshot_id"), inspection.get("snapshot_id"))

        plan = payload.get("plan")
        self.assertIsInstance(plan, dict)
        if not isinstance(plan, dict):
            self.fail("DFT plan payload is not an object")
        self.assertEqual(plan.get("completeness"), "partial")

        board_payload = payload.get("board_payload")
        self.assertIsInstance(board_payload, dict)
        if not isinstance(board_payload, dict):
            self.fail("DFT plan response has no board payload")
        ir = board_payload.get("ir")
        self.assertIsInstance(ir, dict)
        if not isinstance(ir, dict):
            self.fail("board payload has no CircuitIR")
        nets = ir.get("nets")
        pads = ir.get("pads")
        self.assertIsInstance(nets, list)
        self.assertIsInstance(pads, list)
        if not isinstance(nets, list) or not isinstance(pads, list):
            self.fail("board payload lacks networks or pads")
        all_names = {
            str(item.get("name")) for item in nets if isinstance(item, dict)
        }
        self.assertEqual(len(all_names), 8)
        pad_counts: dict[str, int] = {}
        for pad in pads:
            if not isinstance(pad, dict):
                continue
            net = pad.get("net")
            if isinstance(net, str) and net:
                pad_counts[net] = pad_counts.get(net, 0) + 1
        eligible = {name for name in all_names if pad_counts.get(name, 0) >= 2}

        selected = plan.get("selected_nets")
        decisions = plan.get("decisions")
        refusals = plan.get("refusals")
        self.assertIsInstance(selected, list)
        self.assertIsInstance(decisions, list)
        self.assertIsInstance(refusals, list)
        if not isinstance(selected, list) or not isinstance(decisions, list) or not isinstance(refusals, list):
            self.fail("DFT plan lacks selected nets, decisions or refusals")
        selected_names = {str(name) for name in selected}
        self.assertTrue(selected_names)
        self.assertLessEqual(selected_names, all_names)
        # BoardC declares 8 nets; only the multi-pad ones are eligible for DFT coverage.
        self.assertEqual(selected_names, eligible)
        self.assertGreater(len(decisions) + len(refusals), 0)
        self.assertEqual(len(decisions) + len(refusals), len(selected_names))
        outcomes: set[str] = set()
        for item in decisions:
            if isinstance(item, dict):
                net = item.get("net")
                if isinstance(net, dict):
                    outcomes.add(str(net.get("name")))
        outcomes.update(
            str(item.get("net_name")) for item in refusals if isinstance(item, dict)
        )
        self.assertEqual(outcomes, selected_names)
        self.assertTrue(refusals)
        self.assertEqual(
            {str(item.get("reason_code")) for item in refusals if isinstance(item, dict)},
            {"PARTIAL_SNAPSHOT"},
        )


class StudioDeliveredArtifactTest(StudioHttpTestCase):
    def test_apply_job_delivery_new_project_and_reveal(self) -> None:
        self._exchange()
        grant = self._sample_board_a()
        inspection = self._inspect(grant.grant_id, "offline")
        snapshot_id = str(inspection.get("snapshot_id"))
        plan_payload = self._plan(grant.grant_id, "offline")
        plan_id = plan_payload.get("plan_id")
        self.assertIsInstance(plan_id, str)
        if not isinstance(plan_id, str):
            self.fail("plan response has no plan_id")
        stored_plan = self.server.state.plans[plan_id].plan
        stored_grant = self.server.state.service.grants.get_project(grant.grant_id)

        def fake_run_dft_apply(
            source_project: Path,
            *,
            out_project: Path,
            approval: PlanApproval,
            **kwargs: object,
        ) -> DftApplyResult:
            del kwargs
            output = Path(out_project)
            shutil.copytree(source_project, output)
            report = VerificationReport(
                snapshot_id="snapshot-delivered-test",
                results=(
                    GateResult(gate_id="explicit_save", status="pass", message="save returned true"),
                    GateResult(gate_id="reopen_readback", status="pass", message="reopen readback matched"),
                    GateResult(gate_id="ratline_zero", status="pass", message="no new ratlines"),
                    GateResult(gate_id="detailed_drc", status="pass", message="detailed DRC clean"),
                    GateResult(
                        gate_id="testpoint_export",
                        status="pass",
                        message="export contains the planned TEST pads",
                    ),
                ),
            )
            return DftApplyResult(
                status="delivered",
                delivered=True,
                source_sha256=source_sha256(source_project),
                output_path=output,
                output_sha256=source_sha256(output),
                plan=stored_plan,
                output_snapshot_id="snapshot-delivered-test",
                approved_plan_hash=approval.canonical_plan_hash,
                verification=report,
            )

        environment, _ = self._call("GET", "/api/v1/environment")
        workspace = environment.get("default_workspace")
        self.assertIsInstance(workspace, dict)
        if not isinstance(workspace, dict):
            self.fail("environment did not return a workspace grant")
        workspace_id = workspace.get("workspace_id")

        with mock.patch(
            "boardbringup.application.services.run_dft_apply",
            side_effect=fake_run_dft_apply,
        ) as apply_spy:
            job_payload, _ = self._call(
                "POST",
                f"/api/v1/dft/plans/{plan_id}/apply",
                {
                    "workspace_id": workspace_id,
                    "output_name": "verified-delivery",
                    "idempotency_key": "contract-apply-1",
                },
            )
            job_id = job_payload.get("job_id")
            self.assertIsInstance(job_id, str)
            if not isinstance(job_id, str):
                self.fail("apply did not return a job_id")

            deadline = time.monotonic() + 20.0
            job: dict[str, object] = job_payload
            while time.monotonic() < deadline:
                job, _ = self._call("GET", f"/api/v1/jobs/{job_id}?after=0")
                if job.get("status") in {
                    "delivered",
                    "reuse_only",
                    "refused",
                    "completed",
                    "failed",
                    "cancelled",
                }:
                    break
                time.sleep(0.05)
            self.assertEqual(job.get("status"), "delivered", json.dumps(job, ensure_ascii=False))
            self.assertEqual(apply_spy.call_count, 1)

        result = job.get("result")
        self.assertIsInstance(result, dict)
        if not isinstance(result, dict):
            self.fail("delivered job has no result payload")
        dft_result = result.get("dft_result")
        self.assertIsInstance(dft_result, dict)
        if not isinstance(dft_result, dict):
            self.fail("delivered job has no dft_result")
        self.assertIs(dft_result.get("delivered"), True)
        verification = dft_result.get("verification")
        self.assertIsInstance(verification, dict)
        if isinstance(verification, dict):
            self.assertIs(verification.get("passed"), True)
            gate_results = verification.get("results")
            self.assertIsInstance(gate_results, list)
            if isinstance(gate_results, list):
                gate_ids = {
                    item.get("gate_id") for item in gate_results if isinstance(item, dict)
                }
                self.assertEqual(
                    gate_ids,
                    {
                        "explicit_save",
                        "reopen_readback",
                        "ratline_zero",
                        "detailed_drc",
                        "testpoint_export",
                    },
                )

        artifact = result.get("artifact")
        self.assertIsInstance(artifact, dict)
        if not isinstance(artifact, dict):
            self.fail("delivered job has no artifact record")
        self.assertEqual(artifact.get("kind"), "dft_project")
        artifact_id = artifact.get("artifact_id")
        artifact_path = artifact.get("path")
        self.assertIsInstance(artifact_id, str)
        self.assertIsInstance(artifact_path, str)
        if not isinstance(artifact_id, str) or not isinstance(artifact_path, str):
            self.fail("artifact record is incomplete")
        output_path = Path(artifact_path)
        self.assertTrue(output_path.is_dir())
        self.assertNotEqual(output_path.resolve(), _BOARD_A.resolve())
        self.assertEqual(source_sha256(output_path), source_sha256(_BOARD_A))

        new_project, _ = self._call(
            "POST", "/api/v1/projects/from-artifact", {"artifact_id": artifact_id}
        )
        self.assertIsInstance(new_project.get("grant_id"), str)
        new_source = Path(str(new_project.get("source_path")))
        self.assertEqual(new_source.resolve(), output_path.resolve())
        self.assertNotEqual(new_source.resolve(), _BOARD_A.resolve())

        rebuilt = self._inspect(str(new_project.get("grant_id")), "offline")
        rebuilt_ir = rebuilt.get("board_payload")
        self.assertIsInstance(rebuilt_ir, dict)
        self.assertIsInstance(rebuilt.get("snapshot_id"), str)

        revealed, _ = self._call(
            "POST", f"/api/v1/artifacts/{artifact_id}/reveal", {}
        )
        self.assertIs(revealed.get("revealed"), True)
        self.desktop.reveal_path.assert_called_once_with(output_path)

        self.assertEqual(source_sha256(_BOARD_A), stored_grant.source_sha256)

    def test_shutdown_endpoint_stops_the_loopback_server(self) -> None:
        self._exchange()
        payload, _ = self._call("POST", "/api/v1/server/shutdown", {})
        self.assertIs(payload.get("shutting_down"), True)
        waiter = threading.Thread(target=self.server.wait, name="studio-wait", daemon=True)
        waiter.start()
        waiter.join(timeout=10.0)
        self.assertFalse(waiter.is_alive(), "Studio server did not stop after shutdown request")

    def test_shutdown_rejects_late_spec_and_apply_calls_with_stale_plan(self) -> None:
        from boardbringup.application.contracts import ApplicationError
        from boardbringup.studio.state import (
            ApplyRequest,
            ConfirmSpecRequest,
            EditSpecRequest,
            SpecRequest,
        )

        self._exchange()
        grant = self._sample_board_a()
        grant_id = grant.grant_id
        inspected = self._inspect(grant_id, "offline")
        snapshot_id = str(inspected["snapshot_id"])
        plan = self._plan(grant_id, "offline")
        plan_id = str(plan["plan_id"])
        draft, _ = self._call(
            "POST",
            "/api/v1/spec-drafts",
            {"grant_id": grant_id, "snapshot_id": snapshot_id},
        )
        doc_id = str(draft["doc_id"])
        revision = int(draft["revision"])
        edit_req = EditSpecRequest.model_validate({
            "expected_revision": revision,
            "spec": draft["spec"],
            "coverage": draft["coverage"],
        })

        self.server.state.shutdown()
        for label, call in (
            ("create_spec", lambda: self.server.state.create_spec(
                SpecRequest(grant_id=grant_id, snapshot_id=snapshot_id),
            )),
            ("edit_spec", lambda: self.server.state.edit_spec(doc_id, edit_req)),
            ("confirm_spec", lambda: self.server.state.confirm_spec(
                doc_id, ConfirmSpecRequest(
                    expected_revision=revision,
                    expected_snapshot_id=snapshot_id,
                    acknowledge_defaults=True,
                ),
            )),
            ("apply_plan", lambda: self.server.state.apply_plan(
                plan_id, ApplyRequest(output_name="late-after-stop"),
            )),
        ):
            with self.subTest(call=label):
                with self.assertRaises(ApplicationError) as caught:
                    call()
                self.assertEqual(caught.exception.code, "STALE_PLAN")


if __name__ == "__main__":
    unittest.main()
