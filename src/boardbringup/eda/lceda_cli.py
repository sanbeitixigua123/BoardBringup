"""Official CLI adapter: isolated copies, validated responses and native operations."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypeAlias, TypeVar

from boardbringup.ir.models import (
    BoardSelector, CircuitIR, FrozenModel, IrPad, IrTestPoint, IrTrack, RawBoard,
)
from boardbringup.ir.normalize import normalize_raw_board

from .ports import (
    BackendCapabilities, DrcProfile, DrcReport, DrcViolation, EditorSession,
    NetRef, RatlinePage, Readback, SilkscreenWrite, StagedProject, TestPointEntry, TestPointReport,
    ValidatedWritePlan, WriteReceipt,
)

JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)
_BRIDGE = Path(__file__).parent / "bridge" / "read_board.js"
_PROBE_USER_PROJECT_BRIDGE = Path(__file__).parent / "bridge" / "probe_user_project.js"
_MAX_PRIMITIVE_ARGS_LENGTH = 8000
_PrimitiveRequest = TypeVar("_PrimitiveRequest", ValidatedWritePlan, WriteReceipt)


class LcedaCliError(RuntimeError):
    """Native command failed or returned an invalid/incomplete response."""


class DoctorReport(FrozenModel):
    available: bool
    executable: str | None = None
    version: str | None = None
    errors: tuple[str, ...] = ()


class _NativeWriteResult(FrozenModel):
    created_ids: tuple[str, ...]
    testpoints: tuple[IrTestPoint, ...]
    tracks: tuple[IrTrack, ...]
    silkscreen: tuple[SilkscreenWrite, ...]
    pads: tuple[IrPad, ...] | None = None


def _layer_id(value: str) -> int:
    names = {"TopLayer": 1, "BottomLayer": 2, "TopSilkscreen": 3,
             "BottomSilkscreen": 4, "BoardOutline": 11, "MultiLayer": 12, "Mechanical14": 14}
    if value in names:
        return names[value]
    match = re.fullmatch(r"(?:Layer_)?([0-9]+)", value)
    if match is not None:
        result = int(match.group(1))
        if 0 < result <= 2**53 - 1:
            return result
    match = re.fullmatch(r"InnerLayer([0-9]+)", value)
    if match is not None and 1 <= int(match.group(1)) <= 30:
        return int(match.group(1)) + 14
    raise LcedaCliError(f"Unknown layer: {value!r}")


def _canonical_layer(value: str) -> str:
    result = _layer_id(value)
    return {1: "TopLayer", 2: "BottomLayer", 3: "TopSilkscreen", 4: "BottomSilkscreen",
            11: "BoardOutline", 12: "MultiLayer", 14: "Mechanical14"}.get(result, f"Layer_{result}")


def _near_point(first: tuple[float, float], second: tuple[float, float]) -> bool:
    return math.hypot(first[0] - second[0], first[1] - second[1]) <= 0.11


def _testpoint_matches(actual: IrTestPoint, expected: IrTestPoint) -> bool:
    return (actual.pad_type == expected.pad_type == "TEST" and actual.net == expected.net and
            actual.layer == _canonical_layer(expected.layer) and
            _near_point((actual.x, actual.y), (expected.x, expected.y)))


def _pad_matches(actual: IrPad, expected: IrTestPoint, pad_diameter_mil: float) -> bool:
    return (actual.pad_type == "TEST" and actual.hole_diameter == 0 and
            abs(actual.width - pad_diameter_mil) <= 0.11 and abs(actual.height - pad_diameter_mil) <= 0.11 and
            actual.net == expected.net and actual.layer == _canonical_layer(expected.layer) and
            _near_point((actual.x, actual.y), (expected.x, expected.y)))


def _track_matches(actual: IrTrack, expected: IrTrack) -> bool:
    endpoints = ((_near_point(actual.start, expected.start) and _near_point(actual.end, expected.end)) or
                 (_near_point(actual.start, expected.end) and _near_point(actual.end, expected.start)))
    return (actual.net == expected.net and actual.layer == _canonical_layer(expected.layer) and
            abs(actual.width - expected.width) <= 0.11 and endpoints)


def _silkscreen_matches(actual: SilkscreenWrite, expected: SilkscreenWrite) -> bool:
    return (actual.text == expected.text and actual.layer == _canonical_layer(expected.layer) and
            _near_point((actual.x, actual.y), (expected.x, expected.y)) and
            abs(actual.height - expected.height) <= 0.11)


def discover_executable() -> Path | None:
    """Discover without launching the editor; explicit overrides fail visibly."""

    override = os.environ.get("LCEDA_PRO_BIN")
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_file():
            raise LcedaCliError(f"LCEDA_PRO_BIN is not a file: {candidate}")
        return candidate.resolve()
    for command in ("lceda-pro", "lceda-pro.exe"):
        located = shutil.which(command)
        if located:
            return Path(located).resolve()
    roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
             Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        roots.extend([Path(local_appdata), Path(local_appdata) / "Programs"])
    for root in roots:
        for folder in ("JLCEDA-Pro", "JLCEDA Pro", "LCEDA-Pro", "EasyEDA-Pro"):
            candidate = root / folder / "lceda-pro.exe"
            if candidate.is_file():
                return candidate.resolve()
    return None


def _json_value(value: object) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise LcedaCliError("CLI JSON contains a non-finite number")
        return value
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise LcedaCliError("CLI JSON object keys must be strings")
            result[key] = _json_value(item)
        return result
    raise LcedaCliError(f"Unsupported CLI JSON type: {type(value).__name__}")


def _object(value: object, label: str) -> dict[str, JsonValue]:
    converted = _json_value(value)
    if not isinstance(converted, dict):
        raise LcedaCliError(f"{label} must be a JSON object")
    return converted


def _native_drc_report(value: dict[str, JsonValue]) -> DrcReport:
    """Validate native checkDetailed counters before accepting its violations."""

    state = value.get("state")
    failed_items = value.get("failedItems")
    total = value.get("totalCount")
    records = value.get("violations")
    problems: list[str] = []
    if state not in ("passed", "failed"):
        problems.append(f"Native DRC state is not complete: {state!r}")
    if type(failed_items) is not int or failed_items != 0:
        problems.append(f"Native DRC failedItems must be integer zero: {failed_items!r}")
    if type(total) is not int or total < 0:
        problems.append(f"Native DRC totalCount must be a nonnegative integer: {total!r}")
    if not isinstance(records, list) or len(records) != total:
        problems.append("Native DRC violations are missing or do not match totalCount")
    if state == "passed" and isinstance(records, list) and records:
        problems.append("Native DRC passed state conflicts with nonempty violations")
    if state == "failed" and total == 0:
        problems.append("Native DRC failed state conflicts with zero violations")
    if value.get("complete") is False or value.get("code") == "INCOMPLETE_RESULT":
        problems.append("Native DRC explicitly marked the result incomplete")
    if problems:
        return DrcReport(status="INCOMPLETE_RESULT", errors=tuple(problems))
    if not isinstance(records, list):
        raise LcedaCliError("INCOMPLETE_RESULT: native DRC violations must be a list")

    violations: list[DrcViolation] = []
    occurrences: dict[str, int] = {}
    for item in records:
        record = _object(item, "INCOMPLETE_RESULT: native DRC violation")
        rule = record.get("ruleName") or record.get("errorType")
        if not isinstance(rule, str) or not rule.strip():
            raise LcedaCliError("INCOMPLETE_RESULT: native DRC violation has no ruleName/errorType")
        object_ids: list[str] = []
        for key in ("obj1", "obj2"):
            object_id = record.get(key)
            if object_id is None or object_id == "":
                continue
            if isinstance(object_id, bool) or not isinstance(object_id, (str, int)):
                raise LcedaCliError(f"INCOMPLETE_RESULT: native DRC {key} has an invalid identity")
            if str(object_id).strip():
                object_ids.append(str(object_id))
        encoded = json.dumps(record, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        occurrence = occurrences.get(digest, 0)
        occurrences[digest] = occurrence + 1
        message = record.get("message")
        severity = record.get("severity")
        violations.append(DrcViolation.model_validate({
            "id": f"native-drc:{digest}:{occurrence}", "rule_id": rule,
            "message": message if isinstance(message, str) and message else encoded,
            "object_ids": object_ids, "net_names": record.get("net_names", record.get("netNames", [])),
            "severity": "warning" if isinstance(severity, str) and severity.lower() == "warning" else "error",
        }))
    return DrcReport.model_validate({
        "status": "COMPLETE", "violations": violations,
        "checked_rule_ids": value.get("checked_rule_ids", value.get("checkedRuleIds", [])),
        "errors": value.get("errors", []),
    })


def _csv_coordinate_mil(value: str) -> float:
    """Read finite CSV coordinates, converting optional mm/inch suffixes to mil."""

    match = re.fullmatch(
        r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(mil|mm|inch)?\s*",
        value, flags=re.IGNORECASE,
    )
    if match is None:
        raise LcedaCliError(f"Invalid testpoint coordinate: {value!r}")
    unit = (match.group(2) or "mil").lower()
    coordinate = float(match.group(1)) * {"mil": 1.0, "mm": 1000.0 / 25.4, "inch": 1000.0}[unit]
    if not math.isfinite(coordinate):
        raise LcedaCliError(f"Non-finite testpoint coordinate: {value!r}")
    return coordinate


def parse_cli_json(output: str) -> dict[str, JsonValue]:
    """Find the largest outer object despite leading/trailing CLI log lines."""

    decoder = json.JSONDecoder()
    candidates: list[tuple[int, dict[str, JsonValue]]] = []
    failures: list[str] = []
    for position, character in enumerate(output):
        if character != "{":
            continue
        try:
            value, consumed = decoder.raw_decode(output[position:])
        except json.JSONDecodeError as error:
            failures.append(str(error))
            continue
        if isinstance(value, dict):
            candidates.append((consumed, _object(value, "CLI response")))
    if not candidates:
        detail = failures[0] if failures else "No JSON object found"
        raise LcedaCliError(f"Invalid CLI response: {detail}; output={output[-2000:]!r}")
    return max(candidates, key=lambda item: item[0])[1]


def _is_link(path: Path) -> bool:
    """Detect Windows junctions too, including on supported Python 3.11."""

    if path.is_symlink():
        return True
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _resolve_session_path(path: Path) -> Path | None:
    candidate = path.absolute()
    if not candidate.is_absolute():
        raise ValueError("EDA session path cannot be made absolute")
    for node in (*reversed(candidate.parents), candidate):
        if _is_link(node):
            raise ValueError("EDA session path contains a symlink or reparse point")
    if not candidate.exists():
        return None
    resolved = candidate.resolve(strict=True)
    if _is_link(resolved):
        raise ValueError("EDA session path resolves to a symlink or reparse point")
    return resolved


def _session_project_parts(raw_name: str) -> tuple[str, ...]:
    if not raw_name:
        return ()
    parts = tuple(re.split(r"[/\\]", raw_name.lstrip("/\\")))
    for part in parts:
        device = part.partition(".")[0].rstrip(" ")
        if (not part or part in (".", "..") or part.endswith((" ", "."))
                or re.search(r'[<>:"|?*\x00-\x1f\x7f]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                                device, re.IGNORECASE)):
            raise ValueError("EDA project name contains an unsafe path segment")
    return parts


def _local_session_project(team_raw: JsonValue, parts: tuple[str, ...]) -> Path | None:
    if (not parts or not isinstance(team_raw, str) or not team_raw.strip()
            or re.search(r'[<>"|?*\x00-\x1f\x7f]', team_raw)
            or team_raw.replace("\\", "/").startswith("//")):
        return None
    team_path = Path(team_raw)
    if any(":" in part for part in team_path.parts if part != team_path.anchor):
        return None
    team_root = _resolve_session_path(team_path)
    if team_root is None or not team_root.is_dir():
        return None
    candidates = [team_root.joinpath(*parts)]
    if not parts[-1].lower().endswith((".eprj3", ".eprj2")):
        candidates.append(team_root.joinpath(*parts[:-1], f"{parts[-1]}.eprj3"))
        candidates.append(team_root.joinpath(*parts[:-1], f"{parts[-1]}.eprj2"))
    for candidate in candidates:
        resolved = _resolve_session_path(candidate)
        if resolved is None:
            continue
        if not resolved.is_relative_to(team_root):
            raise ValueError("EDA project path escapes its local team directory")
        if resolved.is_file() and resolved.suffix.lower() in (".eprj3", ".eprj2"):
            return resolved
        if resolved.is_dir() and any(
            child.suffix.lower() == ".eprj3" and not _is_link(child) and child.is_file()
            for child in resolved.iterdir()
        ):
            return resolved
    return None


def _resolve_staging_source(original: Path) -> Path:
    """Treat a folder-based project's manifest and companion files as one source."""

    if original.is_file() and original.suffix.lower() == ".eprj3":
        parent = original.parent
        if parent.is_dir() and ((parent / "pcb").is_dir() or (parent / "sch").is_dir()):
            if _is_link(parent):
                raise ValueError("Project symlinks/junctions are not supported")
            return parent
    return original


