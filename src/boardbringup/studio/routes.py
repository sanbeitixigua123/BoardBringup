"""Explicit HTTP routes and fail-closed request handling (no CORS)."""
from __future__ import annotations

import json
import re
import secrets
import socket
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import ValidationError

from boardbringup.application import ApplicationError
from .launcher import validate_launch_fields
from .security import MAX_BODY_BYTES, STATIC_FILES
from .state import (ApplyRequest, ConfirmSpecRequest, EditSpecRequest, InspectRequest,
                    PlanRequest, RequestModel, SpecRequest, WorkbenchRequest)

if TYPE_CHECKING:
    from .server import StudioServer

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data: blob:; frame-src 'self' blob:; base-uri 'none'; form-action 'none'")


class ExchangeRequest(RequestModel):
    token: str


class InternalLaunchRequest(RequestModel):
    action: Literal["open", "dft", "workbench"] = "open"
    project: str | None = None
    uuid: str | None = None

    def model_post_init(self, context: object) -> None:
        validate_launch_fields(self.action, self.project, self.uuid)


class ProjectDialogRequest(RequestModel):
    kind: Literal["directory", "file"] = "directory"


class SampleRequest(RequestModel):
    name: str


class ArtifactRequest(RequestModel):
    artifact_id: str


class EdaSessionRequest(RequestModel):
    session_id: str


class RouteError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _unique_body_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate launch request field")
        result[key] = value
    return result


@dataclass(frozen=True)
class Response:
    body: bytes
    content_type: str = "application/json; charset=utf-8"
    status: int = 200
    csp: str = CSP
    shutdown: bool = False


def json_response(value: object, *, status: int = 200, shutdown: bool = False) -> Response:
    return Response(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                    status=status, shutdown=shutdown)


