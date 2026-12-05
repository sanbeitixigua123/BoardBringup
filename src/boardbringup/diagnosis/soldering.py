"""Build ordered assembly steps and bind them to known probe points."""

from __future__ import annotations

from collections.abc import Sequence

from boardbringup.ir.models import CircuitIR, FrozenModel

from .spec import BringupSpec, StageSpec
from .templates import _component_targets, _ground_names, _net_function, _TEMPLATE_STAGE


class SolderStep(FrozenModel):
    step_id: str
    stage_id: str
    order: int
    title: str
    component_refs: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    testpoint_ids: tuple[str, ...] = ()
    verify_before_next: str = ""
    safety_note: str = ""
    completed: bool = False


class SolderingPlan(FrozenModel):
    snapshot_id: str
    steps: tuple[SolderStep, ...] = ()
    completed_stages: tuple[str, ...] = ()
    active_stage_id: str | None = None


_DEFAULT_STAGES = (
    StageSpec(stage_id="power_input", label="Power input", order=0),
    StageSpec(stage_id="regulators", label="Regulators", order=1),
    StageSpec(stage_id="control_feedback", label="Control and feedback", order=2),
    StageSpec(stage_id="load_and_io", label="Load and I/O", order=3),
)
_STAGE_BY_FUNCTION = {
    "input": "power_input", "output": "regulators", "switch": "regulators",
    "enable": "control_feedback", "feedback": "control_feedback",
}


def build_soldering_plan(
    ir: CircuitIR, *, spec: BringupSpec | None = None, completed_stages: Sequence[str] = (),
) -> SolderingPlan:
    authored = bool(spec is not None and spec.stages)
    stages = list(spec.stages if spec is not None and spec.stages else _DEFAULT_STAGES)
    stage_ids = {stage.stage_id for stage in stages}
    if len(stage_ids) != len(stages):
        raise ValueError("Duplicate soldering stage ID")
    known_nets = {net.name for net in ir.nets}
    refs = {component.id: component.reference for component in ir.components}
    refs.update({component.reference: component.reference for component in ir.components})
    components_by_stage: dict[str, set[str]] = {}
    nets_by_stage: dict[str, set[str]] = {}
    for stage in stages:
        unknown_nets = set(stage.net_names) - known_nets
        unknown_refs = set(stage.component_refs) - refs.keys()
        if unknown_nets or unknown_refs:
            raise ValueError(f"Unknown snapshot targets in stage {stage.stage_id!r}: "
                             f"nets={sorted(unknown_nets)}, components={sorted(unknown_refs)}")
        components_by_stage[stage.stage_id] = {refs[ref] for ref in stage.component_refs}
        nets_by_stage[stage.stage_id] = set(stage.net_names)

    def ensure_stage(stage_id: str) -> None:
        if stage_id in stage_ids:
            return
        if authored:
            raise ValueError(f"Unknown soldering stage {stage_id!r}")
        order = max((stage.order for stage in stages), default=-1) + 1
        stages.append(StageSpec(stage_id=stage_id, label=stage_id, order=order))
        stage_ids.add(stage_id)
        components_by_stage[stage_id] = set()
        nets_by_stage[stage_id] = set()

    for component, target in _component_targets(ir, spec):
        stage_id = target.stage_id
        if stage_id is None and not authored and not any(
            component.reference in refs_in_stage for refs_in_stage in components_by_stage.values()
        ):
            stage_id = _TEMPLATE_STAGE[target.template]
        if stage_id is None:
            continue
        ensure_stage(stage_id)
        components_by_stage[stage_id].add(component.reference)
        for net_name in (target.output_net, target.switch_net):
            if net_name is not None and not any(net_name in names for names in nets_by_stage.values()):
                nets_by_stage[stage_id].add(net_name)

    for rail in spec.rails if spec is not None else ():
        if rail.stage_id is not None:
            if rail.net_name not in known_nets:
                raise ValueError(f"Stage target names unknown rail {rail.net_name!r}")
            ensure_stage(rail.stage_id)
            nets_by_stage[rail.stage_id].add(rail.net_name)

    if not authored:
        assigned_refs = set().union(*components_by_stage.values())
        assigned_nets = set().union(*nets_by_stage.values())
        ground_names = set(_ground_names(ir, spec))
        for net in ir.nets:
            if net.name not in assigned_nets and net.name not in ground_names:
                group = _STAGE_BY_FUNCTION.get(_net_function(net), "load_and_io")
                nets_by_stage[group].add(net.name)
        net_names = nets_by_stage["power_input"]
        input_pads = {pad.id for pad in ir.pads if pad.net in net_names}
        input_pads.update(pad_id for net in ir.nets if net.name in net_names for pad_id in net.pad_ids)
        input_components = {pad.component_id for pad in ir.pads if pad.id in input_pads}
        for component in ir.components:
            if component.reference in assigned_refs:
                continue
            role = (component.role or "").lower()
            on_input = component.id in input_components or not input_pads.isdisjoint(component.pad_ids)
            is_input = on_input and (role in {"connector", "protection", "power_input"}
                                     or component.reference.upper().startswith(("J", "F", "D")))
            components_by_stage["power_input" if is_input else "load_and_io"].add(component.reference)

    completed = set(completed_stages)
    steps = tuple(
        SolderStep(
            step_id=f"solder:{stage.stage_id}", stage_id=stage.stage_id, order=stage.order,
            title=stage.label, component_refs=tuple(sorted(components_by_stage[stage.stage_id])),
            net_names=tuple(sorted(nets_by_stage[stage.stage_id])),
            testpoint_ids=tuple(sorted(point.id for point in ir.testpoints
                                       if point.net in nets_by_stage[stage.stage_id])),
            verify_before_next="Inspect orientation and solder joints. Check the stage's unpowered measurements.",
            safety_note=stage.safety_note or "Disconnect power and discharge the board before soldering or resistance checks.",
            completed=stage.stage_id in completed,
        )
        for stage in sorted(stages, key=lambda stage: (stage.order, stage.stage_id))
    )
    return SolderingPlan(
        snapshot_id=ir.snapshot_id, steps=steps,
        completed_stages=tuple(step.stage_id for step in steps if step.completed),
        active_stage_id=next((step.stage_id for step in steps if not step.completed), None),
    )
