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
from .spec_document import (CoverageEntry, FieldEvidence, SpecConfirmation, SpecDocument,
                            UnresolvedItem, apply_spec_edits, compute_spec_content_hash,
                            confirm_spec_document, validate_confirmed_spec)
from .inference import infer_spec_draft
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
    "BringupSpec", "CoverageEntry", "FieldEvidence", "SpecConfirmation", "SpecDocument", "UnresolvedItem", "BringupState", "ComponentSpec", "ConstraintRule", "DcdcRuleProvider",
    "DiagnosisReport", "DiagnosisRuleProvider", "DividerRuleProvider", "EnableResetRuleProvider",
    "FaultDomain", "FaultDomainState", "LdoRuleProvider", "LoadSwitchRuleProvider", "MeasurementOption",
    "MeasurementRecommendation", "Observation", "RailSpec", "RuleProviderRegistry", "SolderStep",
    "SolderingPlan", "StageSpec", "build_fault_domains", "build_soldering_plan",
    "apply_spec_edits", "compute_spec_content_hash", "confirm_spec_document", "infer_spec_draft",
    "validate_confirmed_spec", "default_rule_provider_registry", "diagnose_board", "load_bringup_spec", "load_observations",
]