def dispatch(studio: StudioServer, method: str, path: str,
             query: str, raw: bytes) -> Response:
    state = studio.state
    if method == "GET" and path in STATIC_FILES:
        resource = Path(__file__).parent / "static" / STATIC_FILES[path]
        if not resource.is_file():
            raise RouteError(404, "NOT_FOUND", "Static resource is unavailable")
        content_type = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                        ".js": "text/javascript; charset=utf-8"}[resource.suffix]
        return Response(resource.read_bytes(), content_type)
    if method == "POST" and path == "/api/v1/auth/exchange":
        request = ExchangeRequest.model_validate_json(raw)
        return json_response({"session_token": studio.security.exchange_bootstrap_token(request.token)})
    if method == "GET" and path == "/api/v1/environment":
        return json_response(state.environment())
    if method == "GET" and path == "/api/v1/eda/sessions":
        return json_response({"sessions": state.list_eda_sessions()})
    if method == "POST" and path == "/api/v1/projects/from-eda-session":
        request = EdaSessionRequest.model_validate_json(raw)
        return json_response(state.register_from_eda_session(request.session_id).model_dump(mode="json"))
    if method == "POST" and path == "/api/v1/dialogs/project":
        request = ProjectDialogRequest.model_validate_json(raw)
        if not state.try_begin_dialog():
            raise RouteError(409, "DIALOG_BUSY", "Another native dialog is already open")
        try:
            selected = (state.desktop.pick_project_file() if request.kind == "file"
                        else state.desktop.pick_project_dir())
            grant = state.service.register_project(selected) if selected is not None else None
        finally:
            state.end_dialog()
        return json_response({"cancelled": selected is None,
                              "project": grant.model_dump(mode="json") if grant is not None else None})
    if method == "POST" and path == "/api/v1/dialogs/workspace":
        RequestModel.model_validate_json(raw)
        if not state.try_begin_dialog():
            raise RouteError(409, "DIALOG_BUSY", "Another native dialog is already open")
        try:
            selected = state.desktop.pick_workspace_dir()
            workspace = state.service.register_workspace(selected) if selected is not None else None
            if workspace is not None:
                with state._lock:
                    state.default_workspace = workspace
        finally:
            state.end_dialog()
        return json_response({"cancelled": selected is None,
                              "workspace": workspace.model_dump(mode="json") if workspace is not None else None})
    if method == "POST" and path == "/api/v1/projects/sample":
        return json_response(state.register_sample(SampleRequest.model_validate_json(raw).name).model_dump(mode="json"))
    match = re.fullmatch(r"/api/v1/projects/([^/]+)/inspect", path)
    if method == "POST" and match:
        return json_response(state.inspect(match[1], InspectRequest.model_validate_json(raw)))
    if method == "POST" and path == "/api/v1/dft/plans":
        return json_response(state.create_plan(PlanRequest.model_validate_json(raw)))
    match = re.fullmatch(r"/api/v1/dft/plans/([^/]+)/apply", path)
    if method == "POST" and match:
        return json_response(state.apply_plan(match[1], ApplyRequest.model_validate_json(raw)))
    match = re.fullmatch(r"/api/v1/jobs/([^/]+)", path)
    if method == "GET" and match:
        parameters = parse_qs(query, keep_blank_values=True)
        if set(parameters) - {"after"}:
            raise RouteError(400, "INVALID_REQUEST", "Unknown job query parameter")
        after = parameters.get("after", ["0"])
        if len(after) != 1 or re.fullmatch(r"[0-9]{1,18}", after[0]) is None:
            raise RouteError(400, "INVALID_REQUEST", "after must be a nonnegative integer")
        return json_response(state.service.coordinator.get_job(match[1], after_seq=int(after[0])).model_dump(mode="json"))
    match = re.fullmatch(r"/api/v1/jobs/([^/]+)/cancel", path)
    if method == "POST" and match:
        RequestModel.model_validate_json(raw)
        return json_response(state.service.coordinator.cancel(match[1]).model_dump(mode="json"))
    if method == "POST" and path == "/api/v1/spec-drafts":
        return json_response(state.create_spec(SpecRequest.model_validate_json(raw)).model_dump(mode="json"))
    match = re.fullmatch(r"/api/v1/spec-drafts/([^/]+)", path)
    if method == "PATCH" and match:
        return json_response(state.edit_spec(match[1], EditSpecRequest.model_validate_json(raw)).model_dump(mode="json"))
    match = re.fullmatch(r"/api/v1/spec-drafts/([^/]+)/confirm", path)
    if method == "POST" and match:
        return json_response(state.confirm_spec(match[1], ConfirmSpecRequest.model_validate_json(raw)).model_dump(mode="json"))
    if method == "POST" and path == "/api/v1/workbenches":
        return json_response(state.export_workbench(WorkbenchRequest.model_validate_json(raw)))
    match = re.fullmatch(r"/api/v1/artifacts/([^/]+)/preview", path)
    if method == "GET" and match:
        artifact = state.service.grants.verify_artifact(match[1])
        if artifact.kind != "workbench_html":
            raise RouteError(403, "ARTIFACT_KIND_FORBIDDEN", "Only workbench HTML can be previewed")
        # Exported workbenches contain inline code. Isolate that code from Studio's origin.
        return Response(artifact.path.read_bytes(), "text/html; charset=utf-8", csp=(
            "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'"))
    match = re.fullmatch(r"/api/v1/artifacts/([^/]+)/preview-ticket", path)
    if method == "POST" and match:
        RequestModel.model_validate_json(raw)
        artifact = state.service.grants.verify_artifact(match[1])
        if artifact.kind != "workbench_html":
            raise RouteError(403, "ARTIFACT_KIND_FORBIDDEN", "Only workbench HTML can be previewed")
        ticket = studio.security.issue_preview_ticket(artifact.artifact_id)
        return json_response({"preview_url": f"/preview/{ticket}"})
    match = re.fullmatch(r"/preview/([A-Za-z0-9_-]{16,128})", path)
    if method == "GET" and match:
        artifact_id = studio.security.consume_preview_ticket(match[1])
        artifact = state.service.grants.verify_artifact(artifact_id)
        if artifact.kind != "workbench_html":
            raise RouteError(403, "ARTIFACT_KIND_FORBIDDEN", "Only workbench HTML can be previewed")
        return Response(artifact.path.read_bytes(), "text/html; charset=utf-8", csp=(
            "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'"))
    match = re.fullmatch(r"/api/v1/artifacts/([^/]+)/reveal", path)
    if method == "POST" and match:
        RequestModel.model_validate_json(raw)
        artifact = state.service.grants.verify_artifact(match[1])
        state.desktop.reveal_path(artifact.path)
        return json_response({"revealed": True})
    if method == "POST" and path == "/api/v1/projects/from-artifact":
        request = ArtifactRequest.model_validate_json(raw)
        artifact = state.service.grants.verify_artifact(request.artifact_id)
        if artifact.kind != "dft_project":
            raise RouteError(403, "ARTIFACT_KIND_FORBIDDEN", "Only delivered DFT projects can be registered")
        grant = state.service.register_project(
            artifact.path, board_name=artifact.board_name, pcb_uuid=artifact.pcb_uuid,
        )
        return json_response(grant.model_dump(mode="json"))
    if method == "POST" and path == "/api/v1/server/shutdown":
        RequestModel.model_validate_json(raw)
        return json_response({"shutting_down": True}, shutdown=True)
    raise RouteError(404, "NOT_FOUND", "Unknown route")


