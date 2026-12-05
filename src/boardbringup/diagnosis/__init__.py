"""Diagnostic data and table-driven rule provider ports."""

from __future__ import annotations


from .engine import BringupState, FaultDomainState, MeasurementRecommendation, diagnose_board
from .ports import (
    ConstraintRule,
    DiagnosisReport,
    DiagnosisRuleProvider,
    FaultDomain,
    MeasurementOption,
    Observation,
    RuleProviderRegistry,
)
from .soldering import SolderingPlan, SolderStep, build_soldering_plan
from .spec import BringupSpec, ComponentSpec, RailSpec, StageSpec, load_bringup_spec, load_observations
from .templates import (
    DcdcRuleProvider,
    DividerRuleProvider,
    EnableResetRuleProvider,
    LdoRuleProvider,
    LoadSwitchRuleProvider,
    build_fault_domains,
    default_rule_provider_registry,
)

__all__ = [
    "BringupSpec", "BringupState", "ComponentSpec", "ConstraintRule", "DcdcRuleProvider",
    "DiagnosisReport", "DiagnosisRuleProvider", "DividerRuleProvider", "EnableResetRuleProvider",
    "FaultDomain", "FaultDomainState", "LdoRuleProvider", "LoadSwitchRuleProvider", "MeasurementOption",
    "MeasurementRecommendation", "Observation", "RailSpec", "RuleProviderRegistry", "SolderStep",
    "SolderingPlan", "StageSpec", "build_fault_domains", "build_soldering_plan",
    "default_rule_provider_registry", "diagnose_board", "load_bringup_spec", "load_observations",
]
