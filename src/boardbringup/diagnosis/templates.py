"""Declarative bring-up checks bound to circuit nets, components and evidence."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import quote

from boardbringup.ir.models import CircuitIR, IrComponent, IrNet

from .ports import ConstraintRule, FaultDomain, RuleProviderRegistry
from .spec import BringupSpec, ComponentSpec, RailSpec, _ComponentTemplate

_GROUNDS = BringupSpec().ground_nets
_TEMPLATE_STAGE = {
    "ldo": "regulators", "dcdc": "regulators", "divider": "control_feedback",
    "enable_reset": "control_feedback", "load_switch": "load_and_io",
}
_PART_HINTS: dict[_ComponentTemplate, tuple[str, ...]] = {
    "ldo": ("LDO", "AMS1117", "LM1117", "AP2112", "XC6206", "TPS7A", "LINEARREGULATOR"),
    "dcdc": ("DCDC", "BUCK", "BOOST", "MP1584", "MP2307", "LM2596", "TPS543"),
    "divider": ("DIVIDER", "DIVIDERRESISTOR"),
    "load_switch": ("LOADSWITCH", "TPS229", "AP228"),
    "enable_reset": ("ENABLERESET", "RESET", "SUPERVISOR", "RESETIC"),
}


def _grounded(ir: CircuitIR, candidates: Iterable[str]) -> tuple[str, ...]:
    known = set(ir.evidence_ids)
    return tuple(sorted(known.intersection(candidates))) or (f"{ir.snapshot_id}:board",)


def _object_evidence(
    ir: CircuitIR, component_ids: Iterable[str], net_names: Iterable[str],
) -> tuple[str, ...]:
    prefix = ir.snapshot_id
    return _grounded(ir, (
        *(f"{prefix}:components:{item}" for item in component_ids),
        *(f"{prefix}:nets:{item}" for item in net_names),
    ))


def _norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _ground_names(ir: CircuitIR, spec: BringupSpec | None = None) -> tuple[str, ...]:
    names = {net.name for net in ir.nets}
    configured = spec.ground_nets if spec is not None else _GROUNDS
    components = spec.components if spec is not None else ()
    return tuple(dict.fromkeys(
        name for name in (
            *configured,
            *(item.ground_net for item in components),
            *(net.name for net in ir.nets if _norm(net.role or "") in {"GROUND", "GND"}
              or net.name.upper() in configured),
        ) if name in names
    ))


def _net_function(net: IrNet) -> str:
    name, role = _norm(net.name), _norm(net.role or "")
    if role in {"POWERINPUT", "SUPPLYINPUT", "INPUTPOWER", "VIN"} or name in {
        "VIN", "VBUS", "VBAT", "BAT", "VCCIN", "DCIN", "POWERIN", "5VIN", "12VIN",
    }:
        return "input"
    for function, names in (
        ("enable", ("EN", "ENABLE", "SHDN", "RESET", "NRST", "RST", "RESETN", "PWRON")),
        ("feedback", ("FB", "FEEDBACK", "VFB", "TAP", "DIV")),
        ("switch", ("SW", "SWITCH", "LX", "PHASE")),
    ):
        if role in names or name in names or any(
            token in names for token in re.split(r"[^A-Z0-9]+", net.name.upper())
        ):
            return function
    if role in {"POWER", "SUPPLY", "RAIL", "REGULATED", "POWEROUTPUT", "VOUT"} or (
        name in {"VOUT", "VCC", "VDD", "AVDD", "DVDD", "VSYS"} or _nominal(net.name) is not None
    ):
        return "output"
    return "other"


def _nominal(name: str) -> float | None:
    match = re.fullmatch(r"\+?(\d+)V(\d*)", name.upper())
    if match:
        return float(f"{match[1]}.{match[2] or '0'}")
    match = re.fullmatch(r"\+?(\d+\.\d+)V", name.upper())
    return float(match[1]) if match else None


def _connected_nets(ir: CircuitIR, component: IrComponent) -> frozenset[str]:
    pad_ids = set(component.pad_ids)
    owned_pads = tuple(pad for pad in ir.pads if pad.component_id == component.id or pad.id in pad_ids)
    pad_ids.update(pad.id for pad in owned_pads)
    return frozenset(
        {net.name for net in ir.nets if not pad_ids.isdisjoint(net.pad_ids)}
        | {pad.net for pad in owned_pads if pad.net is not None}
    )


def _component_template(component: IrComponent) -> _ComponentTemplate | None:
    role, value = _norm(component.role or ""), _norm(component.value)
    return next((key for key, hints in _PART_HINTS.items() if role in hints or value in hints
                 or any(value.startswith(part) for part in hints if any(c.isdigit() for c in part))), None)


def _discover_component(ir: CircuitIR, component: IrComponent, spec: BringupSpec | None) -> ComponentSpec | None:
    template = _component_template(component)
    if template is None:
        return None
    connected = _connected_nets(ir, component)
    grounds = _ground_names(ir, spec)
    candidates = grounds if len(grounds) == 1 else tuple(name for name in grounds if name in connected)
    if len(candidates) != 1:
        return None
    selected_ground = candidates[0]

    def terminal(function: str) -> str | None:
        matches = [net.name for net in ir.nets if net.name in connected and net.name not in grounds
                   and _net_function(net) == function]
        return matches[0] if len(matches) == 1 else None

    feedback = terminal("feedback")
    enable = terminal("enable")
    output = terminal("output")
    if template == "divider":
        output = feedback or output
    return ComponentSpec(
        ref=component.reference, template=template, input_net=terminal("input"), output_net=output,
        ground_net=selected_ground,
        enable_net=enable, feedback_net=feedback, switch_net=terminal("switch"),
        expected_voltage_v=_nominal(output) if output is not None else None,
    )


def _component_targets(
    ir: CircuitIR, spec: BringupSpec | None,
) -> tuple[tuple[IrComponent, ComponentSpec], ...]:
    if spec is not None and (spec.components or spec.rails):
        targets: list[tuple[IrComponent, ComponentSpec]] = []
        seen: set[str] = set()
        known_nets = {net.name for net in ir.nets}
        for item in spec.components:
            matches = [component for component in ir.components if item.ref in (component.id, component.reference)]
            if len(matches) != 1:
                raise ValueError(f"Component target {item.ref!r} must resolve uniquely in the snapshot")
            component = matches[0]
            if component.id in seen:
                raise ValueError(f"Duplicate component target {item.ref!r}")
            seen.add(component.id)
            for name in (item.input_net, item.output_net, item.enable_net, item.feedback_net, item.switch_net):
                if name is not None and name not in known_nets:
                    raise ValueError(f"Component {item.ref!r} names unknown net {name!r}")
            if item.ground_net not in known_nets and item.ground_net != "GND":
                raise ValueError(f"Component {item.ref!r} names unknown ground {item.ground_net!r}")
            targets.append((component, item))
        return tuple(targets)
    return tuple(
        (component, item) for component in ir.components
        if (item := _discover_component(ir, component, spec)) is not None
    )


@dataclass(frozen=True)
class _Check:
    name: str
    kind: str
    net: str | None
    reference: str | None = None
    minimum: float | None = None
    maximum: float | None = None


_UNITS = {"resistance": "ohm", "voltage": "V", "enable": "V", "ratio": "ratio"}


def _window(
    name: str, net: str | None, ground: str | None, nominal: float | None, tolerance: float,
    *, kind: str = "voltage",
) -> _Check:
    if nominal is None:
        return _Check(name, kind, net, ground)
    span = abs(nominal) * (tolerance / 100)
    return _Check(name, kind, net, ground, nominal - span, nominal + span)


def _resistance(item: ComponentSpec, net: str | None, ground: str | None) -> _Check:
    return _Check("resistance_to_ground", "resistance", net if ground else None, ground,
                  item.min_gnd_resistance_ohm)


def _enable(item: ComponentSpec, ground: str | None) -> _Check:
    return _Check("enable", "enable", item.enable_net, ground, item.enable_threshold_v)


def _rail_nominal(spec: BringupSpec | None, net: str | None) -> float | None:
    if net is None:
        return None
    if spec is not None:
        for rail in spec.rails:
            if rail.net_name == net and rail.nominal_voltage_v is not None:
                return rail.nominal_voltage_v
    return _nominal(net)


def _make_rule(
    ir: CircuitIR, template: str, domain: str, check: _Check, component_ids: tuple[str, ...] = (),
) -> ConstraintRule | None:
    if check.net is None or check.net == check.reference:
        return None
    nets = (check.net,) if check.reference is None else (check.net, check.reference)
    return ConstraintRule(
        rule_id=f"{template}:{domain}:{check.name}", snapshot_id=ir.snapshot_id,
        template_id=template, kind=check.kind, component_ids=component_ids, net_names=nets,
        fault_domain_ids=(domain,), minimum=check.minimum, maximum=check.maximum,
        unit=_UNITS[check.kind], evidence_ids=_object_evidence(ir, component_ids, nets),
    )


class _ComponentProvider:
    provider_id: str

    def __init__(self, spec: BringupSpec | None = None) -> None:
        self.spec = spec

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        raise NotImplementedError

    def rules(self, ir: CircuitIR) -> tuple[ConstraintRule, ...]:
        grounds = _ground_names(ir, self.spec)
        result: list[ConstraintRule] = []
        for component, item in _component_targets(ir, self.spec):
            if item.template != self.provider_id:
                continue
            ground = item.ground_net if item.ground_net in grounds else None
            if item.ground_net == "GND" and ground is None and len(grounds) == 1:
                ground = grounds[0]
            domain = f"component:{quote(component.id, safe='')}"
            for check in self.checks(item, ground):
                rule = _make_rule(ir, self.provider_id, domain, check, (component.id,))
                if rule is not None:
                    result.append(rule)
        return tuple(result)


class LdoRuleProvider(_ComponentProvider):
    provider_id = "ldo"

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        output = item.expected_voltage_v
        if output is None:
            output = _rail_nominal(self.spec, item.output_net)
        minimum = item.min_input_v
        if minimum is None and output is not None and item.max_dropout_v is not None:
            minimum = output + item.max_dropout_v
        return (
            _resistance(item, item.output_net or item.input_net, ground),
            _Check("input_supply", "voltage", item.input_net, ground, minimum),
            _enable(item, ground),
            _window("output", item.output_net, ground, output, item.voltage_tolerance_pct),
        )


class DcdcRuleProvider(_ComponentProvider):
    provider_id = "dcdc"

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        output = item.expected_voltage_v
        if output is None:
            output = _rail_nominal(self.spec, item.output_net)
        # A switch node has no generic DC limit. Supply a rail target to evaluate it.
        switch = _rail_nominal(self.spec, item.switch_net)
        feedback = _rail_nominal(self.spec, item.feedback_net)
        if feedback is None and output is not None and item.divider_ratio is not None:
            feedback = output * item.divider_ratio
        return (
            _resistance(item, item.output_net or item.input_net, ground),
            _Check("input_supply", "voltage", item.input_net, ground, item.min_input_v),
            _enable(item, ground),
            _window("switch", item.switch_net, ground, switch, item.voltage_tolerance_pct),
            _window("feedback", item.feedback_net, ground, feedback, item.voltage_tolerance_pct),
            _window("output", item.output_net, ground, output, item.voltage_tolerance_pct),
        )


class DividerRuleProvider(_ComponentProvider):
    provider_id = "divider"

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        tap = item.output_net or item.feedback_net
        input_v = _rail_nominal(self.spec, item.input_net)
        output = item.expected_voltage_v
        if output is None and input_v is not None and item.divider_ratio is not None:
            output = input_v * item.divider_ratio
        return (
            _resistance(item, tap, ground),
            _window("feedback_tap", tap, ground, output, item.voltage_tolerance_pct),
            _window("divider_ratio", tap if item.input_net and item.divider_ratio is not None else None,
                    item.input_net, item.divider_ratio, item.voltage_tolerance_pct, kind="ratio"),
        )


class LoadSwitchRuleProvider(_ComponentProvider):
    provider_id = "load_switch"

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        output = item.expected_voltage_v
        if output is None:
            output = _rail_nominal(self.spec, item.output_net)
        return (
            _resistance(item, item.output_net, ground),
            _enable(item, ground),
            _window("output", item.output_net, ground, output, item.voltage_tolerance_pct),
        )


class EnableResetRuleProvider(_ComponentProvider):
    provider_id = "enable_reset"

    def checks(self, item: ComponentSpec, ground: str | None) -> tuple[_Check, ...]:
        threshold = item.enable_threshold_v
        return (_Check("enable_reset", "enable", item.enable_net or item.output_net or item.input_net,
                       ground, threshold),)


class _RailProvider:
    provider_id = "rail"

    def __init__(self, spec: BringupSpec | None) -> None:
        self.spec = spec

    def rules(self, ir: CircuitIR) -> tuple[ConstraintRule, ...]:
        known = {net.name: net for net in ir.nets}
        grounds = _ground_names(ir, self.spec)
        if self.spec is not None and (self.spec.rails or self.spec.components):
            rails = self.spec.rails
        else:
            rails = tuple(
                RailSpec(net_name=net.name, nominal_voltage_v=_nominal(net.name), role=function)
                for net in ir.nets if net.name not in grounds
                and (function := _net_function(net)) in {"input", "output"}
            )
        ground = next(iter(grounds), None)
        seen: set[str] = set()
        result: list[ConstraintRule] = []
        for rail in rails:
            if rail.net_name not in known or rail.net_name in grounds:
                raise ValueError(f"Rail {rail.net_name!r} must reference a non-ground snapshot net")
            if rail.net_name in seen:
                raise ValueError(f"Duplicate rail {rail.net_name!r}")
            seen.add(rail.net_name)
            domain = f"rail:{quote(rail.net_name, safe='')}"
            role = _norm(rail.role)
            is_input = role in {"INPUT", "POWERINPUT"} or _net_function(known[rail.net_name]) == "input"
            suffix = "input_supply" if is_input else "output"
            rail_ground = rail.ground_net if rail.ground_net in grounds else ground
            checks = [_window(suffix, rail.net_name, rail_ground, rail.nominal_voltage_v, rail.tolerance_pct)]
            if ground is not None and role in {"POWER", "INPUT", "OUTPUT", "SUPPLY", "POWERINPUT", "RAIL"}:
                checks.insert(0, _Check("resistance_to_ground", "resistance", rail.net_name, rail_ground,
                                       rail.min_gnd_resistance_ohm))
            for check in checks:
                rule = _make_rule(ir, self.provider_id, domain, check)
                if rule is not None:
                    result.append(rule)
        return tuple(result)


def default_rule_provider_registry(spec: BringupSpec | None = None) -> RuleProviderRegistry:
    registry = RuleProviderRegistry()
    for provider in (
        LdoRuleProvider(spec), DcdcRuleProvider(spec), DividerRuleProvider(spec),
        LoadSwitchRuleProvider(spec), EnableResetRuleProvider(spec), _RailProvider(spec),
    ):
        registry.register(provider)
    return registry


def _domain_ids(rule: ConstraintRule) -> tuple[str, ...]:
    return rule.fault_domain_ids or (f"rule:{rule.rule_id}",)


def build_fault_domains(
    ir: CircuitIR, rules: Sequence[ConstraintRule], spec: BringupSpec | None = None,
) -> tuple[FaultDomain, ...]:
    groups: dict[str, list[ConstraintRule]] = {}
    for rule in rules:
        if rule.snapshot_id != ir.snapshot_id:
            raise ValueError(f"Rule {rule.rule_id} belongs to another snapshot")
        for domain in _domain_ids(rule):
            groups.setdefault(domain, []).append(rule)
    refs = {component.id: component.reference for component in ir.components}
    names = {stage.stage_id: stage.label for stage in spec.stages} if spec is not None else {}
    domains: list[FaultDomain] = []
    for domain, members in sorted(groups.items()):
        components = tuple(sorted({item for rule in members for item in rule.component_ids}))
        nets = tuple(sorted({item for rule in members for item in rule.net_names}))
        terminals = tuple(dict.fromkeys(rule.net_names[0] for rule in members if rule.net_names))
        label = names.get(domain) or ", ".join(refs.get(item, item) for item in components)
        domains.append(FaultDomain(
            domain_id=domain, snapshot_id=ir.snapshot_id, label=label or ", ".join(terminals) or domain,
            component_ids=components, net_names=nets,
            evidence_ids=_grounded(ir, (
                *_object_evidence(ir, components, nets), *(item for rule in members for item in rule.evidence_ids),
            )),
        ))
    return tuple(domains)
