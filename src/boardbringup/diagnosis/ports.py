"""Snapshot-bound diagnostic observations and extensible constraint providers."""

from __future__ import annotations

from typing import Protocol

from pydantic import Field, model_validator

from boardbringup.ir.models import CircuitIR, FrozenModel


class FaultDomain(FrozenModel):
    domain_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    label: str
    component_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()


class ConstraintRule(FrozenModel):
    """Declarative constraint parameters; kind is resolved by trusted rule code."""

    rule_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    template_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    component_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    fault_domain_ids: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    expected: float | bool | str | None = None
    unit: str | None = None
    evidence_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_ordered_limits(self) -> ConstraintRule:
        if self.minimum is not None and self.maximum is not None:
            if self.minimum > self.maximum:
                raise ValueError("Constraint minimum must not exceed maximum")
        return self


class Observation(FrozenModel):
    observation_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    option_id: str | None = None
    kind: str = Field(min_length=1)
    value: float | bool | str | None = None
    unit: str | None = None
    component_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()


class MeasurementOption(FrozenModel):
    option_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    label: str
    kind: str = Field(min_length=1)
    testpoint_ids: tuple[str, ...] = ()
    component_ids: tuple[str, ...] = ()
    net_names: tuple[str, ...] = ()
    unit: str | None = None
    requires_power: bool = False
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class DiagnosisReport(FrozenModel):
    snapshot_id: str = Field(min_length=1)
    fault_domains: tuple[FaultDomain, ...] = ()
    rules: tuple[ConstraintRule, ...] = ()
    observations: tuple[Observation, ...] = ()
    measurement_options: tuple[MeasurementOption, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_bound_records(self) -> DiagnosisReport:
        for collection in (
            self.fault_domains, self.rules, self.observations, self.measurement_options,
        ):
            if any(record.snapshot_id != self.snapshot_id for record in collection):
                raise ValueError("Diagnostic record belongs to another snapshot")
        return self


class DiagnosisRuleProvider(Protocol):
    @property
    def provider_id(self) -> str: ...
    def rules(self, ir: CircuitIR) -> tuple[ConstraintRule, ...]: ...


class RuleProviderRegistry:
    """Collect deterministic rules without hiding provider or binding errors."""

    def __init__(self) -> None:
        self._providers: dict[str, DiagnosisRuleProvider] = {}

    def register(self, provider: DiagnosisRuleProvider) -> None:
        provider_id = provider.provider_id
        if not provider_id:
            raise ValueError("Provider ID must not be empty")
        if provider_id in self._providers:
            raise ValueError(f"Duplicate rule provider: {provider_id}")
        self._providers[provider_id] = provider

    def get(self, provider_id: str) -> DiagnosisRuleProvider:
        return self._providers[provider_id]

    def rules(self, ir: CircuitIR) -> tuple[ConstraintRule, ...]:
        collected: dict[str, ConstraintRule] = {}
        for provider_id in sorted(self._providers):
            for rule in self._providers[provider_id].rules(ir):
                if rule.snapshot_id != ir.snapshot_id:
                    raise ValueError(f"Rule {rule.rule_id} belongs to another snapshot")
                if not set(rule.evidence_ids).issubset(ir.evidence_ids):
                    raise ValueError(f"Rule {rule.rule_id} references unknown evidence")
                if rule.rule_id in collected:
                    raise ValueError(f"Duplicate constraint rule: {rule.rule_id}")
                collected[rule.rule_id] = rule
        return tuple(collected[rule_id] for rule_id in sorted(collected))
