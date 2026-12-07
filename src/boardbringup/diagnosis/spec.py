"""Configuration and snapshot-bound measurement input for board bring-up."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from boardbringup.ir.models import FrozenModel

from .ports import Observation


_ComponentTemplate = Literal["ldo", "dcdc", "divider", "load_switch", "enable_reset"]


class StageSpec(FrozenModel):
    stage_id: str
    label: str
    order: int = 0
    component_refs: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    safety_note: str = ""


class ComponentSpec(FrozenModel):
    ref: str
    template: _ComponentTemplate
    stage_id: str | None = None
    input_net: str | None = None
    output_net: str | None = None
    ground_net: str = "GND"
    enable_net: str | None = None
    feedback_net: str | None = None
    switch_net: str | None = None
    expected_voltage_v: float | None = None
    voltage_tolerance_pct: float = Field(default=5.0, ge=0)
    min_input_v: float | None = None
    max_dropout_v: float | None = Field(default=None, ge=0)
    min_gnd_resistance_ohm: float = Field(default=50.0, gt=0)
    enable_threshold_v: float | None = None
    divider_ratio: float | None = Field(default=None, gt=0, le=1)
    notes: str = ""


class RailSpec(FrozenModel):
    net_name: str
    nominal_voltage_v: float | None = None
    tolerance_pct: float = Field(default=5.0, ge=0)
    min_gnd_resistance_ohm: float = Field(default=50.0, gt=0)
    stage_id: str | None = None
    role: str = "power"
    ground_net: str | None = None


class BringupSpec(FrozenModel):
    schema_version: str = "1.0"
    board_name: str = ""
    ground_nets: tuple[str, ...] = ("GND", "AGND", "DGND", "PGND")
    stages: tuple[StageSpec, ...] = ()
    rails: tuple[RailSpec, ...] = ()
    components: tuple[ComponentSpec, ...] = ()


def _load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8-sig"))


def load_bringup_spec(path: Path) -> BringupSpec:
    return BringupSpec.model_validate(_load_yaml(path))


def load_observations(
    path: Path, *, expected_snapshot_id: str | None = None,
) -> tuple[Observation, ...]:
    data = _load_yaml(path)
    effective_snapshot_id = expected_snapshot_id
    if isinstance(data, dict):
        top_snapshot: object = data.get("snapshot_id")
        if top_snapshot is not None or "snapshot_id" in data:
            if not isinstance(top_snapshot, str) or not top_snapshot:
                raise ValueError("Observations file snapshot_id must be a non-empty string")
            if expected_snapshot_id is not None and top_snapshot != expected_snapshot_id:
                raise ValueError("Observations file snapshot_id does not match target snapshot")
            effective_snapshot_id = top_snapshot
        data = data.get("observations")
    if not isinstance(data, list):
        raise ValueError("Expected a list of observations or an observations mapping")

    result: list[Observation] = []
    for index, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise ValueError(f"Observation {index} must be a mapping")
        record: dict[str, object] = dict(item)
        if effective_snapshot_id is not None:
            row_snapshot = record.setdefault("snapshot_id", effective_snapshot_id)
            if row_snapshot != effective_snapshot_id:
                raise ValueError(f"Observation {index} belongs to another snapshot")
        has_id = "observation_id" in record
        if not has_id:
            record["observation_id"] = f"observation-{index}"
        observation = Observation.model_validate(record)
        if not has_id:
            content = observation.model_dump_json(exclude={"observation_id"})
            digest = hashlib.sha256(f"{index}:{content}".encode("utf-8")).hexdigest()[:24]
            observation = observation.model_copy(update={"observation_id": f"observation-{digest}"})
        result.append(observation)
    return tuple(result)
