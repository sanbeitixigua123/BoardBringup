from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import uuid
from pathlib import Path

from boardbringup.dft.workflow import validate_dft_output_path
from boardbringup.eda.lceda_cli import _resolve_staging_source, source_sha256
from .contracts import (ApplicationError, ArtifactKind, ArtifactRecord,
                        ProjectGrant, WorkspaceGrant)


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _check_chain(path: Path) -> Path:
    candidate = Path(os.path.abspath(path.expanduser()))
    chain = (candidate, *candidate.parents)
    for item in chain:
        if _is_link(item):
            raise ApplicationError("UNSAFE_OUTPUT_PATH", f"Path contains a symlink or reparse point: {item}")
    return candidate


class PathGrantStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._projects: dict[str, ProjectGrant] = {}
        self._workspaces: dict[str, WorkspaceGrant] = {}
        self._artifacts: dict[str, ArtifactRecord] = {}
        self._allocated_paths: set[Path] = set()

    def register_project(self, path: Path, *, board_name: str | None = None, pcb_uuid: str | None = None) -> ProjectGrant:
        try:
            source_path = _check_chain(path)
            source_root = _check_chain(_resolve_staging_source(source_path)).resolve(strict=True)
            if not source_path.exists():
                raise FileNotFoundError(source_path)
            fingerprint = source_sha256(source_root)
        except (OSError, ValueError) as error:
            raise ApplicationError("UNSAFE_OUTPUT_PATH", str(error)) from error
        binding = json.dumps([str(source_root), str(source_path), fingerprint, board_name, pcb_uuid],
                             ensure_ascii=False, separators=(",", ":"))
        grant_id = "project-" + hashlib.sha256(binding.encode("utf-8")).hexdigest()[:20]
        grant = ProjectGrant(grant_id=grant_id, source_path=source_path, source_root=source_root,
                             source_sha256=fingerprint, board_name=board_name, pcb_uuid=pcb_uuid)
        with self._lock:
            self._projects[grant_id] = grant
        return grant

    def get_project(self, grant_id: str) -> ProjectGrant:
        with self._lock:
            grant = self._projects.get(grant_id)
        if grant is None:
            raise ApplicationError("GRANT_NOT_FOUND", f"Unknown project grant: {grant_id}")
        return grant

    def register_workspace(self, path: Path) -> WorkspaceGrant:
        try:
            root = _check_chain(path).resolve(strict=True)
        except (OSError, ValueError) as error:
            raise ApplicationError("UNSAFE_OUTPUT_PATH", str(error)) from error
        if not root.is_dir():
            raise ApplicationError("UNSAFE_OUTPUT_PATH", f"Workspace must be an existing directory: {root}")
        workspace_id = "workspace-" + hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:20]
        grant = WorkspaceGrant(workspace_id=workspace_id, root_path=root)
        with self._lock:
            self._workspaces[workspace_id] = grant
        return grant

    def get_workspace(self, workspace_id: str) -> WorkspaceGrant:
        with self._lock:
            workspace = self._workspaces.get(workspace_id)
        if workspace is None:
            raise ApplicationError("GRANT_NOT_FOUND", f"Unknown workspace grant: {workspace_id}")
        return workspace

    def allocate_output_path(self, workspace_id: str, source_grant_id: str, name: str, *, suffix: str = "") -> Path:
        workspace = self.get_workspace(workspace_id)
        source = self.get_project(source_grant_id)
        invalid_characters = '<>:"/\\|?*'
        reserved_names = {"CON", "PRN", "AUX", "NUL", *(f"COM{index}" for index in range(1, 10)),
                          *(f"LPT{index}" for index in range(1, 10))}
        if (not name or name in (".", "..") or ".." in name or name.endswith((" ", "."))
                or any(char in invalid_characters for char in name)
                or name.partition(".")[0].rstrip(" ").upper() in reserved_names
                or any(ord(char) < 32 or ord(char) == 127 for char in name)):
            raise ApplicationError("UNSAFE_OUTPUT_PATH", "Output name must be a safe single path segment")
        if suffix and (".." in suffix or suffix.endswith((" ", "."))
                       or any(char in invalid_characters or ord(char) < 32 or ord(char) == 127
                              for char in suffix)):
            raise ApplicationError("UNSAFE_OUTPUT_PATH", "Output suffix is unsafe")
        if f"{name}{suffix}".partition(".")[0].rstrip(" ").upper() in reserved_names:
            raise ApplicationError("UNSAFE_OUTPUT_PATH", "Output name must be a safe single path segment")
        base = workspace.root_path / f"{name}{suffix}"
        try:
            validate_dft_output_path(source.source_root, base)
            _check_chain(base.parent)
            base.resolve().relative_to(workspace.root_path)
        except (OSError, ValueError) as error:
            raise ApplicationError("UNSAFE_OUTPUT_PATH", str(error)) from error
        with self._lock:
            candidate = base
            index = 0
            while candidate in self._allocated_paths or _is_link(candidate) or candidate.exists():
                index += 1
                candidate = base.with_name(f"{base.stem}_{index}{base.suffix}")
            self._allocated_paths.add(candidate)
            return candidate

    def register_artifact(self, *, kind: ArtifactKind, path: Path, snapshot_id: str | None = None,
                          source_grant_id: str | None = None,
                          expected_sha256: str | None = None, board_name: str | None = None,
                          pcb_uuid: str | None = None, workspace_id: str | None = None) -> ArtifactRecord:
        try:
            actual = _check_chain(path).resolve(strict=True)
            if workspace_id is not None:
                workspace = self.get_workspace(workspace_id)
                if not actual.is_relative_to(workspace.root_path):
                    raise ApplicationError("UNSAFE_OUTPUT_PATH", "Artifact path escapes the authorized workspace")
            fingerprint = source_sha256(actual)
        except ApplicationError:
            raise
        except (OSError, ValueError) as error:
            raise ApplicationError("SOURCE_CHANGED", str(error)) from error
        if expected_sha256 is not None and fingerprint != expected_sha256:
            raise ApplicationError("VERIFICATION_INCOMPLETE", "Artifact SHA256 differs from the verified delivery")
        record = ArtifactRecord(artifact_id="artifact-" + uuid.uuid4().hex, kind=kind,
                                path=actual, sha256=fingerprint, snapshot_id=snapshot_id,
                                source_grant_id=source_grant_id, board_name=board_name, pcb_uuid=pcb_uuid)
        with self._lock:
            self._artifacts[record.artifact_id] = record
        return record

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        with self._lock:
            record = self._artifacts.get(artifact_id)
        if record is None:
            raise ApplicationError("GRANT_NOT_FOUND", f"Unknown artifact: {artifact_id}")
        return record

    def verify_artifact(self, artifact_id: str) -> ArtifactRecord:
        record = self.get_artifact(artifact_id)
        try:
            _check_chain(record.path)
            if not record.path.exists() or source_sha256(record.path) != record.sha256:
                raise ValueError("Artifact is missing or its SHA256 changed")
        except (OSError, ValueError) as error:
            raise ApplicationError("SOURCE_CHANGED", str(error)) from error
        return record

    def list_recent_projects(self) -> tuple[ProjectGrant, ...]:
        with self._lock:
            return tuple(reversed(tuple(self._projects.values())))
