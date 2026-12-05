"""Contract tests for LLM grounding, verification gates and registries."""

from __future__ import annotations

import unittest

from pydantic import ValidationError

from boardbringup.dft.ports import (
    PlacementPlan,
    PlacementRequest,
    StrategyMetadata,
    StrategyRegistry,
)
from boardbringup.diagnosis.ports import ConstraintRule, RuleProviderRegistry
from boardbringup.ir.models import CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.llm.ports import Decision, DeterministicAbstainClient, validate_decision
from boardbringup.verification.ports import (
    GateContext,
    GatePipeline,
    GateResult,
)


def _ir() -> CircuitIR:
    return normalize_raw_board(RawBoard(
        board_name="SyntheticBoard",
        source_kind="offline_eprj3",
        completeness="partial",
        unit="mil",
    ))


class DecisionSchemaContractTest(unittest.TestCase):
    def test_decision_schema_is_strict_frozen_and_forbids_extra_fields(self) -> None:
        self.assertIs(Decision.model_config["strict"], True)
        self.assertEqual(Decision.model_config["extra"], "forbid")
        self.assertIs(Decision.model_config["frozen"], True)

        valid = Decision(
            snapshot_id="snapshot-1",
            kind="select_measurement",
            option_id="option-1",
            evidence_ids=("snapshot-1:board",),
        )
        self.assertEqual(valid.option_id, "option-1")

        invalid_payloads = {
            "extra_field": {
                "snapshot_id": "snapshot-1", "kind": "abstain", "unexpected": 1,
            },
            "wrong_snapshot_type": {"snapshot_id": 1, "kind": "abstain"},
            "wrong_evidence_type": {
                "snapshot_id": "snapshot-1", "kind": "abstain", "evidence_ids": "ev-1",
            },
            "unknown_kind": {"snapshot_id": "snapshot-1", "kind": "launch"},
            "wrong_option_type": {
                "snapshot_id": "snapshot-1", "kind": "abstain", "option_id": 3,
            },
        }
        for label, payload in invalid_payloads.items():
            with self.subTest(label=label), self.assertRaises(ValidationError):
                Decision.model_validate(payload)

        with self.assertRaises(ValidationError):
            valid.kind = "abstain"

    def test_validate_decision_accepts_grounded_decisions(self) -> None:
        options = {"option-1"}
        evidence = {"snapshot-1:board", "snapshot-1:pads:P1"}
        grounded = Decision(
            snapshot_id="snapshot-1", kind="select_measurement",
            option_id="option-1", evidence_ids=("snapshot-1:board",),
        )
        self.assertIs(validate_decision(
            grounded, expected_snapshot_id="snapshot-1",
            valid_option_ids=options, valid_evidence_ids=evidence,
        ), grounded)

        observation = Decision(
            snapshot_id="snapshot-1", kind="request_observation",
            option_id=None, evidence_ids=("snapshot-1:pads:P1",),
        )
        self.assertIs(validate_decision(
            observation, expected_snapshot_id="snapshot-1",
            valid_option_ids=options, valid_evidence_ids=evidence,
        ), observation)

        abstain = Decision(snapshot_id="snapshot-1", kind="abstain")
        self.assertIs(validate_decision(
            abstain, expected_snapshot_id="snapshot-1",
            valid_option_ids=options, valid_evidence_ids=evidence,
        ), abstain)

    def test_validate_decision_rejects_ungrounded_or_stale_decisions(self) -> None:
        options = {"option-1"}
        evidence = {"snapshot-1:board", "snapshot-1:pads:P1"}
        cases = {
            "stale_snapshot": (
                Decision(snapshot_id="snapshot-0", kind="abstain"),
                "snapshot does not match",
            ),
            "unknown_option": (
                Decision(snapshot_id="snapshot-1", kind="select_measurement",
                         option_id="option-9", evidence_ids=("snapshot-1:board",)),
                "Unknown decision option",
            ),
            "missing_option": (
                Decision(snapshot_id="snapshot-1", kind="select_measurement",
                         evidence_ids=("snapshot-1:board",)),
                "requires an option ID",
            ),
            "abstain_with_option": (
                Decision(snapshot_id="snapshot-1", kind="abstain", option_id="option-1"),
                "must not select an option",
            ),
            "empty_evidence": (
                Decision(snapshot_id="snapshot-1", kind="request_observation"),
                "require evidence",
            ),
            "duplicate_evidence": (
                Decision(snapshot_id="snapshot-1", kind="request_observation",
                         evidence_ids=("snapshot-1:board", "snapshot-1:board")),
                "must be unique",
            ),
            "unknown_evidence": (
                Decision(snapshot_id="snapshot-1", kind="request_observation",
                         evidence_ids=("snapshot-9:board",)),
                "Unknown decision evidence",
            ),
        }
        for label, (decision, message) in cases.items():
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, message):
                validate_decision(
                    decision, expected_snapshot_id="snapshot-1",
                    valid_option_ids=options, valid_evidence_ids=evidence,
                )

    def test_deterministic_abstain_client_is_snapshot_bound(self) -> None:
        client = DeterministicAbstainClient()
        decision = client.decide({"snapshot_id": "snapshot-1", "context": "synthetic"})
        self.assertEqual(decision.snapshot_id, "snapshot-1")
        self.assertEqual(decision.kind, "abstain")
        self.assertIsNone(decision.option_id)
        self.assertEqual(decision.evidence_ids, ())
        self.assertIs(validate_decision(
            decision, expected_snapshot_id="snapshot-1",
            valid_option_ids=set(), valid_evidence_ids=set(),
        ), decision)

        for prompt in ({}, {"snapshot_id": ""}, {"snapshot_id": 7}, {"board": "x"}):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                client.decide(prompt)


