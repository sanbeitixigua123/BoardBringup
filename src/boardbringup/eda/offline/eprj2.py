"""Deterministic read-only metadata reader for JLCEDA Pro ``.eprj2`` SQLite projects.

The reader opens the database through a SQLite read-only URI.  It never commits,
never creates journals and never fabricates board primitives: only structure
metadata is projected, so every returned snapshot is marked ``partial``.
"""

from __future__ import annotations

import json
import math
import sqlite3
import stat
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from boardbringup.ir.models import BoardSelector, RawBoard

JsonValue: TypeAlias = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]

SOURCE_KIND = "offline_eprj2"
_BASE_WARNING = (
    ".eprj2 offline reading only extracts SQLite structure metadata; components, nets, "
    "pads, tracks, vias, pours, fills, regions, ratlines and test points are not "
    "available offline (completeness=partial)"
)
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_link_or_reparse(path: Path) -> bool:
    """Detect symlinks and Windows reparse points without following the target."""

    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return isinstance(attributes, int) and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _reject_link_or_reparse(path: Path) -> None:
    try:
        linked = _is_link_or_reparse(path)
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Project path does not exist: {path}") from error
    if linked:
        raise ValueError("Refusing to follow a symlink or reparse point for an offline project")


def _json_scalar(value: object) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


