"""Lifecycle of the loopback-only threaded Studio HTTP server."""
from __future__ import annotations

import secrets
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from boardbringup.application import BoardBringupService
from .desktop import DesktopAdapter
from .launcher import remove_runtime_state, validate_launch_fields, write_runtime_state
from .routes import make_handler
from .security import StudioSecurity
from .state import StudioState


class StudioServer:
    def __init__(self, port: int = 0, *, state: StudioState | None = None,
                 service: BoardBringupService | None = None, desktop: DesktopAdapter | None = None,
                 workspace_dir: Path | None = None, project: Path | None = None,
                 write_runtime: bool = False) -> None:
        if not 0 <= port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if state is not None and (service is not None or desktop is not None or
                                  workspace_dir is not None or project is not None):
            raise ValueError("Pass either a state or state construction arguments")
        self._lock = threading.RLock()
        self._stopped = threading.Event()
        self._shutdown_started = False
        self._thread: threading.Thread | None = None
        self._write_runtime = write_runtime
        self.control_secret = secrets.token_urlsafe(32)
        self.security = StudioSecurity()
        self.state = state if state is not None else StudioState(
            service=service, desktop=desktop, workspace_dir=workspace_dir, project=project)
        self.service = self.state.service
        self.desktop = self.state.desktop
        try:
            self._httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(self))
            self._httpd.daemon_threads = True
        except BaseException:
            self.state.shutdown()
            raise
        self.port = int(self._httpd.server_port)
        self.url = f"http://127.0.0.1:{self.port}"
        self._bootstrap_url = f"{self.url}/#token={self.security.bootstrap_token}"

    @property
    def bootstrap_url(self) -> str:
        return self._bootstrap_url

    def record_launch_hint(self, action: str, project: str | None = None,
                           uuid: str | None = None) -> None:
        validate_launch_fields(action, project, uuid)
        self.state.record_launch_hint(action, project=project, uuid=uuid)

    def build_launch_url(self, action: str = "open", project: str | None = None,
                         uuid: str | None = None) -> str:
        validate_launch_fields(action, project, uuid)
        self.state.record_launch_hint(action, project=project, uuid=uuid)
        ticket = self.security.issue_bootstrap_ticket()
        return f"{self.url}/#token={ticket}&action={action}"

    def start(self) -> None:
        with self._lock:
            if self._shutdown_started:
                raise RuntimeError("Studio has already been shut down")
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._httpd.serve_forever,
                                            name="boardbringup-studio", daemon=True)
            self._thread.start()
            if self._write_runtime:
                try:
                    write_runtime_state(self.port, self.control_secret)
                except BaseException:
                    self.shutdown()
                    raise

    def wait(self) -> None:
        self._stopped.wait()

    def shutdown(self) -> None:
        with self._lock:
            if self._shutdown_started:
                return
            self._shutdown_started = True
            started = self._thread is not None
        try:
            if started:
                self._httpd.shutdown()
            self._httpd.server_close()
            self.state.shutdown()
        finally:
            try:
                if self._write_runtime:
                    remove_runtime_state(self.port, self.control_secret)
            finally:
                self._stopped.set()
