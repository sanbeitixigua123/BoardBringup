"""Evaluate current board observations and choose one safe next measurement."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite, log2
from typing import Literal

from boardbringup.ir.models import CircuitIR, FrozenModel
from boardbringup.llm.client import GroundedDecisionSelector
from boardbringup.llm.ports import Decision, LLMClient

from .ports import ConstraintRule, DiagnosisReport, FaultDomain, MeasurementOption, Observation, RuleProviderRegistry
from .soldering import SolderingPlan, build_soldering_plan
from .spec import BringupSpec
from .spec_document import SpecDocument, validate_confirmed_spec
from .templates import _domain_ids, _ground_names, _grounded, build_fault_domains, default_rule_provider_registry

_POWEROFF = frozenset({"resistance", "continuity"})
_ELECTRICAL_KINDS = frozenset({"voltage", "enable"})
_UNIT_ALIASES = {
    "voltage": {"V": 1.0, "v": 1.0, "mV": 0.001, "mv": 0.001},
    "resistance": {"ohm": 1.0, "ohms": 1.0, "Ω": 1.0, "kohm": 1000.0,
                   "kΩ": 1000.0, "kOhm": 1000.0, "MΩ": 1_000_000.0, "MOhm": 1_000_000.0},
    "ratio": {"ratio": 1.0, "%": 0.01},
}


class FaultDomainState(FrozenModel):
    domain_id: str
    label: str
    status: Literal["candidate", "suspect", "ruled_out", "confirmed"]
    score: float
    component_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    matched_rule_ids: tuple[str, ...] = ()
    violated_rule_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()


class MeasurementRecommendation(FrozenModel):
    option_id: str
    label: str
    kind: str
    requires_power: bool
    net_names: tuple[str, ...] = ()
    testpoint_ids: tuple[str, ...] = ()
    unit: str | None = None
    information_gain: float = 0.0
    reason: str = ""
    source: Literal["deterministic", "llm_grounded"] = "deterministic"


class BringupState(FrozenModel):
    schema_version: str = "1.0"
    snapshot_id: str
    board_name: str
    power_safe_to_energize: bool
    safety_gate_reason: str
    spec_confirmed: bool = True
    spec_status: Literal["legacy_spec", "draft", "confirmed", "stale"] = "legacy_spec"
    spec_gate_reasons: tuple[str, ...] = ()
    completed_stages: tuple[str, ...] = ()
    soldering_plan: SolderingPlan
    fault_domains: tuple[FaultDomainState, ...] = ()
    rules: tuple[ConstraintRule, ...] = ()
    observations: tuple[Observation, ...] = ()
    options: tuple[MeasurementOption, ...] = ()
    recommended_option: MeasurementRecommendation | None = None
    llm_decision: Decision | None = None
    warnings: tuple[str, ...] = ()
    report: DiagnosisReport


@dataclass(frozen=True)
class _Measurement:
    option: MeasurementOption
    rules: tuple[ConstraintRule, ...]
    priority: int


@dataclass(frozen=True)
class _Result:
    observed: bool = False
    passed: bool | None = None
    observation_id: str | None = None


def _active_rules(
    ir: CircuitIR, rules: tuple[ConstraintRule, ...], plan: SolderingPlan,
    completed_stages: Sequence[str], spec: BringupSpec | None,
) -> tuple[ConstraintRule, ...]:
    if not completed_stages:
        return rules
    refs = {component.id: component.reference for component in ir.components}
    active = set(plan.completed_stages)
    grounds = set(_ground_names(ir, spec))
    if not active:
        return ()
    net_stages: dict[str, set[str]] = {}
    component_stages: dict[str, set[str]] = {}
    for step in plan.steps:
        for net in step.net_names:
            net_stages.setdefault(net, set()).add(step.stage_id)
        for ref in step.component_refs:
            component_stages.setdefault(ref, set()).add(step.stage_id)

    def is_active(rule: ConstraintRule) -> bool:
        owners: set[str] = set()
        for component in rule.component_ids:
            owners.update(component_stages.get(refs.get(component, component), ()))
        terminals = tuple(net for net in rule.net_names if net not in grounds)
        return (not owners or not active.isdisjoint(owners)) and all(
            not net_stages.get(net) or not active.isdisjoint(net_stages[net]) for net in terminals
        )

    return tuple(rule for rule in rules if is_active(rule))


def _priority(rule: ConstraintRule) -> int:
    suffix = rule.rule_id.rsplit(":", 1)[-1]
    if rule.kind == "resistance":
        return 0
    if rule.kind == "continuity":
        return 1
    if suffix == "input_supply":
        return 2
    if rule.kind == "enable":
        return 3
    if rule.kind == "ratio" or suffix in {"feedback", "feedback_tap"}:
        return 4
    return 5


def _measurements(ir: CircuitIR, rules: Sequence[ConstraintRule]) -> tuple[_Measurement, ...]:
    groups: dict[tuple[str, tuple[str, ...], str | None], list[ConstraintRule]] = {}
    for rule in rules:
        groups.setdefault((rule.kind, rule.net_names, rule.unit), []).append(rule)
    measurements: list[_Measurement] = []
    for (kind, nets, unit), members in groups.items():
        encoded = json.dumps((ir.snapshot_id, kind, nets, unit), separators=(",", ":"))
        option_id = f"measure:{hashlib.sha256(encoded.encode('utf-8')).hexdigest()[:24]}"
        components = tuple(sorted({item for rule in members for item in rule.component_ids}))
        testpoints = tuple(sorted({point.id for point in ir.testpoints if point.net in nets}))
        evidence = _grounded(ir, (
            *(item for rule in members for item in rule.evidence_ids),
            *(f"{ir.snapshot_id}:nets:{net}" for net in nets),
            *(f"{ir.snapshot_id}:components:{item}" for item in components),
            *(f"{ir.snapshot_id}:testpoints:{item}" for item in testpoints),
        ))
        target = " / ".join(nets) or ", ".join(components) or members[0].rule_id
        label = f"Measure {kind} at {target}" if kind != "ratio" else f"Measure voltage ratio {target}"
        measurements.append(_Measurement(MeasurementOption(
            option_id=option_id, snapshot_id=ir.snapshot_id, label=label, kind=kind, testpoint_ids=testpoints,
            component_ids=components, net_names=nets, unit=unit, requires_power=kind not in _POWEROFF,
            evidence_ids=evidence,
        ), tuple(members), min(_priority(rule) for rule in members)))
    return tuple(measurements)


def _compatible_kind(observed: str, expected: str) -> bool:
    return observed == expected or (observed in _ELECTRICAL_KINDS and expected in _ELECTRICAL_KINDS)


def _matches(
    obs: Observation, option: MeasurementOption, rule: ConstraintRule,
    return_paths: dict[str, set[tuple[str, ...]]],
) -> bool:
    if not _compatible_kind(obs.kind, option.kind):
        return False
    if obs.option_id not in (None, option.option_id):
        return False
    if obs.component_ids:
        component_ids = option.component_ids if obs.option_id is not None else rule.component_ids
        if component_ids and not set(obs.component_ids).issubset(component_ids):
            return False
        if not component_ids and not obs.net_names and obs.option_id is None:
            return False
    if not obs.net_names:
        return obs.option_id is not None or (not option.net_names and bool(obs.component_ids))
    if obs.net_names == option.net_names:
        return True
    if option.kind in _POWEROFF and len(obs.net_names) == len(option.net_names):
        return set(obs.net_names) == set(option.net_names)
    if option.kind in {"continuity", "ratio"} or not option.net_names or obs.net_names != option.net_names[:1]:
        return False
    # A target-only observation can stand for the single configured return path.
    return obs.option_id is not None or len(return_paths[option.net_names[0]]) == 1


def _numeric(value: float, measurement_kind: str, observed_unit: str | None, expected_unit: str | None) -> float | None:
    if observed_unit is None or observed_unit == expected_unit:
        return value if isfinite(value) else None
    scales = _UNIT_ALIASES.get("voltage" if measurement_kind == "enable" else measurement_kind, {})
    source, target = scales.get(observed_unit), scales.get(expected_unit or "")
    if source is None or target is None:
        return None
    converted = value * (source / target)
    return converted if isfinite(converted) else None


def _evaluate(rule: ConstraintRule, obs: Observation) -> _Result:
    value, expected = obs.value, rule.expected
    invalid = _Result(observation_id=obs.observation_id)
    if value is None:
        return invalid
    has_limits = rule.minimum is not None or rule.maximum is not None
    if isinstance(value, bool):
        if (has_limits or isinstance(expected, (float, str)) or rule.kind not in {"continuity", "enable"}
                or obs.unit not in (None, rule.unit)):
            return invalid
        return _Result(True, value == expected if isinstance(expected, bool) else None, obs.observation_id)
    if isinstance(value, str):
        if has_limits or not isinstance(expected, str):
            return invalid
        return _Result(True, value == expected, obs.observation_id)
    numeric = _numeric(value, rule.kind, obs.unit, rule.unit)
    if numeric is None or isinstance(expected, (str, bool)) or (rule.kind == "resistance" and numeric < 0):
        return invalid
    if not has_limits and expected is None:
        return _Result(True, observation_id=obs.observation_id)
    passed = ((rule.minimum is None or numeric >= rule.minimum)
              and (rule.maximum is None or numeric <= rule.maximum)
              and (expected is None or numeric == expected))
    return _Result(True, passed, obs.observation_id)


def _results(
    measurements: Sequence[_Measurement], observations: Sequence[Observation],
) -> dict[str, _Result]:
    paths: dict[str, set[tuple[str, ...]]] = {}
    for measurement in measurements:
        if measurement.option.net_names and measurement.option.kind != "ratio":
            net, *references = measurement.option.net_names
            paths.setdefault(net, set()).add(tuple(references))
    results: dict[str, _Result] = {}
    for measurement in measurements:
        for rule in measurement.rules:
            latest = next((obs for obs in reversed(observations)
                           if _matches(obs, measurement.option, rule, paths)), None)
            results[rule.rule_id] = _evaluate(rule, latest) if latest is not None else _Result()
    return results



def _domain_states(
    domains: Sequence[FaultDomain], measurements: Sequence[_Measurement], results: dict[str, _Result],
) -> tuple[FaultDomainState, ...]:
    by_domain: dict[str, list[ConstraintRule]] = {}
    failures: dict[str, set[str]] = {}
    for measurement in measurements:
        for rule in measurement.rules:
            for domain in _domain_ids(rule):
                by_domain.setdefault(domain, []).append(rule)
                result = results[rule.rule_id]
                if result.passed is False and result.observation_id is not None:
                    failures.setdefault(domain, set()).add(result.observation_id)
    states: list[FaultDomainState] = []
    for domain in domains:
        members = by_domain[domain.domain_id]
        matched = tuple(rule.rule_id for rule in members if results[rule.rule_id].passed is True)
        violated = tuple(rule.rule_id for rule in members if results[rule.rule_id].passed is False)
        status: Literal["candidate", "suspect", "ruled_out", "confirmed"]
        failure_count = len(failures.get(domain.domain_id, ()))
        if failure_count >= 2:
            status, score = "confirmed", 1.0
        elif failure_count:
            status, score = "suspect", 0.75
        elif len(matched) == len(members):
            status, score = "ruled_out", 0.0
        else:
            status, score = "candidate", 0.5 - 0.25 * len(matched) / len(members)
        states.append(FaultDomainState(
            domain_id=domain.domain_id, label=domain.label, status=status, score=score,
            component_ids=domain.component_ids, net_names=domain.net_names, evidence_ids=domain.evidence_ids,
            matched_rule_ids=tuple(sorted(matched)), violated_rule_ids=tuple(sorted(violated)),
        ))
    return tuple(sorted(states, key=lambda state: (-state.score, state.domain_id)))


def _entropy(weights: Sequence[float]) -> float:
    total = sum(weights)
    return -sum((weight / total) * log2(weight / total) for weight in weights if weight > 0)


def _information_gain(measurement: _Measurement, domains: Sequence[FaultDomainState]) -> float:
    tested = {domain for rule in measurement.rules
              if rule.minimum is not None or rule.maximum is not None or rule.expected is not None
              for domain in _domain_ids(rule)}
    if not tested:
        return 0.0
    # Single-fault approximation with an additional healthy/unmodeled hypothesis.
    priors = [1.0, *(domain.score for domain in domains)]
    likelihoods = [0.15, *(0.85 if domain.domain_id in tested else 0.15 for domain in domains)]
    fail = [weight * probability for weight, probability in zip(priors, likelihoods)]
    passed = [weight * (1.0 - probability) for weight, probability in zip(priors, likelihoods)]
    probability_fail = sum(fail) / sum(priors)
    return max(0.0, _entropy(priors) - probability_fail * _entropy(fail)
               - (1.0 - probability_fail) * _entropy(passed))


def diagnose_board(
    ir: CircuitIR, *, spec: BringupSpec | None = None, spec_document: SpecDocument | None = None,
    observations: Sequence[Observation] = (),
    completed_stages: Sequence[str] = (), registry: RuleProviderRegistry | None = None,
    llm_client: LLMClient | None = None,
) -> BringupState:
    spec_gate_reasons: tuple[str, ...] = ()
    spec_status: Literal["legacy_spec", "draft", "confirmed", "stale"] = "legacy_spec"
    if spec_document is not None:
        spec = spec_document.spec
        spec_valid, spec_gate_reasons = validate_confirmed_spec(spec_document, ir)
        spec_status = "confirmed" if spec_valid else spec_document.status
    else:
        spec_valid = True
    known_components = {component.id for component in ir.components}
    known_nets = {net.name for net in ir.nets}
    known_evidence = set(ir.evidence_ids)
    for observation in observations:
        if observation.snapshot_id != ir.snapshot_id:
            raise ValueError(f"Observation {observation.observation_id} belongs to another snapshot")
        if not known_components.issuperset(observation.component_ids):
            raise ValueError(f"Observation {observation.observation_id} references unknown component IDs")
        if not known_nets.issuperset(observation.net_names):
            raise ValueError(f"Observation {observation.observation_id} references unknown net names")
        if not known_evidence.issuperset(observation.evidence_ids):
            raise ValueError(f"Observation {observation.observation_id} references unknown evidence IDs")
    bound_observations = tuple(
        obs.model_copy(update={"evidence_ids": _grounded(ir, obs.evidence_ids)}) for obs in observations
    )
    plan = build_soldering_plan(ir, spec=spec, completed_stages=completed_stages)
    unknown_stages = set(completed_stages) - set(plan.completed_stages)
    warnings = [f"Unknown completed stage: {item}" for item in sorted(unknown_stages)]
    latest_completed_order = max((step.order for step in plan.steps if step.completed), default=None)
    incomplete_prereqs = tuple(
        step.stage_id for step in plan.steps
        if latest_completed_order is not None and not step.completed and step.order < latest_completed_order
    )
    rules = (registry if registry is not None else default_rule_provider_registry(spec)).rules(ir)
    for rule in rules:
        if not known_components.issuperset(rule.component_ids) or not known_nets.issuperset(rule.net_names):
            raise ValueError(f"Rule {rule.rule_id} targets objects outside the snapshot")
    active = _active_rules(ir, rules, plan, completed_stages, spec)
    measurements = _measurements(ir, active)
    results = _results(measurements, bound_observations)
    invalid_ids = {result.observation_id for result in results.values() if not result.observed}
    warnings.extend(f"Invalid measurement value or unit: {item}"
                    for item in sorted(item for item in invalid_ids if item is not None))
    safety_checks = tuple(rule for rule in active if rule.kind in _POWEROFF)
    pending = sum(results[rule.rule_id].passed is not True for rule in safety_checks)
    safe = bool(safety_checks) and pending == 0 and not unknown_stages and not incomplete_prereqs and spec_valid
    if incomplete_prereqs:
        warnings.append(f"Incomplete prerequisite soldering stages: {', '.join(incomplete_prereqs)}")
        gate_reason = "Complete prerequisite soldering stages and pass their power-off checks before energizing."
    elif unknown_stages:
        gate_reason = "Unknown completed stage IDs must be resolved before energizing."
    elif not safety_checks:
        gate_reason = "No active resistance or continuity check can establish power readiness."
    elif pending:
        gate_reason = f"{pending} of {len(safety_checks)} active power-off checks lack a passing observation."
    else:
        gate_reason = "All active power-off checks have passing observations."

    if not spec_valid:
        gate_reason = "Spec is not confirmed for this circuit snapshot: " + "; ".join(spec_gate_reasons)
    domains = build_fault_domains(ir, active, spec)
    domain_states = _domain_states(domains, measurements, results)
    ranked = [(measurement, _information_gain(measurement, domain_states)) for measurement in measurements
              if any(not results[rule.rule_id].observed for rule in measurement.rules)]
    if not spec_valid:
        ranked = [(measurement, gain) for measurement, gain in ranked if not measurement.option.requires_power]
    ranked.sort(key=lambda pair: (pair[0].option.requires_power and not safe, -round(pair[1], 12),
                                  pair[0].priority, pair[0].option.net_names, pair[0].option.option_id))
    options = tuple(measurement.option for measurement, _ in ranked)
    options_by_id = {measurement.option.option_id: (measurement.option, gain) for measurement, gain in ranked}
    choice = next(((measurement.option, gain) for measurement, gain in ranked
                   if safe or not measurement.option.requires_power), None)
    decision: Decision | None = None
    source: Literal["deterministic", "llm_grounded"] = "deterministic"
    if llm_client is not None and options:
        decision, messages = GroundedDecisionSelector(llm_client).select(
            snapshot_id=ir.snapshot_id,
            options=tuple({**option.model_dump(mode="json", exclude={"snapshot_id"}), "information_gain": gain}
                          for option, gain in options_by_id.values()),
            power_safe_to_energize=safe,
            context={"fault_domains": [{"domain_id": item.domain_id, "status": item.status}
                                       for item in domain_states],
                     "deterministic_option_id": choice[0].option_id if choice is not None else None},
        )
        warnings.extend(messages)
        if decision is not None and decision.kind == "select_measurement" and decision.option_id is not None:
            choice = options_by_id[decision.option_id]
            source = "llm_grounded"
    recommendation = None
    if choice is not None:
        option, gain = choice
        reason = ("Selected from the current measurement options with matching snapshot evidence."
                  if source == "llm_grounded" else "Highest-ranked eligible measurement by expected information gain.")
        recommendation = MeasurementRecommendation(
            option_id=option.option_id, label=option.label, kind=option.kind, requires_power=option.requires_power,
            net_names=option.net_names, testpoint_ids=option.testpoint_ids, unit=option.unit, information_gain=gain,
            reason=reason, source=source,
        )
    report = DiagnosisReport(
        snapshot_id=ir.snapshot_id, fault_domains=domains, rules=active, observations=bound_observations,
        measurement_options=options, warnings=tuple(warnings),
        evidence_ids=_grounded(ir, (item for group in (domains, active, bound_observations, options)
                                    for record in group for item in record.evidence_ids)),
    )
    return BringupState(
        snapshot_id=ir.snapshot_id, board_name=(spec.board_name if spec is not None else "") or ir.board_name,
        power_safe_to_energize=safe, safety_gate_reason=gate_reason,
        spec_confirmed=spec_valid, spec_status=spec_status, spec_gate_reasons=spec_gate_reasons,
        completed_stages=plan.completed_stages,
        soldering_plan=plan, fault_domains=domain_states, rules=active, observations=bound_observations,
        options=options, recommended_option=recommendation, llm_decision=decision, warnings=tuple(warnings),
        report=report,
    )