class _StaticGate:
    def __init__(self, gate_id: str, result: GateResult) -> None:
        self._gate_id = gate_id
        self._result = result

    @property
    def gate_id(self) -> str:
        return self._gate_id

    def run(self, context: GateContext) -> GateResult:
        return self._result


class _ExplodingGate:
    gate_id = "exploding"

    def run(self, context: GateContext) -> GateResult:
        raise RuntimeError("gate exploded")


class _NonResultGate:
    gate_id = "non_result"

    def run(self, context: GateContext) -> object:
        return {"status": "pass"}


class _WrongIdGate:
    gate_id = "declared"

    def run(self, context: GateContext) -> GateResult:
        return GateResult(gate_id="other", status="pass")


class _EmptyIdGate:
    gate_id = ""

    def run(self, context: GateContext) -> GateResult:
        return GateResult(gate_id="unused", status="pass")


class VerificationGateContractTest(unittest.TestCase):
    def test_empty_reports_and_empty_pipelines_fail_closed(self) -> None:
        ir = _ir()
        report = GatePipeline().run(GateContext(ir=ir))
        self.assertEqual(report.snapshot_id, ir.snapshot_id)
        self.assertEqual(report.results, ())
        self.assertEqual(report.status, "error")
        self.assertFalse(report.passed)

    def test_passing_and_failing_gates_are_reported_truthfully(self) -> None:
        ir = _ir()
        passing = GatePipeline()
        passing.register(_StaticGate("save", GateResult(gate_id="save", status="pass")))
        report = passing.run(GateContext(ir=ir))
        self.assertEqual(report.status, "pass")
        self.assertTrue(report.passed)
        self.assertEqual(len(report.results), 1)

        failing = GatePipeline()
        failing.register(_StaticGate(
            "drc", GateResult(gate_id="drc", status="fail", message="violations"),
        ))
        failed = failing.run(GateContext(ir=ir))
        self.assertEqual(failed.status, "fail")
        self.assertFalse(failed.passed)

    def test_gate_errors_and_incomplete_results_fail_closed(self) -> None:
        ir = _ir()
        context = GateContext(ir=ir)

        pipeline = GatePipeline()
        pipeline.register(_StaticGate("error", GateResult(gate_id="error", status="error")))
        report = pipeline.run(context)
        self.assertEqual(report.status, "error")
        self.assertFalse(report.passed)

        incomplete = GatePipeline()
        incomplete.register(_StaticGate(
            "incomplete", GateResult(gate_id="incomplete", status="pass", complete=False),
        ))
        incomplete_report = incomplete.run(context)
        self.assertEqual(incomplete_report.status, "error")
        self.assertFalse(incomplete_report.results[0].complete)
        self.assertIn("Incomplete gate result", incomplete_report.results[0].message)

        exploding = GatePipeline()
        exploding.register(_ExplodingGate())
        exploding_report = exploding.run(context)
        self.assertEqual(exploding_report.status, "error")
        self.assertIn("RuntimeError", exploding_report.results[0].message)
        self.assertFalse(exploding_report.results[0].complete)

        bad_result = GatePipeline()
        bad_result.register(_NonResultGate())
        bad_report = bad_result.run(context)
        self.assertEqual(bad_report.status, "error")
        self.assertIn("TypeError", bad_report.results[0].message)

        wrong_id = GatePipeline()
        wrong_id.register(_WrongIdGate())
        wrong_report = wrong_id.run(context)
        self.assertEqual(wrong_report.status, "error")
        self.assertIn("does not match", wrong_report.results[0].message)

    def test_gate_registration_rejects_empty_and_duplicate_ids(self) -> None:
        pipeline = GatePipeline()
        with self.assertRaises(ValueError):
            pipeline.register(_EmptyIdGate())
        gate = _StaticGate("unique", GateResult(gate_id="unique", status="pass"))
        pipeline.register(gate)
        with self.assertRaisesRegex(ValueError, "Duplicate verification gate"):
            pipeline.register(gate)


