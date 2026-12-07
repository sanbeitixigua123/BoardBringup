"""Serialize snapshot-bound bring-up records for the offline HTML workbench.

The payload is a deliberate projection: only JSON-native primitives are emitted so
``json.dumps`` cannot fail on tuples, ``Path`` objects or non-finite floats, and the
browser receives one self-describing snapshot document.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import TypeAlias

from pydantic import BaseModel

from boardbringup.diagnosis.engine import BringupState
from boardbringup.diagnosis.ports import ConstraintRule, MeasurementOption
from boardbringup.dft.geometry import extract_board_outline
from boardbringup.dft.planner import DftPlanReport
from boardbringup.ir.models import CircuitIR

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]

_HTML_ESCAPES: tuple[tuple[str, str], ...] = (
    ("<", "\\u003c"),
    (">", "\\u003e"),
    ("&", "\\u0026"),
    ("\u2028", "\\u2028"),
    ("\u2029", "\\u2029"),
)

_COMPONENT_KEYS = ("id", "reference", "value", "x", "y", "layer")
_NET_KEYS = ("name", "role")
_PAD_KEYS = ("id", "number", "net", "layer", "x", "y", "width", "height", "pad_type")
_TRACK_KEYS = ("id", "net", "layer", "start", "end", "width")
_VIA_KEYS = ("id", "net", "x", "y", "diameter", "hole_diameter")
_POUR_KEYS = ("id", "net", "layer", "bounding_box")
_REGION_KEYS = ("id", "kind", "layer", "points", "bounding_box")
_TESTPOINT_KEYS = ("id", "pad_id", "net", "layer", "x", "y")
_RULE_KEYS = (
    "rule_id", "template_id", "kind", "component_ids", "net_names",
    "fault_domain_ids", "minimum", "maximum", "expected", "unit",
)
_OBSERVATION_KEYS = (
    "observation_id", "snapshot_id", "option_id", "kind", "value", "unit",
    "component_ids", "net_names", "evidence_ids",
)
_OPTION_KEYS = (
    "option_id", "label", "kind", "testpoint_ids", "component_ids", "net_names",
    "unit", "requires_power", "evidence_ids",
)
_RECOMMENDATION_KEYS = (
    "option_id", "label", "kind", "requires_power", "net_names", "testpoint_ids",
    "unit", "information_gain", "reason", "source",
)
_STEP_KEYS = (
    "step_id", "stage_id", "order", "title", "component_refs", "net_names",
    "testpoint_ids", "verify_before_next", "safety_note", "completed",
)
_WRITE_TRACK_KEYS = _TRACK_KEYS


def _as_json(value: object) -> JsonValue:
    """Convert a pydantic JSON dump into strictly JSON-native values."""

    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Workbench payload cannot encode a non-finite number")
        return value
    if isinstance(value, Mapping):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("Workbench payload object keys must be strings")
            result[key] = _as_json(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_as_json(item) for item in value]
    raise TypeError(f"Workbench payload cannot encode {type(value).__name__}")


def _dump(model: BaseModel) -> dict[str, JsonValue]:
    value = _as_json(model.model_dump(mode="json"))
    if not isinstance(value, dict):
        raise TypeError("Pydantic JSON dump must be an object")
    return value


def _records(value: JsonValue) -> list[dict[str, JsonValue]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _pick(record: Mapping[str, JsonValue], keys: Sequence[str]) -> dict[str, JsonValue]:
    return {key: record.get(key) for key in keys}


def _optional_text(record: object, name: str) -> str | None:
    value: object | None = getattr(record, name, None)
    return value if isinstance(value, str) and value else None


def safe_json_for_html(data: JsonValue) -> str:
    """Serialize JSON without any sequence that can break out of a script element."""

    text = json.dumps(data, ensure_ascii=False)
    for raw, escaped in _HTML_ESCAPES:
        text = text.replace(raw, escaped)
    return text


def ir_payload(ir: CircuitIR) -> dict[str, JsonValue]:
    """Project the canonical circuit snapshot onto the workbench contract."""

    regions = [_pick(_dump(region), _REGION_KEYS) for region in ir.regions]
    if not any(
        region.get("layer") == "BoardOutline" or "outline" in str(region.get("kind", "")).lower()
        for region in regions
    ):
        for idx, loop in enumerate(extract_board_outline(ir)):
            if len(loop) < 3:
                continue
            xs = [x for x, _ in loop]
            ys = [y for _, y in loop]
            regions.append({
                "id": f"extracted-outline-{idx}",
                "kind": "board_outline",
                "layer": "BoardOutline",
                "points": _as_json([[float(x), float(y)] for x, y in loop]),
                "bounding_box": _as_json([min(xs), min(ys), max(xs), max(ys)]),
            })

    return {
        "schema_version": ir.schema_version,
        "snapshot_id": ir.snapshot_id,
        "board_name": ir.board_name,
        "unit": ir.unit,
        "source_kind": ir.source_kind,
        "completeness": ir.completeness,
        "summary": _as_json(ir.summary),
        "components": [_pick(_dump(component), _COMPONENT_KEYS) for component in ir.components],
        "nets": [_pick(_dump(net), _NET_KEYS) for net in ir.nets],
        "pads": [_pick(_dump(pad), _PAD_KEYS) for pad in ir.pads],
        "tracks": [_pick(_dump(track), _TRACK_KEYS) for track in ir.tracks],
        "vias": [_pick(_dump(via), _VIA_KEYS) for via in ir.vias],
        "pours": [_pick(_dump(pour), _POUR_KEYS) for pour in ir.pours],
        "regions": [*regions],
        "testpoints": [_pick(_dump(point), _TESTPOINT_KEYS) for point in ir.testpoints],
    }


def _linked_rule_ids(option: MeasurementOption, rules: Sequence[ConstraintRule]) -> list[str]:
    """Reproduce the engine's (kind, nets, unit) measurement grouping."""

    return [
        rule.rule_id
        for rule in rules
        if rule.kind == option.kind
        and rule.net_names == option.net_names
        and rule.unit == option.unit
        and set(rule.component_ids).issubset(option.component_ids)
    ]