def make_handler(studio: StudioServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        # HTTP/1.0 and explicit close avoid request smuggling/pipelining across rejected bodies.
        server_version = "BoardBringupStudio"
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, format: str, *args: object) -> None:
            # Never log credentials, request URLs, or user filesystem paths.
            return

        def send_error(self, code: int, message: str | None = None,
                       explain: str | None = None) -> None:
            self._send(json_response({"error": message or "HTTP request rejected",
                                      "code": "INVALID_REQUEST"}, status=code))

        def parse_request(self) -> bool:
            if not super().parse_request():
                return False
            if not studio.security.validate_host(self.headers.get_all("Host", []),
                                                 f"127.0.0.1:{studio.port}"):
                self._send(json_response({"error": "Invalid Host", "code": "INVALID_HOST"}, status=403))
                return False
            return True

        def _send(self, response: Response) -> None:
            self.close_connection = True
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(response.body)))
            self.send_header("Content-Security-Policy", response.csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.body)
            self.wfile.flush()
            if response.status >= 400:
                # Drain already-arrived small request bytes so Winsock sends FIN instead of RST.
                try:
                    self.connection.settimeout(0.0)
                    remaining = 65536
                    while remaining > 0:
                        chunk = self.connection.recv(min(remaining, 4096))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        self.connection.settimeout(15)
                    except OSError:
                        pass
            try:
                self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass

        def _drain_small_body(self) -> None:
            if self.headers.get_all("Transfer-Encoding", []):
                return
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or re.fullmatch(r"[0-9]+", lengths[0]) is None:
                return
            value = lengths[0].lstrip("0") or "0"
            if len(value) > 5:
                return
            size = int(value)
            if 0 < size <= 65536:
                self.rfile.read(size)

        def _handle(self) -> None:
            drained = False
            try:
                target = urlsplit(self.path)
                path = target.path
                if target.scheme or target.netloc or target.fragment or not path.startswith("/"):
                    raise RouteError(400, "INVALID_REQUEST", "Only origin-form request targets are allowed")
                decoded = unquote(path)
                if ".." in decoded or "\\" in decoded or "\x00" in decoded:
                    raise RouteError(404, "NOT_FOUND", "Unknown route")
                internal_launch = self.command == "POST" and path == "/api/v1/internal/launch"
                if internal_launch:
                    browser_headers = [name for name in self.headers if name.lower() in
                                       ("origin", "referer", "referrer", "x-studio-token") or
                                       name.lower().startswith("sec-fetch-")]
                    controls = self.headers.get_all("X-BoardBringup-Control", [])
                    if browser_headers or len(controls) != 1 or not secrets.compare_digest(
                            controls[0].encode("utf-8"), studio.control_secret.encode("utf-8")):
                        self._drain_small_body()
                        drained = True
                        raise RouteError(403, "FORBIDDEN", "Invalid internal launch authorization")
                    if target.query:
                        raise RouteError(400, "INVALID_REQUEST", "Internal launch does not accept query parameters")
                length = 0
                if self.command in ("POST", "PATCH", "DELETE"):
                    if not internal_launch and not studio.security.validate_origin(self.headers.get_all("Origin", []), studio.url):
                        self._drain_small_body()
                        drained = True
                        raise RouteError(403, "INVALID_ORIGIN", "Invalid Origin")
                    if self.headers.get_all("Transfer-Encoding", []):
                        raise RouteError(400, "INVALID_REQUEST", "Transfer-Encoding is not supported")
                    lengths = self.headers.get_all("Content-Length", [])
                    if len(lengths) > 1 or (lengths and re.fullmatch(r"[0-9]+", lengths[0]) is None):
                        raise RouteError(400, "INVALID_REQUEST", "Invalid Content-Length")
                    # Compare digit counts before int conversion (arbitrarily large headers).
                    value = lengths[0].lstrip("0") or "0" if lengths else "0"
                    if len(value) > len(str(MAX_BODY_BYTES)) or int(value) > MAX_BODY_BYTES:
                        raise RouteError(413, "BODY_TOO_LARGE", "Request body exceeds 2 MiB")
                    length = int(value)
                if path.startswith("/api/v1/") and not internal_launch and not (
                    self.command == "POST" and path == "/api/v1/auth/exchange"
                ):
                    tokens = self.headers.get_all("X-Studio-Token", [])
                    if len(tokens) != 1 or not studio.security.validate_session_token(tokens[0]):
                        if not drained:
                            self._drain_small_body()
                            drained = True
                        raise RouteError(401, "UNAUTHORIZED", "Valid X-Studio-Token required")
                raw = self.rfile.read(length) if length else b"{}"
                drained = True
                if length and len(raw) != length:
                    raise RouteError(400, "INVALID_REQUEST", "Truncated request body")
                if self.command in ("POST", "PATCH", "DELETE"):
                    parsed_body = json.loads(raw, object_pairs_hook=_unique_body_fields) if internal_launch else json.loads(raw)
                    if not isinstance(parsed_body, dict):
                        raise RouteError(400, "INVALID_REQUEST", "JSON request body must be an object")
                if internal_launch:
                    content_types = self.headers.get_all("Content-Type", [])
                    if len(content_types) != 1 or content_types[0].partition(";")[0].strip().lower() != "application/json":
                        raise RouteError(400, "INVALID_REQUEST", "Internal launch requires application/json")
                    request = InternalLaunchRequest.model_validate_json(raw)
                    response = json_response({"launch_url": studio.build_launch_url(
                        request.action, project=request.project, uuid=request.uuid)})
                else:
                    response = dispatch(studio, self.command, path, target.query, raw)
            except RouteError as error:
                response = json_response({"error": str(error), "code": error.code}, status=error.status)
            except PermissionError as error:
                response = json_response({"error": str(error), "code": "FORBIDDEN"}, status=403)
            except ApplicationError as error:
                status = {"GRANT_NOT_FOUND": 404, "JOB_NOT_FOUND": 404, "INVALID_REQUEST": 400,
                          "UNSAFE_OUTPUT_PATH": 403, "SOURCE_CHANGED": 409, "STALE_PLAN": 409,
                          "SPEC_UNCONFIRMED": 409, "SPEC_COVERAGE_GAP": 409, "JOB_BUSY": 409,
                          "AMBIGUOUS_BOARD": 409, "PARTIAL_SNAPSHOT": 409}.get(error.code, 500)
                response = json_response({"error": error.message, "code": error.code}, status=status)
            except ValidationError:
                response = json_response({"error": "Invalid JSON request or fields", "code": "INVALID_REQUEST"}, status=400)
            except ValueError as error:
                code = str(error).partition(":")[0]
                conflict = code in ("SPEC_UNCONFIRMED", "SPEC_COVERAGE_GAP", "STALE_PLAN", "SOURCE_CHANGED")
                response = json_response({"error": str(error), "code": code if conflict else "INVALID_REQUEST"},
                                         status=409 if conflict else 400)
            except FileNotFoundError:
                response = json_response({"error": "Requested file is unavailable", "code": "NOT_FOUND"}, status=404)
            except TimeoutError:
                response = json_response({"error": "Request body timed out", "code": "INVALID_REQUEST"}, status=400)
            except Exception:
                # Explicit failure, not a successful fallback; never expose tokens or tracebacks.
                response = json_response({"error": "Studio operation failed", "code": "INTERNAL_ERROR"}, status=500)
            try:
                self._send(response)
            finally:
                if response.shutdown:
                    threading.Thread(target=studio.shutdown, name="studio-shutdown", daemon=True).start()

        do_GET = _handle
        do_POST = _handle
        do_PATCH = _handle
        do_DELETE = _handle
        do_PUT = _handle
        do_HEAD = _handle
        do_OPTIONS = _handle
        do_TRACE = _handle
        do_CONNECT = _handle

    return Handler
