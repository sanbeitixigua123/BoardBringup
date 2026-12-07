from __future__ import annotations

import importlib
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from boardbringup.eda.lceda_cli import LcedaCliBackend, _resolve_staging_source, source_sha256, stage_readonly_copy
from boardbringup.eda.ports import EditorSession
from boardbringup.ir.models import BoardSelector, CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board
from .contracts import InspectionResult


class CleanupError(RuntimeError):
    """Cleanup or source integrity failure, never eligible for auto fallback."""


@runtime_checkable
class _OfflineRead(Protocol):
    def __call__(self, project: Path, selector: BoardSelector) -> RawBoard: ...


def read_offline_project(path: Path, selector: BoardSelector) -> RawBoard:
    try:
        module = importlib.import_module("boardbringup.eda.offline")
    except ModuleNotFoundError as error:
        if error.name != "boardbringup.eda.offline":
            raise RuntimeError(f"Offline reader dependency is missing: {error.name}") from error
        raise RuntimeError("Offline .eprj2/.eprj3 inspection is not available; use online mode") from error
    reader: object = getattr(module, "read_project", None)
    if not isinstance(reader, _OfflineRead):
        raise RuntimeError("Offline adapter must expose read_project(project, selector) -> RawBoard")
    raw = reader(path, selector)
    if not isinstance(raw, RawBoard):
        raise TypeError("Offline reader must return a validated RawBoard")
    if raw.source_kind not in ("offline_eprj2", "offline_eprj3"):
        raise ValueError("Offline reader returned a non-offline source_kind")
    if selector.pcb_uuid is not None and raw.pcb_uuid != selector.pcb_uuid:
        raise ValueError("Offline reader returned a different PCB UUID")
    if selector.board_name is not None and raw.board_name != selector.board_name:
        raise ValueError("Offline reader returned a different board name")
    return raw


def read_online_project(path: Path, selector: BoardSelector, backend: LcedaCliBackend) -> RawBoard:
    project, cleanup = stage_readonly_copy(path, selector)
    session: EditorSession | None = None
    raw: RawBoard | None = None
    failure: Exception | None = None
    cleanup_errors: list[str] = []
    try:
        session = backend.open(project, writable=False)
        raw = backend.read_board(session)
    except Exception as error:
        failure = error
    finally:
        try:
            if session is not None:
                backend.close_destroy(session)
        except Exception as error:
            cleanup_errors.append(f"Session cleanup failed: {error}")
        finally:
            try:
                cleanup()
            except Exception as error:
                cleanup_errors.append(f"Staging cleanup/source verification failed: {error}")
    if cleanup_errors:
        if failure is not None:
            cleanup_errors.insert(0, f"Inspection failed: {failure}")
        raise CleanupError("; ".join(cleanup_errors)) from failure
    if failure is not None:
        raise failure
    if raw is None:
        raise RuntimeError("Online inspection did not return a board snapshot")
    return raw


def inspect_project(path: Path, selector: BoardSelector,
                    mode: Literal["auto", "online", "offline"] = "auto", *,
                    backend: LcedaCliBackend | None = None) -> InspectionResult:
    source_path = path.expanduser().resolve(strict=True)
    source_root = _resolve_staging_source(source_path).resolve(strict=True)
    before = source_sha256(source_root)
    if mode == "offline":
        raw = read_offline_project(source_path, selector)
    else:
        adapter = backend if backend is not None else LcedaCliBackend()
        if mode == "online":
            raw = read_online_project(source_path, selector, adapter)
        elif adapter.executable is None:
            raw = read_offline_project(source_path, selector)
        else:
            try:
                raw = read_online_project(source_path, selector, adapter)
            except CleanupError:
                raise
            except (RuntimeError, ValueError, OSError) as online_error:
                try:
                    raw = read_offline_project(source_path, selector)
                except (RuntimeError, ValueError, OSError, TypeError) as offline_error:
                    raise RuntimeError(
                        f"Online inspection failed: {online_error}; offline fallback failed: {offline_error}"
                    ) from offline_error
                payload = raw.model_dump()
                payload["warnings"] = (*raw.warnings, f"Auto mode used offline after online inspection failed: {online_error}")
                raw = RawBoard.model_validate(payload)
    after = source_sha256(source_root)
    if after != before:
        raise CleanupError("Source project changed during inspection")
    return InspectionResult(ir=normalize_raw_board(raw), source_path=source_path,
                            source_root=source_root, source_sha256=before)