class _StaticStrategy:
    def __init__(self, metadata: StrategyMetadata) -> None:
        self._metadata = metadata

    @property
    def metadata(self) -> StrategyMetadata:
        return self._metadata

    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan:
        return PlacementPlan(snapshot_id=ir.snapshot_id)


class StrategyRegistryContractTest(unittest.TestCase):
    def _registry(self) -> StrategyRegistry:
        registry = StrategyRegistry()
        for metadata in (
            StrategyMetadata(strategy_id="L0_reuse", level="L0", enabled=True),
            StrategyMetadata(strategy_id="L4_branch", level="L4", enabled=True),
            StrategyMetadata(strategy_id="L2_via", level="L2", enabled=False),
            StrategyMetadata(
                strategy_id="L3_pour", level="L3", enabled=True,
                requires_pour_rebuild=True,
            ),
            StrategyMetadata(
                strategy_id="EXT_bottom", level="L_EXT", enabled=True, side="bottom",
            ),
        ):
            registry.register(_StaticStrategy(metadata))
        return registry

    def test_strategy_registry_lists_only_enabled_matching_slots(self) -> None:
        registry = self._registry()
        default_ids = [strategy.metadata.strategy_id for strategy in registry.list_enabled()]
        self.assertEqual(default_ids, ["L0_reuse", "L4_branch"])

        pour_ids = [
            strategy.metadata.strategy_id
            for strategy in registry.list_enabled(levels=("L3",), allow_pour_rebuild=True)
        ]
        self.assertEqual(pour_ids, ["L3_pour"])

        bottom_ids = [
            strategy.metadata.strategy_id
            for strategy in registry.list_enabled(levels=("L_EXT",), side="bottom")
        ]
        self.assertEqual(bottom_ids, ["EXT_bottom"])

        every_level = ("L0", "L1", "L2", "L3", "L4", "L_EXT")
        with_pour = [
            strategy.metadata.strategy_id
            for strategy in registry.list_enabled(
                levels=every_level, side="either", allow_pour_rebuild=True,
            )
        ]
        self.assertEqual(
            with_pour, ["EXT_bottom", "L0_reuse", "L3_pour", "L4_branch"],
        )
        self.assertNotIn("L2_via", with_pour)
        self.assertIs(registry.get("L0_reuse").metadata.enabled, True)

    def test_strategy_registration_rejects_duplicates(self) -> None:
        registry = StrategyRegistry()
        strategy = _StaticStrategy(StrategyMetadata(strategy_id="L0_reuse", level="L0"))
        registry.register(strategy)
        with self.assertRaisesRegex(ValueError, "Duplicate strategy"):
            registry.register(strategy)


