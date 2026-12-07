"""Deterministic zero-touch draft inference for bring-up specifications."""

from __future__ import annotations

import re

from boardbringup.ir.models import CircuitIR

from .spec import BringupSpec, ComponentSpec, RailSpec, StageSpec
from .spec_document import (CoverageEntry, FieldEvidence, SpecDocument,
                            UnresolvedItem, compute_spec_content_hash)
from .templates import _component_template, _discover_component, _net_function, _nominal


_ABBREVIATIONS = {"VIN", "VBUS", "VBAT", "BAT", "VOUT", "VCC", "VDD", "AVDD", "DVDD"}


def _has_negative_voltage(name: str) -> bool:
    upper = name.upper()
    return bool(re.search(
        r"(?:^|[^A-Z0-9.])-\s*\d+(?:\.\d+)?V?\d*"
        r"|(?:^|[^A-Z0-9])(?:AVDD|DVDD|VDD|VCC|VSS|VEE|V)-\s*\d+(?:\.\d+)?V?\d*"
        r"|(?:^|[_-])N\d+(?:\.\d+)?V\d*\b",
        upper,
    ))


def _rail_voltage(name: str) -> float | None:
    if _has_negative_voltage(name):
        return None
    tokens = re.split(r"[^A-Z0-9.+]+", name.upper())
    candidates = [token for token in tokens if token]
    # Underscore-separated labels are common, and also allow compact forms like VIN5V.
    candidates.extend(re.findall(r"(?:\d+(?:\.\d+)?V\d*|\d+\.\d+V)", name.upper()))
    for token in candidates:
        value = _nominal(token)
        if value is not None:
            return value
    match = re.search(r"(?:^|[^A-Z0-9])(\d+(?:\.\d+)?V\d*)(?:$|[^A-Z0-9])", name.upper())
    if match:
        return _nominal(match[1])
    compact = re.fullmatch(r"(?:VIN|VOUT|VBUS|VBAT)(\d+(?:\.\d+)?V\d*)", name.upper())
    if compact:
        return _nominal(compact[1])
    if name.upper() in _ABBREVIATIONS:
        return None
    return None


def _infer_role(net_name: str, net_role: str | None) -> str:
    function = _net_function(type("NetLike", (), {"name": net_name, "role": net_role})())
    if function != "other":
        return function
    normalized = re.sub(r"[^A-Z0-9]", "", net_name.upper())
    if normalized.startswith(("VIN", "VBUS", "VBAT", "POWERIN")):
        return "input"
    if (normalized.startswith(("VOUT", "VCC", "VDD", "VSYS"))
            or _rail_voltage(net_name) is not None or _has_negative_voltage(net_name)):
        return "output"
    return function

