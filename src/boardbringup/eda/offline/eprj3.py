"""Deterministic offline reader for JLCEDA Pro ``.eprj3`` project directories.

Only unambiguously recognized primitive records are mapped.  Every other or
partially parsed record is preserved verbatim (canonical JSON for documents) in
``opaque_records`` and the resulting snapshot is always marked ``partial``.
"""

from __future__ import annotations

import json
import math
import os
import stat
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TypeAlias

from boardbringup.ir.models import (
    BoardSelector, RawBoard, RawComponent, RawNet, RawPad, RawTrack, RawVia,
)

JsonValue: TypeAlias = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]

SOURCE_KIND = "offline_eprj3"
_BASE_WARNING = (
    ".eprj3 offline reading only maps unambiguously recognized NET/PAD/TRACK/VIA/COMPONENT "
    "records; every other, partially parsed or auxiliary record is preserved as an opaque "
    "record (completeness=partial)"
)
_UNIT_WARNING = (
    "The PCB records do not declare a coordinate unit; unitless geometry was interpreted "
    "in mil"
)
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_PCB_SUFFIXES = frozenset({".epcb", ".epcb2"})
_SCHEMATIC_SUFFIXES = frozenset({".esch", ".esch2"})
_CONTAINER_KEYS = ("records", "elements", "objects", "items", "primitives", "data")
_RECORD_TYPE_KEYS = ("type", "kind", "primitive", "recordType", "record_type", "typeName", "type_name")
_INNER_COPPER_LAYERS = {layer_id: f"Layer_{layer_id}" for layer_id in range(15, 45)}
_NATIVE_LAYER_NAMES = {
    1: "TopLayer", 2: "BottomLayer", 3: "TopSilkscreen", 4: "BottomSilkscreen",
    11: "BoardOutline", 12: "MultiLayer", 14: "Mechanical14", **_INNER_COPPER_LAYERS,
}
_COPPER_LAYER_NAMES = {"TopLayer", "BottomLayer", *_INNER_COPPER_LAYERS.values()}


def _is_link_or_reparse(path: Path) -> bool:
    """Detect symlinks and Windows reparse points without following the target."""

    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return isinstance(attributes, int) and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _validate_project_directory(project: Path) -> Path:
    try:
        linked = _is_link_or_reparse(project)
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Project path does not exist: {project}") from error
    if linked:
        raise ValueError("Refusing to follow a symlink or reparse point for an offline project")
    if not project.is_dir():
        raise ValueError(".eprj3 reader requires a project directory")
    return project.resolve(strict=True)


def _json_safe(value: object) -> JsonValue:
    """Convert parsed JSON into deterministic, finite JSON values."""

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


