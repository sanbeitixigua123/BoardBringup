"""Contract tests for the deterministic ``.eext`` entry extension and protocol launch.

The tests build the real checked-in extension sources into a temporary archive,
validate the packaged manifest and JavaScript/HTML safety properties, and
exercise the one-time-ticket launch path against a real loopback StudioServer.
Native browser opening is replaced by a desktop mock; no EDA client is started.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from boardbringup.studio import DesktopAdapter, StudioServer
from boardbringup.studio.launcher import (
    LaunchRequest,
    build_eext,
    launch_from_uri,
    parse_launch_uri,
    probe_and_launch_existing,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_EXTENSION_ROOT = _REPO_ROOT / "extensions" / "lceda-pro-entry"
_BAT_PATH = _REPO_ROOT / "安装EDA插件.bat"
_MEMBERS = [
    "dist/index.js",
    "extension.json",
    "iframe/guide.html",
    "images/logo.png",
    "locales/en.json",
    "locales/zh-Hans.json",
]
_MANIFEST_FIELDS = {
    "name",
    "uuid",
    "displayName",
    "description",
    "version",
    "publisher",
    "engines",
    "license",
    "categories",
    "keywords",
    "images",
    "activationEvents",
    "entry",
    "dependentExtensions",
    "headerMenus",
}
_VALID_URI = (
    "boardbringup://launch?v=1&action=dft"
    "&project=%E7%94%B2%E8%8B%AF&uuid=abc_123"
)


def _register_functions(value: object) -> list[str]:
    functions: list[str] = []
    if isinstance(value, dict):
        function = value.get("registerFn")
        if isinstance(function, str):
            functions.append(function)
        for child in value.values():
            functions.extend(_register_functions(child))
    elif isinstance(value, list):
        for child in value:
            functions.extend(_register_functions(child))
    return functions


class LaunchUriContractTest(unittest.TestCase):
    """``boardbringup://`` is a narrow, explicit and strictly parsed capability."""

    def test_valid_launch_uri_is_parsed(self) -> None:
        request = parse_launch_uri(_VALID_URI)
        self.assertEqual(request.action, "dft")
        self.assertEqual(request.project, "甲苯")
        self.assertEqual(request.uuid, "abc_123")

        self.assertEqual(parse_launch_uri("boardbringup://launch?v=1").action, "open")
        self.assertEqual(
            parse_launch_uri("boardbringup://launch/?v=1&action=workbench").action,
            "workbench",
        )

    def test_unsafe_or_unknown_launch_uris_are_rejected(self) -> None:
        invalid = {
            "empty": "",
            "blank": "   ",
            "other-host": "boardbringup://other?v=1&action=open",
            "other-scheme": "https://launch?v=1&action=open",
            "bare-scheme": "boardbringup://launch",
            "missing-version": "boardbringup://launch?action=open",
            "wrong-version": "boardbringup://launch?v=2&action=open",
            "unknown-action": "boardbringup://launch?v=1&action=delete",
            "token": "boardbringup://launch?v=1&action=open&token=secret",
            "path": "boardbringup://launch?v=1&action=open&path=C:/board",
            "url": "boardbringup://launch?v=1&action=open&url=https://example.test",
            "port": "boardbringup://launch?v=1&action=open&port=1234",
            "unknown-parameter": "boardbringup://launch?v=1&action=open&extra=1",
            "duplicate-key": "boardbringup://launch?v=1&v=1&action=open",
            "duplicate-action": "boardbringup://launch?v=1&action=open&action=dft",
            "duplicate-project": (
                "boardbringup://launch?v=1&action=open&project=a&project=b"
            ),
            "too-many-fields": (
                "boardbringup://launch?v=1&action=open&project=a&uuid=b&extra=c"
            ),
            "traversal": "boardbringup://launch?v=1&action=open&project=../escape",
            "traversal-encoded": (
                "boardbringup://launch?v=1&action=open&project=%2E%2E%2Fescape"
            ),
            "slash": "boardbringup://launch?v=1&action=open&project=a/b",
            "backslash": "boardbringup://launch?v=1&action=open&project=a%5Cb",
            "dot-dot-in-name": "boardbringup://launch?v=1&action=open&project=a..b",
            "control": "boardbringup://launch?v=1&action=open&project=a%0Ab",
            "invalid-uuid": "boardbringup://launch?v=1&action=open&uuid=bad!",
            "long-uuid": (
                "boardbringup://launch?v=1&action=open&uuid=" + "a" * 65
            ),
            "empty-project": "boardbringup://launch?v=1&action=open&project=",
            "empty-uuid": "boardbringup://launch?v=1&action=open&uuid=",
            "fragment": "boardbringup://launch?v=1&action=open#fragment",
            "path-suffix": "boardbringup://launch/child?v=1&action=open",
            "invalid-percent": "boardbringup://launch?v=1&action=open&project=%ZZ",
            "leading-space": " boardbringup://launch?v=1&action=open",
            "trailing-space": "boardbringup://launch?v=1&action=open ",
            "control-in-uri": "boardbringup://launch?v=1&action=open\x00",
        }
        for label, uri in invalid.items():
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    parse_launch_uri(uri)

    def test_launch_request_model_rejects_invalid_fields(self) -> None:
        for values in (
            {"action": "unknown"},
            {"action": "open", "project": ".."},
            {"action": "open", "project": "a/b"},
            {"action": "open", "uuid": "bad uuid"},
        ):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    LaunchRequest(**values)


