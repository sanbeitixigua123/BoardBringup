"""Deterministic normalization, provenance and content fingerprints."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, TypeAlias, TypeVar

from .models import (
    CircuitIR, FrozenModel, IrComponent, IrFill, IrNet, IrPad, IrPour,
    IrPouredRegion, IrRatline, IrRegion, IrTestPoint, IrTrack, IrVia, RawBoard,
)

JsonValue: TypeAlias = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
_TRANSIENT_FIELDS = frozenset({
    "captured_at", "session_id", "timestamp", "temp_path", "temporary_path",
    "source_path", "project_path", "snapshot_id", "evidence_ids",
})
_LENGTH_FIELDS = frozenset({
    "x", "y", "width", "height", "diameter", "hole_diameter", "clearance",
    "start", "end", "points", "holes", "bounding_box",
})
_SET_FIELDS = frozenset({"pad_ids", "object_ids", "layers"})
_Record = TypeVar("_Record", bound=FrozenModel)


def _json_value(value: object) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Snapshot JSON must contain finite numbers")
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Snapshot JSON object keys must be strings")
            result[key] = _json_value(item)
        return result
    raise ValueError(f"Unsupported snapshot JSON type: {type(value).__name__}")


def _json_object(value: object) -> dict[str, JsonValue]:
    converted = _json_value(value)
    if not isinstance(converted, dict):
        raise ValueError("Snapshot JSON must be an object")
    return converted


def _strip_transients(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {
            key: _strip_transients(item)
            for key, item in value.items() if key not in _TRANSIENT_FIELDS
        }
    if isinstance(value, list):
        return [_strip_transients(item) for item in value]
    return value


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def compute_snapshot_id(payload: dict[str, Any]) -> str:
    """Hash JSON content while excluding adapter/session provenance fields."""

    validated = _json_object(payload)
    return hashlib.sha256(_json(_strip_transients(validated)).encode("utf-8")).hexdigest()


def _round_geometry(value: JsonValue, scale: float) -> JsonValue:
    if value is None:
        return None
    if isinstance(value, list):
        return [_round_geometry(item, scale) for item in value]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Geometry must contain finite numbers")
    converted = value * scale
    if not math.isfinite(converted):
        raise ValueError("Geometry must contain finite numbers")
    rounded = round(converted, 4)
    return 0.0 if rounded == 0 else rounded


def _normalize_records(
    records: tuple[FrozenModel, ...], canonical_type: type[_Record], scale: float,
) -> tuple[_Record, ...]:
    normalized: list[_Record] = []
    seen: set[str] = set()
    for record in records:
        payload = _json_object(record.model_dump(mode="json"))
        for key, value in payload.items():
            if key in _LENGTH_FIELDS or key == "rotation":
                payload[key] = _round_geometry(value, scale if key != "rotation" else 1.0)
            elif key in _SET_FIELDS and isinstance(value, list):
                payload[key] = sorted(value, key=_json)
        identity, _ = _record_key(record)
        if identity in seen:
            raise ValueError(f"Duplicate {canonical_type.__name__} identity: {identity}")
        seen.add(identity)
        normalized.append(canonical_type.model_validate(payload))
    return tuple(sorted(normalized, key=_record_key))


def _record_key(record: FrozenModel) -> tuple[str, str]:
    payload = _json_object(record.model_dump(mode="json"))
    identity = payload.get("name") if "name" in payload else payload.get("id")
    if not isinstance(identity, str):
        raise ValueError("Record identity must be a string")
    return identity, _json(payload)


def normalize_raw_board(raw: RawBoard) -> CircuitIR:
    """Convert to mil, sort records, and bind evidence to the resulting snapshot."""

    scale = {"mil": 1.0, "mm": 1000.0 / 25.4, "inch": 1000.0}[raw.unit]
    collections = {
        "components": _normalize_records(raw.components, IrComponent, scale),
        "nets": _normalize_records(raw.nets, IrNet, scale),
        "pads": _normalize_records(raw.pads, IrPad, scale),
        "tracks": _normalize_records(raw.tracks, IrTrack, scale),
        "vias": _normalize_records(raw.vias, IrVia, scale),
        "pours": _normalize_records(raw.pours, IrPour, scale),
        "poured_regions": _normalize_records(raw.poured_regions, IrPouredRegion, scale),
        "fills": _normalize_records(raw.fills, IrFill, scale),
        "regions": _normalize_records(raw.regions, IrRegion, scale),
        "ratlines": _normalize_records(raw.ratlines, IrRatline, scale),
        "testpoints": _normalize_records(raw.testpoints, IrTestPoint, scale),
    }
    opaque = tuple(sorted((
        _json_object(_strip_transients(_json_object(record)))
        for record in raw.opaque_records
    ), key=_json))
    count_names = {
        "components": "component_count", "nets": "net_count", "pads": "pad_count",
        "tracks": "track_count", "vias": "via_count", "pours": "pour_count",
        "poured_regions": "poured_region_count", "fills": "fill_count",
        "regions": "region_count", "ratlines": "ratline_count",
        "testpoints": "testpoint_count",
    }
    summary = {count_names[name]: len(records) for name, records in collections.items()}
    summary["opaque_record_count"] = len(opaque)
    payload: dict[str, object] = {
        "schema_version": "1.0", "completeness": raw.completeness,
        "source_kind": raw.source_kind, "board_name": raw.board_name,
        "pcb_uuid": raw.pcb_uuid, "unit": "mil", "opaque_records": opaque,
        "warnings": tuple(sorted(set(raw.warnings))),
        "summary": summary,
        **collections,
    }
    # Validate and serialize before hashing; no raw adapter objects enter the hash.
    provisional = CircuitIR.model_validate({**payload, "snapshot_id": "pending"})
    snapshot_id = compute_snapshot_id(provisional.model_dump(mode="json"))
    evidence = [f"{snapshot_id}:board"]
    for name, records in collections.items():
        for record in records:
            identity, _ = _record_key(record)
            evidence.append(f"{snapshot_id}:{name}:{identity}")
    for record in opaque:
        evidence.append(f"{snapshot_id}:opaque:{compute_snapshot_id(record)}")
    return CircuitIR.model_validate({
        **payload, "snapshot_id": snapshot_id, "evidence_ids": tuple(sorted(set(evidence))),
    })