def _resolve_open_target(staged_path: Path, *, manifest_name: str | None = None) -> Path:
    """Use the native manifest when opening a staged folder-based project."""

    manifests: list[Path] = []
    if staged_path.is_dir():
        manifests = [
            path for path in staged_path.iterdir()
            if path.suffix.lower() == ".eprj3" and not _is_link(path) and path.is_file()
        ]
    if manifest_name is not None:
        for manifest in manifests:
            if manifest.name == manifest_name:
                return manifest
        raise LcedaCliError(f"Requested manifest is missing or unsafe in the staged copy: {manifest_name}")
    preferred = staged_path / f"{staged_path.name}.eprj3"
    if preferred in manifests:
        return preferred
    if len(manifests) == 1:
        return manifests[0]
    return staged_path


def source_sha256(source: Path) -> str:
    """Fingerprint file bytes or a deterministic tree, rejecting external links."""

    source = Path(source)
    if _is_link(source):
        raise ValueError(f"Project symlinks are not supported: {source}")
    if source.is_file():
        with source.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    if not source.is_dir():
        raise FileNotFoundError(f"Project does not exist: {source}")
    digest = hashlib.sha256()
    entries = sorted(source.rglob("*"), key=lambda entry: entry.relative_to(source).as_posix())
    for entry in entries:
        if _is_link(entry):
            raise ValueError(f"Project links/junctions are not supported: {entry}")
        relative = entry.relative_to(source).as_posix().encode("utf-8")
        digest.update(b"D" if entry.is_dir() else b"F")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        if entry.is_file():
            with entry.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        elif not entry.is_dir():
            raise ValueError(f"Unsupported project entry: {entry}")
    return digest.hexdigest()