class _StaticProvider:
    def __init__(self, provider_id: str, rules: tuple[ConstraintRule, ...]) -> None:
        self._provider_id = provider_id
        self._rules = rules

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def rules(self, ir: CircuitIR) -> tuple[ConstraintRule, ...]:
        return self._rules


def _rule(ir: CircuitIR, rule_id: str, *, evidence: tuple[str, ...] | None = None) -> ConstraintRule:
    return ConstraintRule(
        rule_id=rule_id,
        snapshot_id=ir.snapshot_id,
        template_id="ldo",
        kind="range",
        evidence_ids=evidence if evidence is not None else (f"{ir.snapshot_id}:board",),
    )


class RuleProviderRegistryContractTest(unittest.TestCase):
    def test_rules_are_collected_and_sorted_across_providers(self) -> None:
        ir = _ir()
        registry = RuleProviderRegistry()
        provider_b = _StaticProvider("provider-b", (_rule(ir, "rule-2"), _rule(ir, "rule-3")))
        provider_a = _StaticProvider("provider-a", (_rule(ir, "rule-1"),))
        registry.register(provider_b)
        registry.register(provider_a)

        collected = registry.rules(ir)
        self.assertEqual([rule.rule_id for rule in collected], ["rule-1", "rule-2", "rule-3"])
        self.assertIs(registry.get("provider-a"), provider_a)

    def test_registration_rejects_empty_and_duplicate_providers(self) -> None:
        ir = _ir()
        registry = RuleProviderRegistry()
        with self.assertRaises(ValueError):
            registry.register(_StaticProvider("", ()))
        provider = _StaticProvider("provider-a", (_rule(ir, "rule-1"),))
        registry.register(provider)
        with self.assertRaisesRegex(ValueError, "Duplicate rule provider"):
            registry.register(provider)

    def test_rule_collection_rejects_unbound_or_ambiguous_rules(self) -> None:
        ir = _ir()
        wrong_snapshot = RuleProviderRegistry()
        wrong_snapshot.register(_StaticProvider("provider-a", (ConstraintRule(
            rule_id="rule-1", snapshot_id="other-snapshot", template_id="ldo",
            kind="range", evidence_ids=(f"{ir.snapshot_id}:board",),
        ),)))
        with self.assertRaisesRegex(ValueError, "another snapshot"):
            wrong_snapshot.rules(ir)

        unknown_evidence = RuleProviderRegistry()
        unknown_evidence.register(_StaticProvider(
            "provider-a", (_rule(ir, "rule-1", evidence=("missing:evidence",)),),
        ))
        with self.assertRaisesRegex(ValueError, "unknown evidence"):
            unknown_evidence.rules(ir)

        duplicate_rule = RuleProviderRegistry()
        duplicate_rule.register(_StaticProvider("provider-a", (_rule(ir, "rule-1"),)))
        duplicate_rule.register(_StaticProvider("provider-b", (_rule(ir, "rule-1"),)))
        with self.assertRaisesRegex(ValueError, "Duplicate constraint rule"):
            duplicate_rule.rules(ir)


if __name__ == "__main__":
    unittest.main()