def _canonical_json(value: object) -> str:
    return json.dumps(_json_safe(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _mapping(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    converted: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            return None
        converted[key] = item
    return converted


def _first(record: dict[str, object], *keys: str) -> object | None:
    for key in keys:
        if key in record:
            return record[key]
    return None


def _as_text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _as_label(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return _as_text(value)


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _as_nonnegative(value: object) -> float | None:
    number = _as_float(value)
    if number is None or number < 0:
        return None
    return number


def _as_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _point(value: object) -> tuple[float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        x = _as_float(value[0])
        y = _as_float(value[1])
    elif isinstance(value, dict):
        point = _mapping(value)
        if point is None:
            return None
        x = _as_float(_first(point, "x", "X"))
        y = _as_float(_first(point, "y", "Y"))
    else:
        return None
    if x is None or y is None:
        return None
    return (x, y)


def _point_from_fields(
    record: dict[str, object], x_keys: tuple[str, ...], y_keys: tuple[str, ...],
) -> tuple[float, float] | None:
    raw_x = _first(record, *x_keys)
    raw_y = _first(record, *y_keys)
    x = _as_float(raw_x)
    y = _as_float(raw_y)
    if x is None or y is None:
        return None
    return (x, y)


def _string_tuple(value: object) -> tuple[str, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        return None
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return None
        items.append(item)
    return tuple(items)


def _layers(value: object) -> tuple[str, ...] | None:
    if value is None:
        return ()
    if isinstance(value, str):
        text = value.strip()
        return (text,) if text else None
    return _string_tuple(value)


def _record_kind(record: dict[str, object]) -> str | None:
    raw = _first(record, *_RECORD_TYPE_KEYS)
    if not isinstance(raw, str):
        return None
    token = raw.strip().upper().replace("-", "_").replace(" ", "_")
    aliases = {
        "NET": "NET", "NETS": "NET", "NETWORK": "NET",
        "PAD": "PAD", "PADS": "PAD",
        "TRACK": "TRACK", "TRACKS": "TRACK", "LINE": "TRACK",
        "VIA": "VIA", "VIAS": "VIA",
        "COMPONENT": "COMPONENT", "COMPONENTS": "COMPONENT",
    }
    return aliases.get(token)


def _record_unit(record: dict[str, object]) -> str | None:
    raw = _first(record, "unit", "units")
    if isinstance(raw, str):
        unit = raw.strip().lower()
        if unit in ("mil", "mm", "inch"):
            return unit
    return None


def _remember(seen: dict[str, set[str]], group: str, identity: str) -> bool:
    bucket = seen[group]
    if identity in bucket:
        return False
    bucket.add(identity)
    return True


def _native_net_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        identifier: object = json.loads(value)
    except json.JSONDecodeError:
        return None
    if isinstance(identifier, list) and len(identifier) == 2 and identifier[0] == "NET":
        return _as_text(identifier[1])
    return None


def _parse_net(
    record: dict[str, object], seen: dict[str, set[str]], *, native: bool,
) -> tuple[object | None, str | None]:
    name = _as_text(_first(record, "name", "net", "netName", "net_name"))
    if name is None and native and "name" not in record:
        name = _native_net_name(record.get("id"))
    if name is None:
        return None, "missing_net_name"
    pad_ids = _string_tuple(_first(record, "pad_ids", "padIds", "pads"))
    if pad_ids is None:
        return None, "invalid_net_pad_ids"
    if not _remember(seen, "nets", name):
        return None, "duplicate_identity"
    return RawNet(
        name=name,
        id=_as_text(_first(record, "id", "uuid")),
        role=_as_text(_first(record, "role")),
        pad_ids=pad_ids,
    ), None


def _parse_pad(record_id: str, record: dict[str, object], seen: dict[str, set[str]]) -> tuple[object | None, str | None]:
    layer = _as_text(_first(record, "layer", "layerName", "layer_name"))
    x = _as_float(_first(record, "x", "X", "centerX"))
    y = _as_float(_first(record, "y", "Y", "centerY"))
    if layer is None or x is None or y is None:
        return None, "invalid_pad_geometry"

    raw_width = _first(record, "width", "w")
    width = 0.0 if raw_width is None else _as_nonnegative(raw_width)
    raw_height = _first(record, "height", "h")
    height = 0.0 if raw_height is None else _as_nonnegative(raw_height)
    raw_hole = _first(record, "hole_diameter", "holeDiameter", "hole")
    hole = 0.0 if raw_hole is None else _as_nonnegative(raw_hole)
    raw_rotation = _first(record, "rotation", "angle", "padAngle")
    rotation = 0.0 if raw_rotation is None else _as_float(raw_rotation)
    if width is None or height is None or hole is None or rotation is None:
        return None, "invalid_pad_geometry"

    pad_id = _as_text(_first(record, "id", "uuid")) or record_id
    if not _remember(seen, "pads", pad_id):
        return None, "duplicate_identity"
    number = _as_label(_first(record, "number", "num", "padNumber", "pad_number"))
    return RawPad(
        id=pad_id,
        component_id=_as_text(_first(record, "component_id", "componentId", "component", "parent")),
        number=number,
        net=_as_text(_first(record, "net", "netName", "net_name")),
        layer=layer,
        x=x,
        y=y,
        width=width,
        height=height,
        hole_diameter=hole,
        rotation=rotation,
        shape=_as_text(_first(record, "shape", "padShape", "pad_shape")) or "unknown",
        pad_type=_as_text(_first(record, "pad_type", "padType")) or "unknown",
        exposed=_as_bool(_first(record, "exposed")),
    ), None


def _parse_track(record_id: str, record: dict[str, object], seen: dict[str, set[str]]) -> tuple[object | None, str | None]:
    layer = _as_text(_first(record, "layer", "layerName", "layer_name"))
    start = _point(_first(record, "start", "from", "p1", "startPoint", "start_point"))
    if start is None:
        start = _point_from_fields(
            record, ("x1", "startX", "start_x"), ("y1", "startY", "start_y"),
        )
    end = _point(_first(record, "end", "to", "p2", "endPoint", "end_point"))
    if end is None:
        end = _point_from_fields(
            record, ("x2", "endX", "end_x"), ("y2", "endY", "end_y"),
        )
    raw_width = _first(record, "width", "w")
    if raw_width is None:
        return None, "missing_track_width"
    width = _as_nonnegative(raw_width)
    if layer is None or start is None or end is None or width is None:
        return None, "invalid_track_geometry"

    track_id = _as_text(_first(record, "id", "uuid")) or record_id
    if not _remember(seen, "tracks", track_id):
        return None, "duplicate_identity"
    return RawTrack(
        id=track_id,
        net=_as_text(_first(record, "net", "netName", "net_name")),
        layer=layer,
        start=start,
        end=end,
        width=width,
    ), None


def _parse_via(record_id: str, record: dict[str, object], seen: dict[str, set[str]]) -> tuple[object | None, str | None]:
    x = _as_float(_first(record, "x", "X"))
    y = _as_float(_first(record, "y", "Y"))
    raw_diameter = _first(record, "diameter", "size")
    raw_hole = _first(record, "hole_diameter", "holeDiameter", "hole")
    diameter = _as_nonnegative(raw_diameter) if raw_diameter is not None else None
    hole = _as_nonnegative(raw_hole) if raw_hole is not None else None
    layers = _layers(_first(record, "layers", "layer"))
    if x is None or y is None or diameter is None or hole is None or layers is None:
        return None, "invalid_via_geometry"

    via_id = _as_text(_first(record, "id", "uuid")) or record_id
    if not _remember(seen, "vias", via_id):
        return None, "duplicate_identity"
    return RawVia(
        id=via_id,
        net=_as_text(_first(record, "net", "netName", "net_name")),
        x=x,
        y=y,
        diameter=diameter,
        hole_diameter=hole,
        layers=layers,
        exposed=_as_bool(_first(record, "exposed")),
    ), None


def _parse_component(record_id: str, record: dict[str, object], seen: dict[str, set[str]]) -> tuple[object | None, str | None]:
    reference = _as_text(_first(record, "reference", "ref", "designator", "referenceDesignator"))
    if reference is None:
        return None, "missing_component_reference"
    pad_ids = _string_tuple(_first(record, "pad_ids", "padIds", "pads"))
    if pad_ids is None:
        return None, "invalid_component_pad_ids"

    raw_x = _first(record, "x", "X")
    raw_y = _first(record, "y", "Y")
    x = _as_float(raw_x) if raw_x is not None else None
    y = _as_float(raw_y) if raw_y is not None else None
    raw_rotation = _first(record, "rotation", "angle")
    rotation = _as_float(raw_rotation) if raw_rotation is not None else 0.0
    if (raw_x is not None and x is None) or (raw_y is not None and y is None) or rotation is None:
        return None, "invalid_component_geometry"

    component_id = _as_text(_first(record, "id", "uuid")) or record_id
    if not _remember(seen, "components", component_id):
        return None, "duplicate_identity"
    return RawComponent(
        id=component_id,
        reference=reference,
        value=_as_label(_first(record, "value", "comment", "val")) or "",
        footprint=_as_text(_first(record, "footprint", "footprintName", "package")),
        x=x,
        y=y,
        rotation=rotation,
        layer=_as_text(_first(record, "layer", "layerName", "layer_name")),
        role=_as_text(_first(record, "role")),
        pad_ids=pad_ids,
    ), None


def _native_layer_name(value: object, *, allow_multilayer: bool = False) -> str | None:
    """Recognize only layers whose copper interpretation is established."""

    name = _NATIVE_LAYER_NAMES.get(value) if type(value) is int else _as_text(value)
    if name is not None and (name in _COPPER_LAYER_NAMES or (allow_multilayer and name == "MultiLayer")):
        return name
    return None


def _native_geometry(record: dict[str, object], kind: str) -> dict[str, object] | None:
    """Accept native geometry only when it fits the existing raw model explicitly."""

    if kind == "VIA":
        raw_layers = _first(record, "layers", "layer")
        values = raw_layers if isinstance(raw_layers, list) else [raw_layers]
        layers: list[str] = []
        for value in values:
            layer = _native_layer_name(value, allow_multilayer=True)
            if layer is None:
                return None
            layers.append(layer)
        if not layers:
            return None
        return {**record, "layers": layers}

    layer = _native_layer_name(
        _first(record, "layer", "layerName", "layer_name", "layerId"), allow_multilayer=kind == "PAD",
    )
    if layer is None:
        return None
    if kind == "PAD":
        # Both the native nested pad and older flat records require positive dimensions.
        default_pad = _mapping(record.get("defaultPad"))
        if "defaultPad" in record and default_pad is None:
            return None
        if default_pad is None:
            width = _as_float(_first(record, "width", "w"))
            height = _as_float(_first(record, "height", "h"))
        else:
            width = _as_float(default_pad.get("width"))
            height = _as_float(default_pad.get("height"))
        if width is None or width <= 0 or height is None or height <= 0:
            return None

        raw_hole = _first(record, "hole_diameter", "holeDiameter", "hole")
        hole_geometry = _mapping(raw_hole)
        if hole_geometry is not None:
            hole = _as_nonnegative(hole_geometry.get("width"))
        else:
            hole = 0.0 if raw_hole is None else _as_nonnegative(raw_hole)
        if hole is None or (layer == "MultiLayer" and hole <= 0):
            return None

        record = {**record, "width": width, "height": height, "hole_diameter": hole}
        if default_pad is not None:
            # The shape in defaultPad is distinct from the outer NORMAL/TEST role.
            record["shape"] = _first(record, "shape", "padShape", "pad_shape") or default_pad.get("padType")
    elif kind == "TRACK":
        width = _as_float(_first(record, "width", "w"))
        if width is None or width <= 0:
            return None
    elif kind == "COMPONENT":
        if _as_float(_first(record, "x", "X")) is None or _as_float(_first(record, "y", "Y")) is None:
            return None
    return {**record, "layer": layer}


def _parse_primitive(
    record_id: str, value: object, unit: str, seen: dict[str, set[str]], *, native: bool = False,
) -> tuple[object | None, str | None]:
    record = _mapping(value)
    if record is None:
        return None, "not_a_record_object"
    declared_unit = _record_unit(record)
    if declared_unit is not None and declared_unit != unit:
        return None, "unit_mismatch"
    kind = _record_kind(record)
    if native and kind is not None and kind in ("PAD", "TRACK", "VIA", "COMPONENT"):
        geometry = _native_geometry(record, kind)
        if geometry is None:
            return None, "unsupported_native_geometry"
        record = geometry
    if kind == "NET":
        return _parse_net(record, seen, native=native)
    if kind == "PAD":
        return _parse_pad(record_id, record, seen)
    if kind == "TRACK":
        return _parse_track(record_id, record, seen)
    if kind == "VIA":
        return _parse_via(record_id, record, seen)
    if kind == "COMPONENT":
        return _parse_component(record_id, record, seen)
    return None, "unrecognized_record_type"


@dataclass(frozen=True)
class _SourceRecord:
    line: int
    raw: str
    value: object
    native: bool = False


@dataclass(frozen=True)
class _PcbCandidate:
    name: str
    uuid: str | None
    rel_path: str | None
    source: str


def _relative_posix(value: str) -> str | None:
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return None
    parts = PurePosixPath(text).parts
    if not parts or any(part == ".." for part in parts):
        return None
    return text


def _manifest_path(item: dict[str, object]) -> str | None:
    raw = _first(
        item, "path", "file", "filePath", "file_path", "relativePath", "relative_path",
        "filename", "fileName",
    )
    if not isinstance(raw, str):
        return None
    return _relative_posix(raw)


def _candidate_name(item: dict[str, object], key: str | None, rel_path: str | None) -> str:
    for name_key in ("title", "name", "boardName", "board_name", "displayName"):
        name = _as_text(item.get(name_key))
        if name is not None:
            return name
    if rel_path is not None:
        return PurePosixPath(rel_path).stem
    if key:
        return key
    return "unnamed"


def _candidate_from_manifest(key: str | None, value: object) -> _PcbCandidate | None:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        lowered = text.lower()
        if lowered.endswith((".epcb", ".epcb2")):
            rel_path = _relative_posix(text)
            if rel_path is None:
                return None
            return _PcbCandidate(
                name=PurePosixPath(rel_path).stem,
                uuid=key,
                rel_path=rel_path,
                source="project.json",
            )
        if lowered.endswith((".esch", ".esch2")):
            return None
        return _PcbCandidate(name=text, uuid=key, rel_path=None, source="project.json")
    item = _mapping(value)
    if item is None:
        return None
    rel_path = _manifest_path(item)
    uuid = _as_text(_first(item, "uuid", "id")) or key
    return _PcbCandidate(
        name=_candidate_name(item, key, rel_path),
        uuid=uuid,
        rel_path=rel_path,
        source="project.json",
    )


def _build_candidates(
    manifest: dict[str, object] | None, pcb_paths: list[str],
) -> list[_PcbCandidate]:
    candidates: list[_PcbCandidate] = []
    used_paths: set[str] = set()
    if manifest is not None:
        collections = [manifest.get("pcbs"), manifest.get("boards")]
        profile = _mapping(manifest.get("profile"))
        if profile is not None:
            collections.append(profile.get("pcbs"))
        for collection in collections:
            entries: list[tuple[str | None, object]] = []
            if isinstance(collection, dict):
                for key, value in collection.items():
                    entries.append((str(key), value))
            elif isinstance(collection, list):
                for value in collection:
                    entries.append((None, value))
            for key, value in entries:
                candidate = _candidate_from_manifest(key, value)
                if candidate is None:
                    continue
                if candidate.rel_path is None:
                    # Native manifests identify PCB documents by title and UUID,
                    # while the file tree supplies the actual relative path.
                    expected = {
                        f"pcb/{candidate.name}{suffix}".casefold() for suffix in _PCB_SUFFIXES
                    }
                    matches = [path for path in pcb_paths if path.casefold() in expected]
                    if len(matches) == 1:
                        candidate = replace(candidate, rel_path=matches[0])
                if candidate.rel_path is not None:
                    used_paths.add(candidate.rel_path.casefold())
                candidates.append(candidate)

    for rel_path in pcb_paths:
        if rel_path.casefold() in used_paths:
            continue
        candidates.append(_PcbCandidate(
            name=PurePosixPath(rel_path).stem,
            uuid=None,
            rel_path=rel_path,
            source="file",
        ))

    unique: dict[tuple[str, str, str, str], _PcbCandidate] = {}
    for candidate in candidates:
        key = (
            candidate.name,
            candidate.uuid or "",
            candidate.rel_path or "",
            candidate.source,
        )
        if key not in unique:
            unique[key] = candidate
    return sorted(
        unique.values(),
        key=lambda item: (item.name, item.uuid or "", item.rel_path or "", item.source),
    )


def _select_candidate(
    candidates: list[_PcbCandidate], selector: BoardSelector,
) -> _PcbCandidate | None:
    uuid_filter = selector.pcb_uuid
    name_filter = selector.board_name
    if uuid_filter is None and name_filter is None:
        # Prefer PCBs described by the selected manifest over other files in the tree.
        return next((item for item in candidates if item.source == "project.json"),
                    candidates[0] if candidates else None)
    for candidate in candidates:
        if uuid_filter is not None and candidate.uuid != uuid_filter:
            continue
        if name_filter is not None and candidate.name != name_filter:
            continue
        return candidate
    raise ValueError(
        "The requested PCB selector does not match any PCB in the .eprj3 project "
        f"(uuid={uuid_filter!r}, board_name={name_filter!r})"
    )


def _manifest_unit(manifest: dict[str, object] | None) -> str | None:
    if manifest is None:
        return None
    raw = _first(manifest, "unit", "units")
    if isinstance(raw, str):
        unit = raw.strip().lower()
        if unit in ("mil", "mm", "inch"):
            return unit
    return None


def _read_manifest(root: Path, path: Path | None = None) -> dict[str, object] | None:
    if path is None:
        path = root / "project.json"
        try:
            path.lstat()
        except FileNotFoundError:
            manifests = [
                entry for entry in root.iterdir()
                if entry.suffix.lower() == ".eprj3"
                and (_is_link_or_reparse(entry) or entry.is_file())
            ]
            preferred = root / f"{root.name}.eprj3"
            if preferred in manifests:
                path = preferred
            elif len(manifests) == 1:
                path = manifests[0]
            else:
                return None
    if _is_link_or_reparse(path):
        raise ValueError(f"Refusing to follow a symlinked {path.name}")
    if not path.is_file():
        raise ValueError(f".eprj3 {path.name} is not a regular file")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{path.name} is not valid UTF-8") from error
    try:
        parsed: object = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Malformed {path.name}: {error.msg} (line {error.lineno}, column {error.colno})"
        ) from error
    document = _mapping(parsed)
    if document is None:
        raise ValueError(f"{path.name} must contain a JSON object")
    return document


def _discover_files(root: Path) -> tuple[list[str], list[str]]:
    pcb_paths: list[str] = []
    schematic_paths: list[str] = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        safe_dirs: list[str] = []
        for name in sorted(dirnames):
            if not _is_link_or_reparse(current_path / name):
                safe_dirs.append(name)
        dirnames[:] = safe_dirs
        for name in sorted(filenames):
            candidate = current_path / name
            if _is_link_or_reparse(candidate):
                continue
            suffix = candidate.suffix.lower()
            if suffix not in _PCB_SUFFIXES and suffix not in _SCHEMATIC_SUFFIXES:
                continue
            relative = candidate.relative_to(root).as_posix()
            if suffix in _PCB_SUFFIXES:
                pcb_paths.append(relative)
            else:
                schematic_paths.append(relative)
    pcb_paths.sort()
    schematic_paths.sort()
    return pcb_paths, schematic_paths


def _safe_member(root: Path, rel_path: str) -> Path | None:
    """Resolve a project-relative path without crossing symlinks or reparse points."""

    relative = _relative_posix(rel_path)
    if relative is None:
        return None
    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        try:
            if _is_link_or_reparse(current):
                return None
        except FileNotFoundError:
            return None
    if not current.is_file():
        return None
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root):
        return None
    return current


def _parse_native_record(line: str) -> dict[str, object] | None:
    """Decode two JSON objects separated by ``||``, with an optional final pipe."""

    text = line.strip().removesuffix("|")
    try:
        # Decode the complete header first so a pipe inside a quoted JSON
        # string cannot be mistaken for the record separator.
        header_value: object
        header_value, end = json.JSONDecoder().raw_decode(text)
        remainder = text[end:].lstrip()
        if not remainder.startswith("||"):
            return None
        payload_value: object = json.loads(remainder[2:])
    except json.JSONDecodeError:
        return None
    header = _mapping(header_value)
    payload = _mapping(payload_value)
    if header is None or payload is None:
        return None
    return {**header, **payload}


def _load_records(text: str) -> tuple[list[_SourceRecord], bool]:
    try:
        document: object = json.loads(text)
    except json.JSONDecodeError:
        records: list[_SourceRecord] = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                parsed: object = json.loads(line)
            except json.JSONDecodeError:
                native = _parse_native_record(line)
                records.append(_SourceRecord(
                    line=line_number, raw=line, value=native, native=native is not None,
                ))
            else:
                records.append(_SourceRecord(line=line_number, raw=line, value=parsed))
        return records, False

    if isinstance(document, dict):
        mapping = _mapping(document)
        if mapping is None:
            return [_SourceRecord(line=1, raw=_canonical_json(document), value=document)], True
        container_key: str | None = None
        container: list[object] | None = None
        for key in _CONTAINER_KEYS:
            candidate = mapping.get(key)
            if isinstance(candidate, list):
                container_key = key
                container = candidate
                break
        if container is None:
            return [_SourceRecord(line=1, raw=_canonical_json(mapping), value=mapping)], True
        records = []
        auxiliary = {key: value for key, value in mapping.items() if key != container_key}
        if auxiliary:
            records.append(_SourceRecord(line=0, raw=_canonical_json(auxiliary), value=auxiliary))
        for ordinal, item in enumerate(container, start=1):
            records.append(_SourceRecord(line=ordinal, raw=_canonical_json(item), value=item))
        return records, True

    if isinstance(document, list):
        records = []
        for ordinal, item in enumerate(document, start=1):
            records.append(_SourceRecord(line=ordinal, raw=_canonical_json(item), value=item))
        return records, True

    return [_SourceRecord(line=1, raw=_canonical_json(document), value=document)], True


def _opaque_record(rel_path: str, record: _SourceRecord, reason: str) -> dict[str, JsonValue]:
    if record.line == 0:
        kind_reason = "auxiliary_document"
    elif record.value is None:
        kind_reason = "non_json_line"
    else:
        kind_reason = reason
    return {
        "id": f"{rel_path}:{record.line}",
        "kind": "unparsed_record",
        "file": rel_path,
        "line": record.line,
        "raw": record.raw,
        "reason": kind_reason,
    }


class Eprj3Reader:
    """Offline reader for ``.eprj3`` project directories and manifest files."""

    def read(self, project: Path, selector: BoardSelector) -> RawBoard:
        path = Path(project)
        manifest_path: Path | None = None
        if path.suffix.lower() == ".eprj3" and path.is_file():
            root = _validate_project_directory(path.parent)
            if not ((root / "pcb").is_dir() or (root / "sch").is_dir()):
                raise ValueError("A .eprj3 manifest requires a project directory with pcb or sch files")
            manifest_path = root / path.name
        else:
            root = _validate_project_directory(path)
        manifest = _read_manifest(root, manifest_path)
        pcb_paths, schematic_paths = _discover_files(root)
        candidates = _build_candidates(manifest, pcb_paths)
        selected = _select_candidate(candidates, selector)

        warnings = [_BASE_WARNING]
        if manifest is None:
            warnings.append("No unique project manifest was found; PCB files were discovered from the file tree")
        if not pcb_paths:
            warnings.append("No .epcb or .epcb2 PCB files were discovered in the .eprj3 project")

        opaque_records: list[dict[str, JsonValue]] = [
            {
                "id": "files",
                "kind": "files",
                "pcbs": list(pcb_paths),
                "schematics": list(schematic_paths),
            },
        ]
        if manifest is not None:
            opaque_records.append({
                "id": "project_json",
                "kind": "project_json",
                "document": _json_safe(manifest),
            })
        if selected is not None:
            opaque_records.append({
                "id": "selected_pcb",
                "kind": "selection",
                "name": selected.name,
                "uuid": selected.uuid,
                "file": selected.rel_path,
            })

        if selected is None:
            if selector.pcb_uuid is not None or selector.board_name is not None:
                raise ValueError(
                    "The requested PCB selector does not match any PCB in the .eprj3 project"
                )
            return RawBoard(
                board_name=root.name or "unnamed",
                pcb_uuid=None,
                source_kind=SOURCE_KIND,
                completeness="partial",
                unit="mil",
                opaque_records=tuple(opaque_records),
                warnings=tuple(warnings + [_UNIT_WARNING]),
                captured_at=None,
            )

        board_name = selected.name or root.name or "unnamed"
        records: list[_SourceRecord] = []
        document_mode = False
        selected_path: Path | None = None
        if selected.rel_path is not None and selected.rel_path.lower().endswith((".epcb", ".epcb2")):
            selected_path = _safe_member(root, selected.rel_path)
        if selected_path is None:
            warnings.append(
                "The selected PCB entry has no readable PCB file; primitive geometry is unavailable"
            )
        else:
            try:
                text = selected_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as error:
                raise ValueError(f"The selected PCB file {selected.rel_path} is not valid UTF-8") from error
            records, document_mode = _load_records(text)
            if not text.strip():
                warnings.append(
                    "The selected PCB file is empty; primitive geometry is unavailable"
                )
            if document_mode:
                warnings.append(
                    "The selected PCB file was read as a JSON document; preserved records use "
                    "canonical JSON text and 1-based record ordinals instead of source line numbers"
                )

        declared_units: set[str] = set()
        for record in records:
            mapping = _mapping(record.value)
            if mapping is None:
                continue
            declared = _record_unit(mapping)
            if declared is not None:
                declared_units.add(declared)
        manifest_unit = _manifest_unit(manifest)
        if manifest_unit is not None:
            unit = manifest_unit
        elif len(declared_units) == 1:
            unit = next(iter(declared_units))
        else:
            unit = "mil"
        if {declared for declared in declared_units if declared != unit} or len(declared_units) > 1:
            warnings.append(
                "Records declare conflicting coordinate units; only records in the selected "
                f"project unit ({unit}) were mapped"
            )
        if not declared_units and manifest_unit is None:
            warnings.append(_UNIT_WARNING)

        components: list[RawComponent] = []
        nets: list[RawNet] = []
        pads: list[RawPad] = []
        tracks: list[RawTrack] = []
        vias: list[RawVia] = []
        seen: dict[str, set[str]] = {
            "components": set(),
            "nets": set(),
            "pads": set(),
            "tracks": set(),
            "vias": set(),
        }
        preserved = 0
        record_file = selected.rel_path if selected.rel_path is not None else selected.name
        for record in records:
            mapped, reason = _parse_primitive(
                f"{record_file}:{record.line}", record.value, unit, seen, native=record.native,
            )
            if mapped is None:
                opaque_records.append(_opaque_record(
                    record_file, record, reason or "unrecognized_record",
                ))
                preserved += 1
            elif isinstance(mapped, RawComponent):
                components.append(mapped)
            elif isinstance(mapped, RawNet):
                nets.append(mapped)
            elif isinstance(mapped, RawPad):
                pads.append(mapped)
            elif isinstance(mapped, RawTrack):
                tracks.append(mapped)
            elif isinstance(mapped, RawVia):
                vias.append(mapped)

        if preserved:
            warnings.append(
                f"Preserved {preserved} unrecognized or partially parsed records verbatim "
                "in opaque_records"
            )

        return RawBoard(
            board_name=board_name,
            pcb_uuid=selected.uuid,
            source_kind=SOURCE_KIND,
            completeness="partial",
            unit=unit,
            components=tuple(components),
            nets=tuple(nets),
            pads=tuple(pads),
            tracks=tuple(tracks),
            vias=tuple(vias),
            opaque_records=tuple(opaque_records),
            warnings=tuple(warnings),
            captured_at=None,
        )