def _json_safe(value: object) -> JsonValue:
    """Convert SQLite/JSON values into deterministic, finite JSON values."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        converted: dict[str, JsonValue] = {}
        for key in sorted(value, key=lambda item: str(item)):
            converted[str(key)] = _json_safe(value[key])
        return converted
    return str(value)


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


@dataclass(frozen=True)
class _PcbEntry:
    uuid: str | None
    name: str
    record: JsonValue


@dataclass(frozen=True)
class _Structure:
    ticket: JsonValue
    branch_uuid: JsonValue
    document: dict[str, object]


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name"
    ).fetchall()
    names: set[str] = set()
    for row in rows:
        name = row[0]
        if isinstance(name, str):
            names.add(name)
    return names


def _read_db_versions(connection: sqlite3.Connection, tables: set[str]) -> list[dict[str, JsonValue]]:
    if "db_versions" not in tables:
        return []
    rows = connection.execute("SELECT key, value FROM db_versions").fetchall()
    pairs: list[dict[str, JsonValue]] = []
    for row in rows:
        key = _json_scalar(row[0])
        value = _json_scalar(row[1])
        pairs.append({"key": key, "value": value})
    pairs.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=True))
    return pairs


def _read_projects(connection: sqlite3.Connection, tables: set[str]) -> list[dict[str, JsonValue]]:
    if "projects" not in tables:
        return []
    rows = connection.execute(
        "SELECT uuid, name, branch_uuid, pcb_count FROM projects ORDER BY uuid"
    ).fetchall()
    projects: list[dict[str, JsonValue]] = []
    for row in rows:
        projects.append({
            "uuid": _json_scalar(row[0]),
            "name": _json_scalar(row[1]),
            "branch_uuid": _json_scalar(row[2]),
            "pcb_count": _json_scalar(row[3]),
        })
    projects.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=True))
    return projects


def _decode_structure(value: object) -> dict[str, object]:
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            text = bytes(value).decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("project_structures.structure is not valid UTF-8") from error
    elif isinstance(value, str):
        text = value
    else:
        raise ValueError("project_structures.structure is not a text JSON document")
    try:
        parsed: object = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Malformed project_structures.structure JSON: {error.msg} "
            f"(line {error.lineno}, column {error.colno})"
        ) from error
    if not isinstance(parsed, dict):
        raise ValueError("project_structures.structure must be a JSON object")
    document: dict[str, object] = {}
    for key, item in parsed.items():
        if not isinstance(key, str):
            raise ValueError("project_structures.structure keys must be strings")
        document[key] = item
    return document


def _read_structure(connection: sqlite3.Connection, tables: set[str]) -> _Structure | None:
    if "project_structures" not in tables:
        return None
    row = connection.execute(
        "SELECT ticket, branch_uuid, structure FROM project_structures "
        "ORDER BY ticket DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return _Structure(
        ticket=_json_scalar(row[0]),
        branch_uuid=_json_scalar(row[1]),
        document=_decode_structure(row[2]),
    )


def _read_history_count(connection: sqlite3.Connection, tables: set[str]) -> int | None:
    if "history_data" not in tables:
        return None
    row = connection.execute("SELECT COUNT(*) FROM history_data").fetchone()
    if row is None:
        return None
    count = row[0]
    return count if isinstance(count, int) else None


def _pcb_id(key: object, item: dict[str, object]) -> str | None:
    return (
        _text(item.get("uuid"))
        or _text(item.get("id"))
        or _text(key)
    )


def _pcb_name(uuid: str | None, item: dict[str, object]) -> str:
    # JLCEDA Pro stores the display name under "title"; older builds use "name".
    name = _text(item.get("title")) or _text(item.get("name"))
    if name is not None:
        return name
    return uuid or "unnamed"


def _pcb_entries(structure: _Structure | None) -> list[_PcbEntry]:
    if structure is None:
        return []
    raw_pcbs = structure.document.get("pcbs")
    entries: list[_PcbEntry] = []
    if isinstance(raw_pcbs, dict):
        for key, value in raw_pcbs.items():
            if not isinstance(value, dict):
                uuid = _text(key)
                entries.append(_PcbEntry(uuid=uuid, name=uuid or "unnamed", record=_json_safe(value)))
                continue
            uuid = _pcb_id(key, value)
            entries.append(_PcbEntry(uuid=uuid, name=_pcb_name(uuid, value), record=_json_safe(value)))
    elif isinstance(raw_pcbs, list):
        for value in raw_pcbs:
            if not isinstance(value, dict):
                entries.append(_PcbEntry(uuid=None, name="unnamed", record=_json_safe(value)))
                continue
            uuid = _pcb_id(None, value)
            entries.append(_PcbEntry(uuid=uuid, name=_pcb_name(uuid, value), record=_json_safe(value)))
    entries.sort(key=lambda entry: (entry.name, entry.uuid or ""))
    return entries


def _select_pcb(entries: list[_PcbEntry], selector: BoardSelector) -> _PcbEntry | None:
    uuid_filter = selector.pcb_uuid
    name_filter = selector.board_name
    if uuid_filter is None and name_filter is None:
        return entries[0] if entries else None
    for entry in entries:
        if uuid_filter is not None and entry.uuid != uuid_filter:
            continue
        if name_filter is not None and entry.name != name_filter:
            continue
        return entry
    raise ValueError(
        "The requested PCB selector does not match any PCB in the .eprj2 structure "
        f"(uuid={uuid_filter!r}, board_name={name_filter!r})"
    )


def _structure_record(structure: _Structure | None) -> dict[str, JsonValue]:
    document = structure.document if structure is not None else {}
    return {
        "id": "structure",
        "kind": "structure",
        "structure_ticket": structure.ticket if structure is not None else None,
        "branch_uuid": structure.branch_uuid if structure is not None else None,
        "boards": _json_safe(document.get("boards")),
        "schematics": _json_safe(document.get("schematics")),
        "sheets": _json_safe(document.get("sheets")),
        "pcbs": _json_safe(document.get("pcbs")),
        "panels": _json_safe(document.get("panels")),
        "blockSymbols": _json_safe(document.get("blockSymbols")),
        "owner": _json_safe(document.get("owner")),
    }


class Eprj2Reader:
    """Read-only SQLite-backed ``.eprj2`` project reader."""

    def read(self, project: Path, selector: BoardSelector) -> RawBoard:
        path = Path(project)
        candidate = path.absolute()
        for node in (*reversed(candidate.parents), candidate):
            _reject_link_or_reparse(node)
        if not candidate.exists():
            raise FileNotFoundError(f"Project path does not exist: {path}")
        if not candidate.is_file():
            raise ValueError(".eprj2 reader requires a SQLite project file, not a directory")
        resolved = candidate.resolve(strict=True)
        _reject_link_or_reparse(resolved)
        # The mandated read-only URI keeps SQLite from creating or mutating files.
        uri = "file:" + urllib.parse.quote(resolved.as_posix()) + "?mode=ro"
        try:
            connection = sqlite3.connect(uri, uri=True)
        except sqlite3.Error as error:
            raise ValueError(f"Unable to open the .eprj2 project read-only: {error}") from error
        try:
            connection.execute("PRAGMA query_only = ON")
            tables = _table_names(connection)
            db_versions = _read_db_versions(connection, tables)
            projects = _read_projects(connection, tables)
            structure = _read_structure(connection, tables)
            history_count = _read_history_count(connection, tables)
        except sqlite3.Error as error:
            raise ValueError(f"Invalid or unreadable .eprj2 SQLite project: {error}") from error
        finally:
            connection.close()

        entries = _pcb_entries(structure)
        selected = _select_pcb(entries, selector)
        if selected is None:
            selected_name = selector.board_name or resolved.stem
            selected_uuid: str | None = None
        else:
            selected_name = selected.name
            selected_uuid = selected.uuid

        opaque_records: list[dict[str, JsonValue]] = [
            {"id": "db_versions", "kind": "db_versions", "values": db_versions},
            {
                "id": "project",
                "kind": "project",
                "uuid": projects[0]["uuid"] if projects else None,
                "name": projects[0]["name"] if projects else None,
                "branch_uuid": projects[0]["branch_uuid"] if projects else None,
                "pcb_count": projects[0]["pcb_count"] if projects else None,
                "projects": projects,
                "primary": projects[0] if projects else None,
            },
            _structure_record(structure),
            {
                "id": "structure_boards",
                "kind": "boards",
                "items": _json_safe(structure.document.get("boards")) if structure is not None else None,
            },
            {
                "id": "structure_schematics",
                "kind": "schematics",
                "items": _json_safe(structure.document.get("schematics")) if structure is not None else None,
            },
            {
                "id": "structure_sheets",
                "kind": "sheets",
                "items": _json_safe(structure.document.get("sheets")) if structure is not None else None,
            },
            {
                "id": "structure_pcbs",
                "kind": "pcbs",
                "items": [
                    {"uuid": entry.uuid, "name": entry.name, "record": entry.record}
                    for entry in entries
                ],
            },
            {
                "id": "history_data",
                "kind": "history_data",
                "history_data_count": history_count,
            },
        ]

        warnings = [_BASE_WARNING]
        if structure is None:
            warnings.append(
                "The .eprj2 project has no project_structures row; structure metadata is unavailable"
            )
        if not entries:
            warnings.append(
                "The .eprj2 project structure has no PCB entries; the board name falls back "
                "to the project file name"
            )

        return RawBoard(
            board_name=selected_name,
            pcb_uuid=selected_uuid,
            source_kind=SOURCE_KIND,
            completeness="partial",
            unit="mil",
            opaque_records=tuple(opaque_records),
            warnings=tuple(warnings),
            captured_at=None,
        )
