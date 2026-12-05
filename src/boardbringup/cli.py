"""Doctor and snapshot inspection, with a lazy offline-reader extension point."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Protocol, runtime_checkable

from boardbringup import __version__
from boardbringup.eda.lceda_cli import (
    DoctorReport, LcedaCliBackend, LcedaCliError, stage_readonly_copy,
)
from boardbringup.eda.ports import EditorSession
from boardbringup.ir.models import BoardSelector, CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board


@runtime_checkable
class _OfflineRead(Protocol):
    def __call__(self, project: Path, selector: BoardSelector) -> RawBoard: ...


class _CleanupError(RuntimeError):
    """Cleanup/source integrity failures must never be hidden by mode fallback."""


def _read_offline(path: Path, selector: BoardSelector) -> RawBoard:
    """Step 3 extension contract: eda.offline.read_project(path, selector)."""

    try:
        module = importlib.import_module("boardbringup.eda.offline")
    except ModuleNotFoundError as error:
        if error.name != "boardbringup.eda.offline":
            raise RuntimeError(f"Offline reader dependency is missing: {error.name}") from error
        raise RuntimeError(
            "Offline .eprj2/.eprj3 inspection is not available yet; "
            "use --mode online with lceda-pro installed"
        ) from error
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


def _read_online(path: Path, selector: BoardSelector, backend: LcedaCliBackend) -> RawBoard:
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
        raise _CleanupError("; ".join(cleanup_errors)) from failure
    if failure is not None:
        raise failure
    if raw is None:
        raise RuntimeError("Online inspection did not return a board snapshot")
    return raw


def _inspect(path: Path, selector: BoardSelector, mode: str) -> CircuitIR:
    if mode == "offline":
        return normalize_raw_board(_read_offline(path, selector))
    backend = LcedaCliBackend()
    if mode == "online":
        return normalize_raw_board(_read_online(path, selector, backend))
    if backend.executable is None:
        return normalize_raw_board(_read_offline(path, selector))
    try:
        return normalize_raw_board(_read_online(path, selector, backend))
    except _CleanupError:
        raise
    except (RuntimeError, ValueError, OSError) as online_error:
        try:
            raw = _read_offline(path, selector)
        except (RuntimeError, ValueError, OSError, TypeError) as offline_error:
            raise RuntimeError(
                f"Online inspection failed: {online_error}; offline fallback failed: {offline_error}"
            ) from offline_error
        warning = f"Auto mode used offline after online inspection failed: {online_error}"
        payload = raw.model_dump()
        payload["warnings"] = (*raw.warnings, warning)
        return normalize_raw_board(RawBoard.model_validate(payload))


def _doctor() -> DoctorReport:
    try:
        return LcedaCliBackend().doctor()
    except LcedaCliError as error:
        return DoctorReport(available=False, errors=(str(error),))


def _validate_output_path(source: Path, output: Path) -> None:
    resolved_source, resolved_output = source.resolve(), output.resolve()
    if resolved_output == resolved_source or (
        resolved_source.is_dir() and resolved_output.is_relative_to(resolved_source)
    ):
        raise ValueError("--out must be outside the source project; source projects are read-only")
    if output.exists() and resolved_source.is_file() and output.samefile(resolved_source):
        raise ValueError("--out must not be a link to the source project")
    if output.exists() and resolved_source.is_dir():
        for entry in resolved_source.rglob("*"):
            if entry.is_file() and output.samefile(entry):
                raise ValueError("--out must not be a hard link to a source project file")


def _summary(ir: CircuitIR) -> str:
    return "\n".join([
        f"Board: {ir.board_name}", f"Snapshot: {ir.snapshot_id}",
        f"Source: {ir.source_kind}; completeness: {ir.completeness}; units: {ir.unit}",
        f"Nets: {len(ir.nets)}; pads: {len(ir.pads)}; testpoints: {len(ir.testpoints)}; "
        f"pours: {len(ir.pours)}; poured regions: {len(ir.poured_regions)}; "
        f"ratlines: {len(ir.ratlines)}",
        *(f"Warning: {warning}" for warning in ir.warnings),
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boardbringup", description="BoardBringup board inspection")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser("doctor", help="Discover lceda-pro and read its --help version banner")
    doctor.add_argument("--json", action="store_true", help="Print structured diagnostic JSON")
    inspect = commands.add_parser("inspect", help="Read an isolated project copy and normalize its snapshot")
    inspect.add_argument("project_path", type=Path)
    inspect.add_argument("--mode", choices=("auto", "online", "offline"), default="auto",
                         help="auto: online when CLI is found, otherwise offline; fallback on read failure")
    inspect.add_argument("--board", metavar="NAME")
    inspect.add_argument("--pcb-uuid", metavar="UUID")
    inspect.add_argument("--json", action="store_true", help="Print CircuitIR JSON")
    inspect.add_argument("--out", type=Path, metavar="PATH", help="Write canonical CircuitIR JSON")
    options = parser.parse_args(argv)
    if options.command is None:
        parser.print_help()
        return 0
    try:
        if options.command == "doctor":
            report = _doctor()
            if options.json:
                print(report.model_dump_json(indent=2))
            else:
                print(f"lceda-pro: {report.executable or 'not found'}")
                if report.version:
                    print(f"Version: {report.version}")
                for error in report.errors:
                    print(f"Error: {error}")
            return 0 if report.available else 1
        path = options.project_path.expanduser().resolve(strict=True)
        if options.out is not None:
            _validate_output_path(path, options.out)
        selector = BoardSelector(board_name=options.board, pcb_uuid=options.pcb_uuid)
        ir = _inspect(path, selector, options.mode)
        if options.out is not None:
            canonical = json.dumps(ir.model_dump(mode="json"), ensure_ascii=False,
                                   sort_keys=True, indent=2, allow_nan=False)
            options.out.write_text(canonical + "\n", encoding="utf-8")
        print(ir.model_dump_json(indent=2) if options.json else _summary(ir))
        return 0
    except (RuntimeError, ValueError, OSError, TypeError) as error:
        print(f"boardbringup: {error}", file=sys.stderr)
        return 1