def _recommendation_payload(recommendation: object | None) -> JsonValue:
    if not isinstance(recommendation, BaseModel):
        return None
    return _pick(_dump(recommendation), _RECOMMENDATION_KEYS)


def state_payload(state: BringupState) -> dict[str, JsonValue]:
    """Project the bring-up state, including the option-to-rule evaluation map."""

    plan = _dump(state.soldering_plan)
    steps = _records(plan.get("steps"))
    rules = state.rules
    return {
        "snapshot_id": state.snapshot_id,
        "board_name": state.board_name,
        "power_safe_to_energize": state.power_safe_to_energize,
        "safety_gate_reason": state.safety_gate_reason,
        "spec_confirmed": state.spec_confirmed,
        "spec_status": state.spec_status,
        "spec_gate_reasons": _as_json(state.spec_gate_reasons),

        "completed_stages": _as_json(state.completed_stages),
        "soldering_plan": {
            "steps": [_pick(step, _STEP_KEYS) for step in steps],
            "active_stage_id": plan.get("active_stage_id"),
        },
        "fault_domains": [_dump(domain) for domain in state.fault_domains],
        "rules": [_pick(_dump(rule), _RULE_KEYS) for rule in rules],
        "observations": [_pick(_dump(observation), _OBSERVATION_KEYS) for observation in state.observations],
        "options": [
            {
                **_pick(_dump(option), _OPTION_KEYS),
                "rule_ids": _linked_rule_ids(option, rules),
            }
            for option in state.options
        ],
        "recommended_option": _recommendation_payload(state.recommended_option),
        "warnings": _as_json(state.warnings),
    }


def dft_plan_payload(plan: DftPlanReport) -> dict[str, JsonValue]:
    """Project optional DFT decisions and the validated write geometry."""

    decisions: list[JsonValue] = []
    for decision in plan.decisions:
        candidate = decision.candidate
        decisions.append({
            "net": decision.net.name,
            "selected_level": decision.selected_level,
            "action": decision.action,
            "requires_write": decision.requires_write,
            "candidate": {
                "x": candidate.x,
                "y": candidate.y,
                "layer": candidate.layer,
                "label": _optional_text(candidate, "label") or decision.net.name,
            },
        })
    refusals: list[JsonValue] = [
        {
            "net": refusal.net_name,
            "reason_code": refusal.reason_code,
            "message": refusal.message,
        }
        for refusal in plan.refusals
    ]
    write_plan = plan.write_plan
    write = _dump(write_plan) if write_plan is not None else {}
    return {
        "snapshot_id": plan.snapshot_id,
        "completeness": plan.completeness,
        "decisions": decisions,
        "refusals": refusals,
        "write_plan": {
            "pad_diameter_mil": write.get("pad_diameter_mil"),
            "testpoints": [_pick(point, _TESTPOINT_KEYS) for point in _records(write.get("testpoints"))],
            "tracks": [_pick(track, _WRITE_TRACK_KEYS) for track in _records(write.get("tracks"))],
        },
        "warnings": _as_json(plan.warnings),
    }


def build_workbench_payload(
    ir: CircuitIR, state: BringupState, *, dft_plan: DftPlanReport | None = None,
) -> dict[str, JsonValue]:
    """Build the single JSON document embedded in the exported workbench."""

    if state.snapshot_id != ir.snapshot_id:
        raise ValueError("Bring-up state belongs to another snapshot")
    if dft_plan is not None and dft_plan.snapshot_id != ir.snapshot_id:
        raise ValueError("DFT plan belongs to another snapshot")
    payload: dict[str, JsonValue] = {
        "schema_version": "1.0",
        "generator": "boardbringup.workbench",
        "ir": ir_payload(ir),
        "state": state_payload(state),
    }
    if dft_plan is not None:
        payload["dft_plan"] = dft_plan_payload(dft_plan)
    return payload