class EextBuildContractTest(unittest.TestCase):
    """Packaging is reproducible and the archive contents are contract-checked."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)

    def build(self, name: str, *, force: bool = False) -> Path:
        target = self.root / name
        result = build_eext(source_dir=_EXTENSION_ROOT, out=target, force=force)
        self.assertEqual(Path(str(result["path"])), target)
        return target

    def test_build_is_byte_deterministic_and_contains_every_member(self) -> None:
        first = self.build("first.eext")
        second = self.build("second.eext")
        first_bytes = first.read_bytes()
        second_bytes = second.read_bytes()

        self.assertEqual(hashlib.sha256(first_bytes).hexdigest(),
                         hashlib.sha256(second_bytes).hexdigest())
        self.assertEqual(first_bytes, second_bytes)
        with zipfile.ZipFile(first) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), _MEMBERS)
            self.assertTrue(all(info.date_time == (2026, 1, 1, 0, 0, 0)
                                for info in archive.infolist()))

        result = build_eext(source_dir=_EXTENSION_ROOT, out=self.root / "third.eext")
        self.assertEqual(result["members"], _MEMBERS)
        self.assertEqual(result["version"], "1.5.0")
        self.assertEqual(result["sha256"], hashlib.sha256(first_bytes).hexdigest())

    def test_build_refuses_to_overwrite_without_force(self) -> None:
        target = self.build("existing.eext")
        original = target.read_bytes()

        with self.assertRaises(FileExistsError):
            build_eext(source_dir=_EXTENSION_ROOT, out=target)

        forced = self.build("existing.eext", force=True)
        self.assertEqual(forced.read_bytes(), original)

    def test_packaged_manifest_and_entry_contract(self) -> None:
        archive_path = self.build("contract.eext")
        with zipfile.ZipFile(archive_path) as archive:
            manifest = json.loads(archive.read("extension.json").decode("utf-8"))
            entry = archive.read("dist/index.js").decode("utf-8")
            guide = archive.read("iframe/guide.html").decode("utf-8")

        self.assertIsInstance(manifest, dict)
        if not isinstance(manifest, dict):
            self.fail("extension.json must be an object")
        self.assertEqual(set(manifest) - _MANIFEST_FIELDS, set())
        missing = _MANIFEST_FIELDS - set(manifest)
        self.assertEqual(missing, set())

        uuid = manifest.get("uuid")
        self.assertIsInstance(uuid, str)
        if not isinstance(uuid, str):
            self.fail("manifest uuid is missing")
        self.assertRegex(uuid, r"^[0-9a-f]{32}$")

        engines = manifest.get("engines")
        self.assertIsInstance(engines, dict)
        if not isinstance(engines, dict):
            self.fail("manifest engines is missing")
        eda_engine = engines.get("eda")
        self.assertIsInstance(eda_engine, str)
        self.assertTrue(eda_engine)

        menus = manifest.get("headerMenus")
        self.assertIsInstance(menus, dict)
        if not isinstance(menus, dict):
            self.fail("manifest headerMenus is missing")
        for context in ("home", "schematic", "pcb"):
            with self.subTest(menu=context):
                self.assertIn(context, menus)
                self.assertIsInstance(menus[context], list)
                self.assertTrue(menus[context])
        functions = sorted(set(_register_functions(menus)))
        self.assertEqual(
            functions,
            ["about", "openDft", "openGuide", "openStudio", "openWorkbench"],
        )

        self.assertIn("var edaEsbuildExportName = (function (", entry)
        self.assertNotRegex(entry, r"https?://")
        self.assertNotRegex(entry, r"(?i)\btoken\b")
        for function in ("activate", *functions):
            with self.subTest(function=function):
                self.assertRegex(entry, r"\bfunction\s+" + re.escape(function) + r"\s*\(")
                self.assertRegex(
                    entry,
                    r"\b" + re.escape(function) + r"\s*:\s*" + re.escape(function) + r"\b",
                )

        self.assertNotRegex(guide, r"https?://")
        self.assertNotRegex(guide, r"(?:href|src)\s*=\s*[\"']https?://")
        self.assertNotIn("fetch(", guide)
        self.assertNotIn("XMLHttpRequest", guide)
        self.assertNotIn("/api/", guide)
        self.assertIn("connect-src 'none'", guide)
        self.assertIn("boardbringup://launch", guide)

    def test_packaged_archive_hashes_match_the_checked_in_sources(self) -> None:
        archive_path = self.build("hashes.eext")
        with zipfile.ZipFile(archive_path) as archive:
            for member in _MEMBERS:
                with self.subTest(member=member):
                    self.assertEqual(
                        archive.read(member), (_EXTENSION_ROOT / member).read_bytes()
                    )

    def test_install_batch_file_is_bom_free_and_uses_crlf(self) -> None:
        raw = _BAT_PATH.read_bytes()
        self.assertTrue(raw, "The EDA installer BAT file must not be empty")
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"),
                         "BAT file must not contain a UTF-8 BOM")
        without_crlf = raw.replace(b"\r\n", b"")
        self.assertNotIn(b"\n", without_crlf, "BAT file must not contain a bare LF")
        self.assertNotIn(b"\r", without_crlf, "BAT file must not contain a bare CR")
        self.assertTrue(raw.endswith(b"\r\n"), "BAT file must end with CRLF")


class ExistingStudioLaunchContractTest(unittest.TestCase):
    """A live Studio is reused through its authenticated internal launch route."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.runtime_path = self.root / "state" / "runtime.json"
        self.desktop = mock.Mock(spec=DesktopAdapter)
        self.server = StudioServer(
            port=0,
            workspace_dir=self.root / "workspace",
            desktop=self.desktop,
            write_runtime=True,
        )
        self.runtime_patch = mock.patch(
            "boardbringup.studio.launcher.runtime_file_path",
            return_value=self.runtime_path,
        )
        self.runtime_patch.start()
        self.addCleanup(self.runtime_patch.stop)
        self.server.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.desktop.open_browser.assert_not_called)

    def _request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, dict[str, object]]:
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Host": f"127.0.0.1:{self.server.port}",
            "Origin": self.server.url,
            "Content-Type": "application/json",
            "Connection": "close",
        }
        if token is not None:
            headers["X-Studio-Token"] = token
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8"))
        finally:
            connection.close()

    def _exchange(self, ticket: str) -> tuple[int, dict[str, object]]:
        return self._request("POST", "/api/v1/auth/exchange", {"token": ticket})

    def _write_runtime(self, value: object) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        self.runtime_path.write_text(json.dumps(value), encoding="utf-8")

    def _closed_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    def _token_from_url(self, launch_url: str) -> str:
        match = re.search(r"[#&]token=([A-Za-z0-9_-]+)", launch_url)
        self.assertIsNotNone(match, launch_url)
        if match is None:
            self.fail("launch URL has no bootstrap ticket")
        return match.group(1)

    def test_probe_reuses_the_port_and_issues_a_single_use_ticket(self) -> None:
        request = LaunchRequest(action="dft", project="甲苯", uuid="abc_123")
        launch_url = probe_and_launch_existing(request)
        self.assertIsNotNone(launch_url)
        if not isinstance(launch_url, str):
            self.fail("probe_and_launch_existing did not return a launch URL")
        self.assertRegex(
            launch_url,
            rf"^http://127\.0\.0\.1:{self.server.port}/#token=[A-Za-z0-9_-]+&action=dft$",
        )

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 200, payload)
        session_token = payload.get("session_token")
        self.assertIsInstance(session_token, str)

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("code"), "FORBIDDEN")

        environment_status, environment = self._request(
            "GET", "/api/v1/environment", token=str(session_token),
        )
        self.assertEqual(environment_status, 200, environment)
        self.assertEqual(
            environment.get("launch_hint"),
            {"action": "dft", "project": "甲苯", "uuid": "abc_123"},
        )

    def test_launch_from_uri_dry_run_reuses_the_existing_server(self) -> None:
        result = launch_from_uri(_VALID_URI, dry_run=True, desktop=self.desktop)
        self.assertEqual(result["mode"], "reused")
        self.assertEqual(result["action"], "dft")
        self.assertEqual(result["project"], "甲苯")
        self.assertEqual(result["uuid"], "abc_123")
        launch_url = result.get("url")
        self.assertIsInstance(launch_url, str)
        if not isinstance(launch_url, str):
            self.fail("launch_from_uri did not return a launch URL")
        self.assertIn(f"http://127.0.0.1:{self.server.port}/#token=", launch_url)
        self.assertTrue(launch_url.endswith("&action=dft"))

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 200, payload)
        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("code"), "FORBIDDEN")

        # No new Studio process is started for a discovered live instance.
        self.assertEqual(self.server.state.default_workspace.root_path,
                         (self.root / "workspace").resolve())

    def test_forged_runtime_state_falls_back_without_leaking_credentials(self) -> None:
        request = LaunchRequest(action="open")
        wrong_port = self._closed_port()
        cases = {
            "wrong-secret": {
                "pid": os.getpid(), "port": self.server.port,
                "control_secret": "not-the-live-control-secret",
                "url": f"http://127.0.0.1:{self.server.port}",
            },
            "wrong-port": {
                "pid": os.getpid(), "port": wrong_port,
                "control_secret": self.server.control_secret,
                "url": f"http://127.0.0.1:{wrong_port}",
            },
        }
        for label, state in cases.items():
            with self.subTest(case=label):
                self._write_runtime(state)
                self.assertIsNone(probe_and_launch_existing(request))
                result = launch_from_uri(
                    "boardbringup://launch?v=1&action=open", dry_run=True,
                    desktop=self.desktop,
                )
                self.assertEqual(result["mode"], "cold_dry_run")
                self.assertNotIn("url", result)
                rendered = json.dumps(result, ensure_ascii=False)
                self.assertNotIn(self.server.control_secret, rendered)
                self.assertNotIn("not-the-live-control-secret", rendered)
                self.assertNotIn(str(wrong_port), rendered)

        malformed = {
            "duplicate-field": (
                '{"pid": 1, "port": ' + str(self.server.port)
                + ', "port": ' + str(self.server.port) + '}'
            ).encode("utf-8"),
            "truncated-json": b'{"port": ',
            "non-object": b'["not-an-object"]',
            "control-credential": json.dumps({
                "pid": os.getpid(), "port": self.server.port,
                "control_secret": "bad\nsecret",
            }).encode("utf-8"),
        }
        for label, raw in malformed.items():
            with self.subTest(case=label):
                self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
                self.runtime_path.write_bytes(raw)
                self.assertIsNone(probe_and_launch_existing(request))
                result = launch_from_uri(
                    "boardbringup://launch?v=1&action=open", dry_run=True,
                    desktop=self.desktop,
                )
                self.assertEqual(result["mode"], "cold_dry_run")
                self.assertNotIn("url", result)
                self.assertNotIn(self.server.control_secret,
                                 json.dumps(result, ensure_ascii=False))

    def test_launch_from_uri_terminates_child_when_startup_times_out(self) -> None:
        fake_child = mock.MagicMock()
        fake_child.pid = 43210
        fake_child.poll.return_value = None
        monotonic_ticks = iter([0.0, 1.0, 9.0])

        with mock.patch(
            "boardbringup.studio.launcher.probe_and_launch_existing",
            side_effect=[None, None],
        ), mock.patch(
            "boardbringup.studio.launcher.read_runtime_state",
            return_value=None,
        ), mock.patch(
            "boardbringup.studio.launcher.subprocess.Popen",
            return_value=fake_child,
        ), mock.patch(
            "boardbringup.studio.launcher.time.monotonic",
            side_effect=lambda: next(monotonic_ticks, 9.0),
        ), mock.patch("boardbringup.studio.launcher.time.sleep"):
            result = launch_from_uri(
                "boardbringup://launch?v=1&action=open",
                desktop=self.desktop,
            )

        fake_child.terminate.assert_called_once_with()
        fake_child.wait.assert_called_once_with(timeout=2.0)
        self.assertEqual(result["mode"], "new")
        self.assertEqual(result["pid"], 43210)
        self.assertIs(result["started"], False)


if __name__ == "__main__":
    unittest.main()