def infer_spec_draft(ir: CircuitIR, *, source_sha256: str = "") -> SpecDocument:
    grounds = tuple(net.name for net in ir.nets if net.name.upper() in
                    {"GND", "AGND", "DGND", "PGND", "EARTH", "GROUND"}
                    or (net.role or "").upper() in {"GROUND", "GND"})
    grounds = tuple(dict.fromkeys(grounds))
    ground_lookup = set(grounds)
    evidence_ids = ir.evidence_ids
    rails: list[RailSpec] = []
    field_evidence: list[FieldEvidence] = []
    unresolved: list[UnresolvedItem] = []
    candidates = [net for net in ir.nets if net.name not in ground_lookup
                  and _infer_role(net.name, net.role) in {"input", "output"}]
    selected_ground = grounds[0] if len(grounds) == 1 else None
    for net in candidates:
        voltage = _rail_voltage(net.name)
        role = _infer_role(net.name, net.role)
        rails.append(RailSpec(net_name=net.name, nominal_voltage_v=voltage,
            min_gnd_resistance_ohm=50.0, role=role, ground_net=selected_ground))
        field_evidence.append(FieldEvidence(field_path=f"spec.rails[{net.name}].role",
            candidate_value=role, rule_id="net-function-v1", source="net_name", evidence_ids=evidence_ids))
        field_evidence.append(FieldEvidence(field_path=f"spec.rails[{net.name}].min_gnd_resistance_ohm",
            candidate_value=50.0, rule_id="default-min-ground-resistance-v1", source="default_reference",
            evidence_ids=evidence_ids, note="默认参考值 50Ω，待用户确认"))
        if voltage is not None:
            field_evidence.append(FieldEvidence(field_path=f"spec.rails[{net.name}].nominal_voltage_v",
                candidate_value=voltage, rule_id="rail-voltage-token-v1", source="net_name",
                evidence_ids=evidence_ids))
        else:
            note = ("检测到可能的负电源网络，当前仅支持正压自动推断，请人工核对或输入。"
                    if _has_negative_voltage(net.name)
                    else "无法从网络名称确定标称电压，请用户输入。")
            unresolved.append(UnresolvedItem(item_id=f"voltage:{net.name}",
                field_path=f"spec.rails[{net.name}].nominal_voltage_v",
                reason=note))
        if len(grounds) > 1:
            unresolved.append(UnresolvedItem(item_id=f"ground:{net.name}",
                field_path=f"spec.rails[{net.name}].ground_net",
                reason="存在多个独立地网络，请显式选择参考地。", blocking=True))
        elif selected_ground is not None:
            field_evidence.append(FieldEvidence(field_path=f"spec.rails[{net.name}].ground_net",
                candidate_value=selected_ground, rule_id="single-ground-reference-v1", source="topology",
                evidence_ids=evidence_ids))
    inferred_components: list[ComponentSpec] = []
    component_nets: dict[str, tuple[str, ...]] = {}
    reference_spec = BringupSpec(ground_nets=grounds)
    for component in ir.components:
        inferred = _discover_component(ir, component, reference_spec)
        if inferred is None:
            if _component_template(component) is not None:
                unresolved.append(UnresolvedItem(
                    item_id=f"component-ground:{component.reference}",
                    field_path=f"spec.components[{component.reference}].ground_net",
                    reason="无法从拓扑唯一确定器件参考地，请先核对参考地设置。", blocking=False,
                ))
            continue
        inferred_components.append(inferred)
        related = tuple(net for net in (inferred.input_net, inferred.output_net, inferred.enable_net,
                        inferred.feedback_net, inferred.switch_net) if net is not None)
        component_nets[inferred.ref] = related
        field_evidence.append(FieldEvidence(field_path=f"spec.components[{inferred.ref}].template",
            candidate_value=inferred.template, rule_id="component-template-v1",
            source="component_template", evidence_ids=evidence_ids))
    stage_nets = {"power_input": tuple(net.net_name for net in rails if net.role == "input"),
                  "regulators": tuple(net.net_name for net in rails if net.role == "output"),
                  "control_feedback": tuple(dict.fromkeys(
                      name for names in component_nets.values() for name in names
                      if name not in ground_lookup and name not in {rail.net_name for rail in rails}))}
    stage_defs = (("power_input", "Power input", 0), ("regulators", "Regulators", 1),
                  ("control_feedback", "Control and feedback", 2))
    stages = tuple(StageSpec(stage_id=stage_id, label=label, order=order,
        component_refs=tuple(component.ref for component in inferred_components
                             if ((stage_id == "regulators" and component.template in {"ldo", "dcdc"})
                                 or (stage_id == "control_feedback" and component.template not in {"ldo", "dcdc"}))),
        net_names=stage_nets[stage_id]) for stage_id, label, order in stage_defs)
    spec = BringupSpec(board_name=ir.board_name, ground_nets=grounds, stages=stages,
                       rails=tuple(rails), components=tuple(inferred_components))
    coverage = tuple(CoverageEntry(net_name=rail.net_name) for rail in rails)
    required_nets = tuple(rail.net_name for rail in rails)
    digest = compute_spec_content_hash(spec, coverage, required_nets)
    return SpecDocument(doc_id=f"spec-{ir.snapshot_id}", snapshot_id=ir.snapshot_id,
        pcb_uuid=ir.pcb_uuid, source_sha256=source_sha256, spec=spec, coverage=coverage,
        required_nets=required_nets,
        field_evidence=tuple(field_evidence), unresolved_items=tuple(unresolved), content_hash=digest)