def stage_readonly_copy(
    source: Path, selector: BoardSelector | None = None, *, base_dir: Path | None = None,
) -> tuple[StagedProject, Callable[[], None]]:
    """Stage a unique copy; the caller must close the session before cleanup."""

    original = Path(source).expanduser()
    if _is_link(original):
        raise ValueError("Project symlinks/junctions are not supported")
    source_root = _resolve_staging_source(original)
    manifest_name = original.resolve(strict=True).name if source_root != original else None
    original = source_root.resolve(strict=True)
    fingerprint = source_sha256(original)
    if base_dir is not None:
        base_dir = Path(base_dir).resolve(strict=True)
        if not base_dir.is_dir():
            raise ValueError("Staging base_dir must be a directory")
        if original.is_dir() and base_dir.is_relative_to(original):
            raise ValueError("Staging directory must be outside the source project")
    temporary = Path(tempfile.mkdtemp(prefix="bb_stage_", dir=base_dir))
    staged_path = temporary / original.name

    def cleanup() -> None:
        try:
            if source_sha256(original) != fingerprint:
                raise LcedaCliError("Source project SHA256 changed during inspection")
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    try:
        if original.is_dir():
            shutil.copytree(original, staged_path)
        else:
            shutil.copy2(original, staged_path)
        if source_sha256(staged_path) != fingerprint or source_sha256(original) != fingerprint:
            raise LcedaCliError("Source changed or staged copy fingerprint does not match")
        staged = StagedProject(source_path=original, staged_path=staged_path,
                               source_sha256=fingerprint, selector=selector or BoardSelector(),
                               manifest_name=manifest_name)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return staged, cleanup


def stage_writable_copy(
    source: Path, selector: BoardSelector | None = None, *, base_dir: Path | None = None,
) -> tuple[StagedProject, Callable[[], tuple[str, ...]]]:
    """Stage verified writable bytes; cleanup reports unreleased Windows handles."""

    original = Path(source).expanduser()
    if _is_link(original):
        raise ValueError("Project symlinks/junctions are not supported")
    source_root = _resolve_staging_source(original)
    manifest_name = original.resolve(strict=True).name if source_root != original else None
    original = source_root.resolve(strict=True)
    fingerprint = source_sha256(original)
    staging_base = Path(base_dir if base_dir is not None else tempfile.gettempdir()).resolve(strict=True)
    if not staging_base.is_dir():
        raise ValueError("Staging base_dir must be a directory")
    if original.is_dir() and staging_base.is_relative_to(original):
        raise ValueError("Staging directory must be outside the source project")
    temporary = Path(tempfile.mkdtemp(prefix="bb_stage_", dir=staging_base)).resolve(strict=True)
    staged_path = temporary / original.name

    def remove_temporary() -> tuple[str, ...]:
        # Validate the absolute deletion target before every recursive removal.
        failures: list[str] = []
        for attempt in range(4):
            if not temporary.exists():
                return ()
            if (temporary.resolve() != temporary or temporary.parent != staging_base or
                    temporary == original or temporary.is_relative_to(original) or _is_link(temporary)):
                raise LcedaCliError(f"Refusing cleanup of an unsafe staging path: {temporary}")
            try:
                shutil.rmtree(temporary)
            except OSError as error:
                failures.append(f"attempt {attempt + 1}: {error}")
            if not temporary.exists():
                return ()
            if attempt < 3:
                time.sleep(0.25)
        detail = "; ".join(failures) or "directory still exists after removal"
        return (f"Writable staging cleanup warning: {temporary} remains after 4 attempts ({detail})",)

    def cleanup() -> tuple[str, ...]:
        source_error: LcedaCliError | None = None
        try:
            if source_sha256(original) != fingerprint:
                source_error = LcedaCliError("Source project SHA256 changed during writable staging")
        except (OSError, ValueError) as error:
            source_error = LcedaCliError(f"Unable to verify source project SHA256: {error}")
        cleanup_warnings = remove_temporary()
        if source_error is not None:
            for warning in cleanup_warnings:
                source_error.add_note(warning)
            raise source_error
        return cleanup_warnings

    try:
        if original.is_dir():
            shutil.copytree(original, staged_path)
        else:
            shutil.copy2(original, staged_path)
        if source_sha256(staged_path) != fingerprint or source_sha256(original) != fingerprint:
            raise LcedaCliError("Source changed or staged copy fingerprint does not match")
        staged = StagedProject(source_path=original, staged_path=staged_path,
                               source_sha256=fingerprint, selector=selector or BoardSelector(),
                               manifest_name=manifest_name)
    except BaseException as error:
        try:
            cleanup_warnings = cleanup()
        except LcedaCliError as cleanup_error:
            raise LcedaCliError(f"Staging failed: {error}; cleanup failed: {cleanup_error}") from cleanup_error
        for warning in cleanup_warnings:
            error.add_note(warning)
        raise
    return staged, cleanup


class LcedaCliBackend:
    """EDABackend implemented through the official executable, never a shell."""

    def __init__(self, executable: str | Path | None = None, *, timeout_ms: int = 120_000) -> None:
        if timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        self.executable = Path(executable) if executable is not None else discover_executable()
        self.timeout_ms = timeout_ms
        self._snapshots: dict[str, CircuitIR] = {}
        self._dirty_sessions: set[str] = set()

    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            read=True, write_testpoints=True, write_short_branches=True, write_silkscreen=True,
            save=True, persistent_readback=True, paginated_ratlines=True, detailed_drc=True,
            export_testpoints=True, via_mask_opening=False, bottom_placement=False, pour_rebuild=False,
        )

    def _run(self, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        if self.executable is None:
            raise LcedaCliError("lceda-pro was not found; set LCEDA_PRO_BIN to its executable")
        try:
            return subprocess.run(
                [str(self.executable), *arguments], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout_ms / 1000 + 30.0,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise LcedaCliError(f"lceda-pro {arguments[0]} failed: {error}") from error

    def _command(self, arguments: list[str]) -> dict[str, JsonValue]:
        process = self._run(arguments)
        response = parse_cli_json(process.stdout + "\n" + process.stderr)
        if process.returncode != 0 or response.get("ok") is not True:
            raise LcedaCliError(
                f"lceda-pro {arguments[0]} failed (exit={process.returncode}): "
                f"{json.dumps(response, ensure_ascii=False)}"
            )
        return response

    def doctor(self) -> DoctorReport:
        if self.executable is None:
            return DoctorReport(available=False, errors=("lceda-pro executable was not found",))
        try:
            process = self._run(["--help"])
            lines = [line.strip() for line in process.stdout.splitlines() if line.strip()]
            if process.returncode != 0 or not lines:
                raise LcedaCliError(f"--help failed (exit={process.returncode}): {process.stderr}")
            version = lines[0]
            if not version.startswith(("JLCEDA Pro ", "LCEDA Pro ", "EasyEDA Pro ")):
                raise LcedaCliError(f"Unrecognized CLI help banner: {version}")
            return DoctorReport(available=True, executable=str(self.executable), version=version)
        except LcedaCliError as error:
            return DoctorReport(available=False, executable=str(self.executable), errors=(str(error),))

    def session_list(self) -> dict[str, JsonValue]:
        return self._command(["session", "list"])

    def list_user_sessions(self) -> list[dict[str, object]]:
        """Describe live GUI projects through read-only session and project queries."""
        if self.executable is None:
            return []
        value = self.session_list().get("value")
        if not isinstance(value, list):
            raise LcedaCliError("session list returned a non-list value")
        sessions: list[dict[str, object]] = []
        for item in value:
            if not isinstance(item, dict) or item.get("status") != "alive" or item.get("origin") != "user":
                continue
            path = item.get("path")
            session_id = item.get("sessionId") or item.get("session_id") or item.get("id")
            if not isinstance(session_id, str) or not session_id:
                continue
            if path is not None and not isinstance(path, str):
                continue
            raw_title = item.get("title")
            title = raw_title.strip() if isinstance(raw_title, str) else ""
            try:
                if path and path.strip():
                    raw_path = path.strip()
                    if (re.search(r'[<>"|?*\x00-\x1f\x7f]', raw_path)
                            or raw_path.replace("\\", "/").startswith("//")):
                        continue
                    candidate = Path(raw_path)
                    if any(":" in part for part in candidate.parts if part != candidate.anchor):
                        continue
                    resolved = _resolve_session_path(candidate)
                    if resolved is None:
                        continue
                    if resolved.is_file():
                        if resolved.suffix.lower() not in (".eprj3", ".eprj2"):
                            continue
                    elif resolved.is_dir():
                        if not any(
                            child.suffix.lower() == ".eprj3" and not _is_link(child) and child.is_file()
                            for child in resolved.iterdir()
                        ):
                            continue
                    else:
                        continue
                    name, project_uuid = resolved.name, ""
                else:
                    if not _PROBE_USER_PROJECT_BRIDGE.is_file():
                        continue
                    info = self._command([
                        "invoke", "--session", session_id, "--ext-uuid", "eda",
                        "--code-file", str(_PROBE_USER_PROJECT_BRIDGE), "--timeout", "10000",
                    ]).get("value")
                    if not isinstance(info, dict):
                        continue
                    uuid = info.get("uuid")
                    project_uuid = uuid if isinstance(uuid, str) else ""
                    friendly = info.get("friendlyName")
                    friendly_name = friendly.strip() if isinstance(friendly, str) else ""
                    raw_name = info.get("name")
                    raw_name = raw_name if isinstance(raw_name, str) else ""
                    display_name = (
                        friendly_name or re.sub(r"^[\s/\\]+|[\s/\\]+$", "", raw_name)
                        or title or "未命名工程"
                    )
                    parts = _session_project_parts(raw_name)
                    resolved = _local_session_project(info.get("teamUuid"), parts)
                    name = resolved.name if resolved is not None else display_name
                    title = title or display_name
                is_directory = resolved is not None and resolved.is_dir()
                if resolved is not None and not is_directory and not resolved.is_file():
                    continue
            except (LcedaCliError, ValueError, OSError):
                # An unavailable project or unsafe path must not affect other sessions.
                continue
            record: dict[str, object] = {
                "session_id": session_id, "title": title or name, "name": name, "project_uuid": project_uuid,
            }
            if resolved is not None:
                record.update({
                    "path": str(resolved), "kind": "dir" if is_directory else "file",
                    "storage": "local", "importable": True, "note": "",
                })
            else:
                record.update({
                    "path": "", "kind": "cloud", "storage": "cloud", "importable": False,
                    "note": "当前为云端工程（无本地路径）；请在嘉立创 EDA 中导出或另存为本地 .eprj3/.eprj2 后选择导入。",
                })
            sessions.append(record)
        return sessions

    def open(self, project: StagedProject, *, writable: bool = False) -> EditorSession:
        if project.source_path.resolve() == project.staged_path.resolve():
            raise LcedaCliError("Refusing to open the source project directly")
        if project.staged_path.resolve().is_relative_to(project.source_path.resolve()):
            raise LcedaCliError("Staged copy must be outside the source project")
        if source_sha256(project.source_path) != project.source_sha256:
            raise LcedaCliError("Source project SHA256 no longer matches staging evidence")
        open_target = _resolve_open_target(project.staged_path, manifest_name=project.manifest_name)
        response = self._command(["open", "--path", str(open_target), "--headless"])
        value = _object(response.get("value"), "open value")
        session_id = value.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise LcedaCliError("open succeeded without value.sessionId")
        return EditorSession(session_id=session_id, project=project, writable=writable,
                             pcb_uuid=project.selector.pcb_uuid)

    def _invoke_args_json(
        self, session: EditorSession, operation: str, arguments: Mapping[str, JsonValue] | None,
    ) -> str:
        selector = session.project.selector
        snapshot = self._snapshots.get(session.session_id)
        payload: dict[str, JsonValue] = {
            "operation": operation, "pcbUuid": session.pcb_uuid or selector.pcb_uuid or
            (snapshot.pcb_uuid if snapshot is not None else None),
            "pcbName": selector.board_name,
        }
        if arguments:
            payload.update(arguments)
        return json.dumps(payload, ensure_ascii=False, allow_nan=False)

    def _invoke(
        self, session: EditorSession, operation: str, arguments: Mapping[str, JsonValue] | None = None,
    ) -> JsonValue:
        if not _BRIDGE.is_file():
            raise LcedaCliError(f"Packaged CLI bridge is missing: {_BRIDGE}")
        response = self._command([
            "invoke", "--session", session.session_id, "--ext-uuid", "eda",
            "--code-file", str(_BRIDGE), "--args",
            self._invoke_args_json(session, operation, arguments),
            "--timeout", str(self.timeout_ms),
        ])
        if "value" not in response:
            raise LcedaCliError("invoke response has no value key")
        return response["value"]

    def _primitive_batches(
        self, session: EditorSession, operation: str, key: str, request: _PrimitiveRequest,
        extra: Mapping[str, JsonValue] | None = None,
    ) -> list[tuple[_PrimitiveRequest, dict[str, JsonValue]]]:
        def arguments(batch: _PrimitiveRequest, *, compact: bool = False) -> dict[str, JsonValue]:
            # These fields are validated on the full request and retained in the receipt.
            # Native calls only need the identities and dimensions of their own primitives.
            exclude = {"nets", "evidence_ids", "created_ids"} if compact else None
            wire = _object(batch.model_dump(mode="json", exclude=exclude), key)
            return {**(extra or {}), key: wire}

        def fits(args: dict[str, JsonValue]) -> bool:
            # The Windows command line counts UTF-16 code units, including non-BMP text.
            size = len(self._invoke_args_json(session, operation, args).encode("utf-16-le")) // 2
            return size <= _MAX_PRIMITIVE_ARGS_LENGTH

        args = arguments(request)
        if fits(args):
            return [(request, args)]

        batches: list[tuple[_PrimitiveRequest, dict[str, JsonValue]]] = []
        empty = request.model_copy(update={"testpoints": (), "tracks": (), "silkscreen": ()})
        # Keep the full request intact in memory, and complete tracks before pads and labels.
        for field, records in (("tracks", request.tracks), ("testpoints", request.testpoints),
                               ("silkscreen", request.silkscreen)):
            start = 0
            previous: tuple[_PrimitiveRequest, dict[str, JsonValue]] | None = None
            for end in range(1, len(records) + 1):
                batch = empty.model_copy(update={field: records[start:end]})
                args = arguments(batch, compact=True)
                if not fits(args) and previous is not None:
                    batches.append(previous)
                    start = end - 1
                    batch = empty.model_copy(update={field: records[start:end]})
                    args = arguments(batch, compact=True)
                if not fits(args):
                    raise LcedaCliError(f"One {field} primitive exceeds the {_MAX_PRIMITIVE_ARGS_LENGTH}-character --args limit")
                previous = (batch, args)
            if previous is not None:
                batches.append(previous)
        return batches

    def read_board(self, session: EditorSession) -> RawBoard:
        payload = _object(self._invoke(session, "read_board"), "board snapshot")
        raw = RawBoard.model_validate({**payload, "source_path": session.project.source_path})
        if raw.source_kind != "online_cli" or raw.completeness != "full":
            raise LcedaCliError("Online bridge did not return a complete online_cli snapshot")
        selected = session.pcb_uuid or session.project.selector.pcb_uuid
        if selected is not None and raw.pcb_uuid != selected:
            raise LcedaCliError("Online bridge returned a different PCB UUID")
        if session.project.selector.board_name is not None and raw.board_name != session.project.selector.board_name:
            raise LcedaCliError("Online bridge returned a different board name")
        self._snapshots[session.session_id] = normalize_raw_board(raw)
        self._dirty_sessions.discard(session.session_id)
        return raw

    def close_destroy(self, session: EditorSession) -> None:
        failure: Exception | None = None
        try:
            response = self._command(["session", "close", "--session", session.session_id, "--destroy"])
            if response.get("value") is False:
                raise LcedaCliError("Session close returned boolean false")
        except Exception as error:
            failure = error
            raise
        finally:
            self._snapshots.pop(session.session_id, None)
            self._dirty_sessions.discard(session.session_id)
            if failure is not None:
                try:
                    self.abort(session)
                except Exception as abort_error:
                    raise LcedaCliError(
                        f"Session close failed: {failure}; abort also failed: {abort_error}"
                    ) from abort_error

    def abort(self, session: EditorSession) -> None:
        try:
            response = self._command(["session", "abort", "--session", session.session_id])
            if response.get("value") is False:
                raise LcedaCliError("Session abort returned boolean false")
        finally:
            self._snapshots.pop(session.session_id, None)
            self._dirty_sessions.discard(session.session_id)

    def apply(self, session: EditorSession, plan: ValidatedWritePlan) -> WriteReceipt:
        if session.session_id in self._dirty_sessions:
            raise LcedaCliError("Session snapshot is stale after writes; call read_board() before applying another plan")
        if not session.writable:
            raise LcedaCliError("Writing to a read-only inspection session is prohibited")
        snapshot = self._snapshots.get(session.session_id)
        if snapshot is None or snapshot.snapshot_id != plan.snapshot_id:
            raise LcedaCliError("Write plan is not bound to this session's current snapshot")
        if not (plan.testpoints or plan.tracks or plan.silkscreen):
            raise LcedaCliError("Write plan must contain at least one primitive")
        if any(point.pad_type != "TEST" for point in plan.testpoints):
            raise LcedaCliError("Write plan testpoints must use native TEST pads")
        native_nets = {net.name: net for net in snapshot.nets}
        for net in plan.nets:
            if (net.snapshot_id != plan.snapshot_id or net.name not in native_nets or
                    (net.id is not None and net.id != native_nets[net.name].id)):
                raise LcedaCliError(f"Write plan network reference does not exist: {net.name}")
        for primitive in (*plan.testpoints, *plan.tracks):
            if primitive.net not in native_nets:
                raise LcedaCliError(f"Write plan target network does not exist: {primitive.net}")
        for primitive in (*plan.testpoints, *plan.tracks, *plan.silkscreen):
            _layer_id(primitive.layer)

        batches = self._primitive_batches(session, "apply_write_plan", "plan", plan,
                                         {"padDiameterMil": plan.pad_diameter_mil})
        occupied_ids = {item.id for item in (*snapshot.pads, *snapshot.tracks, *snapshot.vias,
                                             *snapshot.components, *snapshot.pours, *snapshot.poured_regions,
                                             *snapshot.fills, *snapshot.regions)}
        occupied_ids.update(record["id"].removeprefix("string:") for record in snapshot.opaque_records
                            if record.get("kind") == "string" and isinstance(record.get("id"), str))
        self._dirty_sessions.add(session.session_id)
        results = [self._apply_batch(session, batch, args, occupied_ids) for batch, args in batches]
        return WriteReceipt(plan_id=plan.plan_id, snapshot_id=plan.snapshot_id,
                            created_ids=tuple(identity for result in results for identity in result.created_ids),
                            testpoints=tuple(point for result in results for point in result.testpoints),
                            tracks=tuple(track for result in results for track in result.tracks),
                            silkscreen=tuple(silk for result in results for silk in result.silkscreen),
                            evidence_ids=plan.evidence_ids, pad_diameter_mil=plan.pad_diameter_mil)

    def _apply_batch(
        self, session: EditorSession, plan: ValidatedWritePlan, args: dict[str, JsonValue],
        occupied_ids: set[str],
    ) -> _NativeWriteResult:
        value = _object(self._invoke(session, "apply_write_plan", args), "native write result")
        if "pads" in value and not isinstance(value["pads"], list):
            raise LcedaCliError("Native write result pads must be an array when provided")
        for field in ("created_ids", "testpoints", "tracks", "silkscreen"):
            if not isinstance(value.get(field), list):
                raise LcedaCliError(f"Native write result omitted the {field} array")
        try:
            result = _NativeWriteResult.model_validate_json(json.dumps(value, allow_nan=False), strict=True)
        except ValueError as error:
            raise LcedaCliError(f"Invalid native write result: {error}") from error
        if (len(result.testpoints) != len(plan.testpoints) or len(result.tracks) != len(plan.tracks) or
                len(result.silkscreen) != len(plan.silkscreen)):
            raise LcedaCliError("Native write result counts do not match the plan")
        for actual_tp, expected_tp in zip(result.testpoints, plan.testpoints, strict=True):
            if (not actual_tp.pad_id or actual_tp.id != f"tp:{actual_tp.pad_id}" or
                    not _testpoint_matches(actual_tp, expected_tp)):
                raise LcedaCliError(f"Native TEST pad does not match the plan: {actual_tp.id}")
        if result.pads is not None:
            pads = {pad.id: pad for pad in result.pads}
            expected_pad_ids = {point.pad_id for point in result.testpoints}
            if len(result.pads) != len(pads) or pads.keys() != expected_pad_ids:
                raise LcedaCliError("Native created pad identities do not match the testpoints")
            for actual_tp, expected_tp in zip(result.testpoints, plan.testpoints, strict=True):
                if not _pad_matches(pads[actual_tp.pad_id], expected_tp, plan.pad_diameter_mil):
                    raise LcedaCliError(f"Native created pad geometry does not match the plan: {actual_tp.pad_id}")
        for actual_track, expected_track in zip(result.tracks, plan.tracks, strict=True):
            if not _track_matches(actual_track, expected_track):
                raise LcedaCliError(f"Native track does not match the plan: {actual_track.id}")
        for actual_silk, expected_silk in zip(result.silkscreen, plan.silkscreen, strict=True):
            if not _silkscreen_matches(actual_silk, expected_silk):
                raise LcedaCliError(f"Native silkscreen does not match the plan: {actual_silk.id}")
        primitive_ids = (*[point.pad_id for point in result.testpoints],
                         *[track.id for track in result.tracks], *[silk.id for silk in result.silkscreen])
        if (len(result.created_ids) != len(primitive_ids) or
                len(set(primitive_ids)) != len(primitive_ids) or
                set(result.created_ids) != set(primitive_ids) or occupied_ids.intersection(primitive_ids)):
            raise LcedaCliError("Native write identities are missing, duplicated, or collide with the snapshot or another batch")
        occupied_ids.update(primitive_ids)
        return result

    def readback(self, session: EditorSession, receipt: WriteReceipt) -> Readback:
        # A reopened copy has a new snapshot. The saved native identities in the
        # receipt, rather than the previous session's cache, bind this verification.
        expected_ids = (*[point.pad_id for point in receipt.testpoints],
                        *[track.id for track in receipt.tracks], *[silk.id for silk in receipt.silkscreen])
        try:
            if not expected_ids or len(set(expected_ids)) != len(expected_ids):
                raise LcedaCliError("Readback receipt has no primitives or has duplicate native identities")
            batches = self._primitive_batches(session, "readback_receipt", "receipt", receipt)
            results = [self._readback_batch(session, batch, args) for batch, args in batches]
            return Readback(
                snapshot_id=receipt.snapshot_id, complete=all(result.complete for result in results),
                pads=tuple(pad for result in results for pad in result.pads),
                testpoints=tuple(point for result in results for point in result.testpoints),
                tracks=tuple(track for result in results for track in result.tracks),
                silkscreen=tuple(silk for result in results for silk in result.silkscreen),
                missing_ids=tuple(dict.fromkeys(identity for result in results for identity in result.missing_ids)),
                errors=tuple(error for result in results for error in result.errors),
            )
        except (LcedaCliError, ValueError, TypeError) as error:
            return Readback(snapshot_id=receipt.snapshot_id, complete=False,
                            missing_ids=tuple(dict.fromkeys(expected_ids)), errors=(str(error),))

    def _readback_batch(
        self, session: EditorSession, receipt: WriteReceipt, args: dict[str, JsonValue],
    ) -> Readback:
        value = _object(self._invoke(session, "readback_receipt", args), "native receipt readback")
        for field in ("pads", "testpoints", "tracks", "silkscreen", "missing_ids", "errors"):
            if not isinstance(value.get(field), list):
                raise LcedaCliError(f"Native readback omitted the {field} array")
        if type(value.get("complete")) is not bool:
            raise LcedaCliError("Native readback omitted an explicit boolean completion state")
        result = Readback.model_validate_json(
            json.dumps({**value, "snapshot_id": receipt.snapshot_id}, allow_nan=False), strict=True,
        )
        missing = list(result.missing_ids)
        errors = list(result.errors)
        valid_pads: list[IrPad] = []
        valid_testpoints: list[IrTestPoint] = []
        valid_tracks: list[IrTrack] = []
        valid_silkscreen: list[SilkscreenWrite] = []
        if not result.complete:
            errors.append("Native receipt readback was explicitly incomplete")

        expected_pad_ids = {point.pad_id for point in receipt.testpoints}
        expected_tp_ids = {point.id for point in receipt.testpoints}
        for label, records, ids in (
            ("pads", result.pads, expected_pad_ids),
            ("testpoints", result.testpoints, expected_tp_ids),
            ("tracks", result.tracks, {track.id for track in receipt.tracks}),
            ("silkscreen", result.silkscreen, {silk.id for silk in receipt.silkscreen}),
        ):
            returned_ids = [record.id for record in records]
            if len(set(returned_ids)) != len(returned_ids):
                errors.append(f"Native readback contains duplicate {label} identities")
            unexpected = sorted(set(returned_ids).difference(ids))
            if unexpected:
                errors.append(f"Native readback contains unexpected {label}: {unexpected}")

        for expected_tp in receipt.testpoints:
            pads = [pad for pad in result.pads if pad.id == expected_tp.pad_id]
            points = [point for point in result.testpoints if point.id == expected_tp.id]
            if not pads or not points:
                missing.append(expected_tp.pad_id)
            elif (len(pads) != 1 or len(points) != 1 or points[0].pad_id != expected_tp.pad_id or
                  not _pad_matches(pads[0], expected_tp, receipt.pad_diameter_mil) or
                  not _testpoint_matches(points[0], expected_tp) or
                  not _near_point((pads[0].x, pads[0].y), (points[0].x, points[0].y))):
                errors.append(f"Persistent TEST pad does not match the receipt: {expected_tp.pad_id}")
            else:
                valid_pads.append(pads[0])
                valid_testpoints.append(points[0])
        for expected_track in receipt.tracks:
            tracks = [track for track in result.tracks if track.id == expected_track.id]
            if not tracks:
                missing.append(expected_track.id)
            elif len(tracks) != 1 or not _track_matches(tracks[0], expected_track):
                errors.append(f"Persistent track does not match the receipt: {expected_track.id}")
            else:
                valid_tracks.append(tracks[0])
        for expected_silk in receipt.silkscreen:
            silkscreen = [silk for silk in result.silkscreen if silk.id == expected_silk.id]
            if not silkscreen:
                missing.append(expected_silk.id)
            elif len(silkscreen) != 1 or not _silkscreen_matches(silkscreen[0], expected_silk):
                errors.append(f"Persistent silkscreen does not match the receipt: {expected_silk.id}")
            else:
                valid_silkscreen.append(silkscreen[0])
        return Readback(snapshot_id=receipt.snapshot_id, pads=tuple(valid_pads),
                        testpoints=tuple(valid_testpoints), tracks=tuple(valid_tracks),
                        silkscreen=tuple(valid_silkscreen), missing_ids=tuple(dict.fromkeys(missing)),
                        errors=tuple(errors), complete=result.complete and not missing and not errors)

    def save(self, session: EditorSession) -> bool:
        if not session.writable:
            raise LcedaCliError("Saving a read-only inspection session is prohibited")
        value = self._invoke(session, "save")
        if value is not True:
            raise LcedaCliError("pcb_Document.save() did not return boolean true")
        return True

    def ratline_page(self, session: EditorSession, net: NetRef, cursor: str | None) -> RatlinePage:
        snapshot = self._snapshots.get(session.session_id)
        if snapshot is None or snapshot.snapshot_id != net.snapshot_id:
            raise LcedaCliError("Network reference is not bound to this session's current snapshot")
        matching = [item for item in snapshot.nets if item.name == net.name]
        if not matching or (net.id is not None and matching[0].id != net.id):
            raise LcedaCliError("Network reference does not exist in the current snapshot")
        value = _object(self._invoke(session, "ratline_page", {"net": net.name, "cursor": cursor}),
                        "ratline page")
        page = RatlinePage.model_validate({**value, "net": net})
        for item in page.ratlines:
            if item.net != net.name:
                raise LcedaCliError("Ratline page contains a different network")
        if page.errors or (not page.complete and (page.next_cursor is None or page.next_cursor == cursor)):
            raise LcedaCliError("Incomplete ratline page without a progressing cursor")
        if page.complete and page.next_cursor is not None:
            raise LcedaCliError("Ratline completion conflicts with a remaining cursor")
        return page

    def detailed_drc(self, session: EditorSession, profile: DrcProfile) -> DrcReport:
        try:
            value = _object(self._invoke(session, "detailed_drc", {
                "profile": {"ruleIds": list(profile.rule_ids)} if profile.rule_ids else {},
            }), "detailed DRC result")
            if "state" in value or "status" not in value:
                report = _native_drc_report(value)
                missing = sorted(set(profile.rule_ids).difference(report.checked_rule_ids))
                if report.status == "COMPLETE" and missing:
                    return DrcReport(status="INCOMPLETE_RESULT", violations=report.violations,
                                     checked_rule_ids=report.checked_rule_ids,
                                     errors=(*report.errors, f"Requested DRC rules were not checked: {missing}"))
                return report
            status = value.get("status")
            if value.get("complete") is False or value.get("code") == "INCOMPLETE_RESULT":
                status = "INCOMPLETE_RESULT"
            if status not in ("COMPLETE", "INCOMPLETE_RESULT", "RULE_ERROR"):
                raise LcedaCliError("Detailed DRC has no explicit recognized completion status")
            violations_value = value.get("violations")
            checked = value.get("checked_rule_ids", value.get("checkedRuleIds"))
            errors = value.get("errors", [])
            if not isinstance(violations_value, list) or not isinstance(checked, list):
                raise LcedaCliError("Detailed DRC omitted violations or checked rule IDs")
            violations: list[DrcViolation] = []
            for item in violations_value:
                record = _object(item, "DRC violation")
                violations.append(DrcViolation.model_validate({
                    "id": record.get("id"), "rule_id": record.get("rule_id", record.get("ruleId")),
                    "message": record.get("message"),
                    "object_ids": record.get("object_ids", record.get("objectIds", [])),
                    "net_names": record.get("net_names", record.get("netNames", [])),
                    "severity": record.get("severity", "error"),
                }))
            report = DrcReport.model_validate({"status": status, "violations": violations,
                                              "checked_rule_ids": checked, "errors": errors})
            missing = sorted(set(profile.rule_ids).difference(report.checked_rule_ids))
            if missing:
                return DrcReport(status="INCOMPLETE_RESULT", violations=report.violations,
                                 checked_rule_ids=report.checked_rule_ids,
                                 errors=(*report.errors, f"Requested DRC rules were not checked: {missing}"))
            return report
        except (LcedaCliError, ValueError, TypeError) as error:
            status = "INCOMPLETE_RESULT" if "INCOMPLETE_RESULT" in str(error) else "RULE_ERROR"
            return DrcReport(status=status, errors=(str(error),))

    def export_testpoints(self, session: EditorSession) -> TestPointReport:
        try:
            value = _object(self._invoke(session, "export_testpoints"), "testpoint export")
            text = value.get("csv")
            if not isinstance(text, str) or not text.strip():
                raise LcedaCliError("Testpoint export has no CSV text")
            canvas_positions: dict[str, tuple[float, float]] = {}
            tolerance = 0.0001
            if "pad_canvas_positions" in value:
                positions = value["pad_canvas_positions"]
                if not isinstance(positions, dict):
                    raise LcedaCliError("pad_canvas_positions must be an object")
                for pad_id, position in positions.items():
                    if not pad_id or not isinstance(position, list) or len(position) != 2:
                        raise LcedaCliError("Canvas positions must map pad identities to [x, y]")
                    cx, cy = position
                    if (isinstance(cx, bool) or not isinstance(cx, (int, float)) or
                            isinstance(cy, bool) or not isinstance(cy, (int, float)) or
                            not math.isfinite(cx) or not math.isfinite(cy)):
                        raise LcedaCliError(f"Canvas position must contain finite coordinates: {pad_id}")
                    canvas_positions[pad_id] = (float(cx), float(cy))
                tolerance = 0.15
            reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
            if not reader.fieldnames:
                raise LcedaCliError("Testpoint export has no CSV header")
            aliases = {"padid": "pad_id", "primitiveid": "pad_id", "netname": "net",
                       "network": "net", "side": "layer", "designator": "name", "testpoint": "name",
                       "number": "name", "centerx": "x", "centery": "y"}
            headers = {header: aliases.get(header.strip().lower().replace("_", "").replace(" ", ""),
                                          header.strip().lower()) for header in reader.fieldnames}
            normalized_headers = set(headers.values())
            if len(normalized_headers) != len(reader.fieldnames):
                raise LcedaCliError("Testpoint CSV contains duplicate/ambiguous column headers")
            if not {"net", "layer", "x", "y"}.issubset(normalized_headers):
                raise LcedaCliError(f"Unsupported testpoint CSV header: {reader.fieldnames}")
            snapshot = self._snapshots.get(session.session_id)
            if snapshot is None or session.session_id in self._dirty_sessions:
                snapshot = normalize_raw_board(self.read_board(session))
            entries: list[TestPointEntry] = []
            seen: set[str] = set()
            for row in reader:
                record: dict[str, str] = {}
                for header, item in row.items():
                    if header is None or not isinstance(item, str):
                        raise LcedaCliError("Malformed testpoint CSV row")
                    record[headers[header]] = item.strip()
                layer = {"1": "TopLayer", "2": "BottomLayer", "Top": "TopLayer",
                         "Bottom": "BottomLayer", "Top Layer": "TopLayer",
                         "Bottom Layer": "BottomLayer"}.get(record["layer"], record["layer"])
                x, y = _csv_coordinate_mil(record["x"]), _csv_coordinate_mil(record["y"])
                pad_id = record.get("pad_id")
                matches = [pad for pad in snapshot.pads if pad.pad_type == "TEST" and
                           pad.net == record["net"] and pad.layer == layer and
                           math.isclose(canvas_positions.get(pad.id, (pad.x, pad.y))[0], x,
                                        abs_tol=tolerance, rel_tol=0) and
                           math.isclose(canvas_positions.get(pad.id, (pad.x, pad.y))[1], y,
                                        abs_tol=tolerance, rel_tol=0) and
                           (pad_id is None or pad.id == pad_id)]
                if len(matches) != 1:
                    raise LcedaCliError("CSV testpoint cannot be uniquely bound to a snapshot TEST pad in mil")
                entry = TestPointEntry(pad_id=matches[0].id, net=record["net"], layer=layer,
                                       x=x, y=y, name=record.get("name"))
                if entry.pad_id in seen:
                    raise LcedaCliError(f"Duplicate exported TEST pad: {entry.pad_id}")
                seen.add(entry.pad_id)
                entries.append(entry)
            expected = {point.pad_id for point in snapshot.testpoints}
            if seen != expected:
                raise LcedaCliError("CSV export does not contain every snapshot testpoint")
            return TestPointReport(entries=tuple(sorted(entries, key=lambda entry: entry.pad_id)), complete=True)
        except (LcedaCliError, ValueError, TypeError, csv.Error) as error:
            return TestPointReport(complete=False, errors=(str(error),))


__all__ = ["DoctorReport", "LcedaCliBackend", "LcedaCliError", "discover_executable",
           "parse_cli_json", "source_sha256", "stage_readonly_copy", "stage_writable_copy"]
