"""Unit tests for Phase 3 diagnosis, soldering and LLM grounding behavior."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from boardbringup.diagnosis.engine import BringupState, diagnose_board
from boardbringup.diagnosis.ports import Observation
from boardbringup.diagnosis.soldering import build_soldering_plan
from boardbringup.diagnosis.spec import (
    BringupSpec,
    ComponentSpec,
    RailSpec,
    StageSpec,
    load_observations,
)
from boardbringup.diagnosis.templates import default_rule_provider_registry
from boardbringup.ir.models import (
    CircuitIR,
    RawBoard,
    RawComponent,
    RawNet,
    RawPad,
    RawTestPoint,
)
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.llm.client import OpenAICompatibleLLMClient
from boardbringup.llm.ports import Decision

_NOMINAL: dict[str, float] = {
    "VIN_5V": 5.0,
    "3V3_LDO": 3.3,
    "V_1V8": 1.8,
    "LOAD_5V": 5.0,
    "FB_1V8": 1.65,
    "EN_LOAD": 3.3,
    "EN_RESET": 3.3,
}


def _pad(pad_id: str, component_id: str, net: str, x: float, y: float) -> RawPad:
    return RawPad(
        id=pad_id,
        component_id=component_id,
        number=pad_id.rsplit("_", 1)[-1],
        net=net,
        layer="TopLayer",
        x=x,
        y=y,
        width=10.0,
        height=10.0,
        pad_type="SMD",
    )


def _synthetic_board() -> RawBoard:
    pads = (
        _pad("U1_1", "U1", "VIN_5V", 100.0, 100.0),
        _pad("U1_2", "U1", "GND", 100.0, 110.0),
        _pad("U1_3", "U1", "3V3_LDO", 100.0, 120.0),
        _pad("U2_1", "U2", "VIN_5V", 200.0, 100.0),
        _pad("U2_2", "U2", "GND", 200.0, 110.0),
        _pad("U2_3", "U2", "BUCK_SW", 200.0, 120.0),
        _pad("U2_4", "U2", "V_1V8", 200.0, 130.0),
        _pad("U2_5", "U2", "FB_1V8", 200.0, 140.0),
        _pad("R_DIV_1", "R_DIV", "3V3_LDO", 300.0, 100.0),
        _pad("R_DIV_2", "R_DIV", "FB_1V8", 300.0, 110.0),
        _pad("R_DIV_3", "R_DIV", "GND", 300.0, 120.0),
        _pad("U3_1", "U3", "VIN_5V", 400.0, 100.0),
        _pad("U3_2", "U3", "GND", 400.0, 110.0),
        _pad("U3_3", "U3", "LOAD_5V", 400.0, 120.0),
        _pad("U3_4", "U3", "EN_LOAD", 400.0, 130.0),
        _pad("U4_1", "U4", "EN_RESET", 500.0, 100.0),
        _pad("U4_2", "U4", "GND", 500.0, 110.0),
    )
    net_pads: dict[str, list[str]] = {}
    for pad in pads:
        if pad.net is not None:
            net_pads.setdefault(pad.net, []).append(pad.id)
    nets = tuple(
        RawNet(name=name, id=f"net-{name}", pad_ids=tuple(net_pads[name]))
        for name in (
            "GND",
            "VIN_5V",
            "3V3_LDO",
            "BUCK_SW",
            "V_1V8",
            "FB_1V8",
            "LOAD_5V",
            "EN_LOAD",
            "EN_RESET",
        )
    )
    components = (
        RawComponent(
            id="U1", reference="U1", value="AMS1117-3.3", role="LDO",
            pad_ids=("U1_1", "U1_2", "U1_3"),
        ),
        RawComponent(
            id="U2", reference="U2", value="MP1584", role="DCDC",
            pad_ids=("U2_1", "U2_2", "U2_3", "U2_4", "U2_5"),
        ),
        RawComponent(
            id="R_DIV", reference="R_DIV", value="DIVIDER", role="DIVIDER",
            pad_ids=("R_DIV_1", "R_DIV_2", "R_DIV_3"),
        ),
        RawComponent(
            id="U3", reference="U3", value="TPS22918", role="LOADSWITCH",
            pad_ids=("U3_1", "U3_2", "U3_3", "U3_4"),
        ),
        RawComponent(
            id="U4", reference="U4", value="RESETIC", role="ENABLERESET",
            pad_ids=("U4_1", "U4_2"),
        ),
    )
    testpoints = (
        RawTestPoint(id="TP_VIN", pad_id="U1_1", net="VIN_5V", layer="TopLayer", x=100.0, y=100.0),
        RawTestPoint(id="TP_3V3", pad_id="U1_3", net="3V3_LDO", layer="TopLayer", x=100.0, y=120.0),
        RawTestPoint(id="TP_1V8", pad_id="U2_4", net="V_1V8", layer="TopLayer", x=200.0, y=130.0),
        RawTestPoint(id="TP_LOAD", pad_id="U3_3", net="LOAD_5V", layer="TopLayer", x=400.0, y=120.0),
        RawTestPoint(id="TP_EN", pad_id="U3_4", net="EN_LOAD", layer="TopLayer", x=400.0, y=130.0),
        RawTestPoint(id="TP_FB", pad_id="R_DIV_2", net="FB_1V8", layer="TopLayer", x=300.0, y=110.0),
    )
    return RawBoard(
        board_name="Phase3DiagnosisBoard",
        source_kind="offline_eprj3",
        completeness="full",
        unit="mil",
        components=components,
        nets=nets,
        pads=pads,
        testpoints=testpoints,
    )


def _synthetic_ir() -> CircuitIR:
    return normalize_raw_board(_synthetic_board())


def _bringup_spec() -> BringupSpec:
    return BringupSpec(
        board_name="Phase3DiagnosisBoard",
        stages=(
            StageSpec(
                stage_id="power_input", label="Power input", order=0,
                net_names=("VIN_5V",), safety_note="Check VIN before energizing.",
            ),
            StageSpec(
                stage_id="regulators", label="Regulators", order=1,
                component_refs=("U1", "U2"), net_names=("3V3_LDO", "V_1V8"),
            ),
            StageSpec(
                stage_id="control_feedback", label="Control and feedback", order=2,
                component_refs=("R_DIV", "U4"), net_names=("FB_1V8", "EN_RESET"),
            ),
            StageSpec(
                stage_id="load_and_io", label="Load and I/O", order=3,
                component_refs=("U3",), net_names=("LOAD_5V", "EN_LOAD"),
            ),
        ),
        rails=(
            RailSpec(net_name="VIN_5V", nominal_voltage_v=5.0, stage_id="power_input", role="input"),
            RailSpec(net_name="3V3_LDO", nominal_voltage_v=3.3, stage_id="regulators", role="power"),
            RailSpec(net_name="V_1V8", nominal_voltage_v=1.8, stage_id="regulators", role="power"),
            RailSpec(net_name="LOAD_5V", nominal_voltage_v=5.0, stage_id="load_and_io", role="power"),
        ),
        components=(
            ComponentSpec(
                ref="U1", template="ldo", stage_id="regulators",
                input_net="VIN_5V", output_net="3V3_LDO", ground_net="GND",
                expected_voltage_v=3.3, min_input_v=4.5, voltage_tolerance_pct=5.0,
            ),
            ComponentSpec(
                ref="U2", template="dcdc", stage_id="regulators",
                input_net="VIN_5V", output_net="V_1V8", ground_net="GND",
                expected_voltage_v=1.8, min_input_v=4.5, voltage_tolerance_pct=5.0,
            ),
            ComponentSpec(
                ref="R_DIV", template="divider", stage_id="control_feedback",
                input_net="3V3_LDO", output_net="FB_1V8", ground_net="GND",
                expected_voltage_v=1.65, divider_ratio=0.5, voltage_tolerance_pct=5.0,
            ),
            ComponentSpec(
                ref="U3", template="load_switch", stage_id="load_and_io",
                input_net="VIN_5V", output_net="LOAD_5V", ground_net="GND",
                enable_net="EN_LOAD", expected_voltage_v=5.0,
                enable_threshold_v=2.0, voltage_tolerance_pct=5.0,
            ),
            ComponentSpec(
                ref="U4", template="enable_reset", stage_id="control_feedback",
                enable_net="EN_RESET", ground_net="GND", enable_threshold_v=2.0,
            ),
        ),
    )


def _passing_observations(
    ir: CircuitIR, spec: BringupSpec, overrides: dict[str, float] | None = None,
) -> tuple[Observation, ...]:
    """Build one passing observation per measurement, with optional net overrides."""

    selected = overrides or {}
    baseline = diagnose_board(ir, spec=spec)
    observations: list[Observation] = []
    for option in baseline.options:
        net = option.net_names[0] if option.net_names else ""
        if option.kind == "resistance":
            value = selected.get(f"resistance:{net}", 1200.0)
        elif option.kind == "ratio":
            value = 0.5
        elif option.kind == "enable":
            value = selected.get(net, 3.3)
        elif option.kind == "voltage":
            value = selected.get(net, _NOMINAL[net])
        else:  # pragma: no cover - the synthetic spec only emits these four kinds
            raise AssertionError(f"Unexpected measurement kind: {option.kind}")
        observations.append(Observation(
            observation_id=f"obs:{option.option_id}",
            snapshot_id=ir.snapshot_id,
            option_id=option.option_id,
            kind=option.kind,
            value=value,
            unit=option.unit,
            net_names=option.net_names,
        ))
    return tuple(observations)


def _state_by_domain(state: BringupState, domain_id: str):
    return next(item for item in state.fault_domains if item.domain_id == domain_id)


class _StaticClient:
    """LLM stub returning one fixed decision."""

    def __init__(self, decision: Decision) -> None:
        self._decision = decision

    def decide(self, prompt_context: dict[str, object]) -> Decision:
        del prompt_context
        return self._decision


class _FailingClient:
    """LLM stub raising an unexpected transport failure."""

    def decide(self, prompt_context: dict[str, object]) -> Decision:
        del prompt_context
        raise RuntimeError("simulated LLM transport failure")


class RuleProviderRegistryTest(unittest.TestCase):
    def test_all_five_templates_emit_evidence_bound_rules(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()

        rules = default_rule_provider_registry(spec).rules(ir)

        templates = {rule.template_id for rule in rules}
        self.assertTrue(
            {"ldo", "dcdc", "divider", "load_switch", "enable_reset"}.issubset(templates),
            f"Missing template providers: {templates}",
        )
        available = set(ir.evidence_ids)
        for rule in rules:
            with self.subTest(rule_id=rule.rule_id):
                self.assertEqual(rule.snapshot_id, ir.snapshot_id)
                self.assertTrue(rule.evidence_ids)
                self.assertTrue(
                    set(rule.evidence_ids) < available,
                    f"Rule {rule.rule_id} evidence is not a strict subset of the snapshot",
                )


class PowerSafetyGateTest(unittest.TestCase):
    def test_unobserved_board_locks_power_gate_and_chooses_power_off(self) -> None:
        ir = _synthetic_ir()
        state = diagnose_board(ir, spec=_bringup_spec())

        self.assertFalse(state.power_safe_to_energize)
        self.assertIn("lack a passing observation", state.safety_gate_reason)
        self.assertIsNotNone(state.recommended_option)
        recommended = state.recommended_option
        assert recommended is not None
        self.assertFalse(recommended.requires_power)

    def test_failed_resistance_keeps_gate_locked_and_marks_domain_suspect(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec, {"resistance:3V3_LDO": 0.4})

        state = diagnose_board(ir, spec=spec, observations=observations)

        self.assertFalse(state.power_safe_to_energize)
        self.assertIn("lack a passing observation", state.safety_gate_reason)
        domain = _state_by_domain(state, "component:U1")
        self.assertIn(domain.status, {"suspect", "confirmed"})
        self.assertTrue(domain.violated_rule_ids)
        self.assertLess(domain.score, 1.0)

    def test_all_power_off_checks_passing_unlocks_gate(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec)

        state = diagnose_board(ir, spec=spec, observations=observations)

        self.assertTrue(state.power_safe_to_energize)
        self.assertEqual(
            state.safety_gate_reason,
            "All active power-off checks have passing observations.",
        )
        power_off_rules = {rule.rule_id for rule in state.rules if rule.kind in {"resistance", "continuity"}}
        self.assertTrue(power_off_rules)
        missing = {
            rule.rule_id for rule in state.report.rules
            if rule.kind in {"resistance", "continuity"}
        } - power_off_rules
        self.assertEqual(missing, set())


class ObservationBindingTest(unittest.TestCase):
    def test_file_level_snapshot_mismatch_rejects_rows_without_snapshot_id(self) -> None:
        ir = _synthetic_ir()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observations.yaml"
            path.write_text(
                "snapshot_id: snapshot-foreign\n"
                "observations:\n"
                "  - observation_id: obs-foreign\n"
                "    option_id: option:test\n"
                "    kind: voltage\n"
                "    value: 3.3\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_observations(path, expected_snapshot_id=ir.snapshot_id)

    def test_diagnose_rejects_observations_bound_to_unknown_snapshot_objects(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        template = _passing_observations(ir, spec)[0]
        cases = {
            "component": template.model_copy(update={"component_ids": ("U_MISSING",)}),
            "net": template.model_copy(update={"net_names": ("NET_MISSING",)}),
            "evidence": template.model_copy(update={"evidence_ids": ("evidence-missing",)}),
        }
        for label, observation in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                diagnose_board(ir, spec=spec, observations=(observation,))


class FaultConvergenceTest(unittest.TestCase):
    def test_ldo_output_fault_outranks_ruled_out_input_domain(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec, {"3V3_LDO": 0.05})

        state = diagnose_board(ir, spec=spec, observations=observations)

        ldo = _state_by_domain(state, "component:U1")
        input_rail = _state_by_domain(state, "rail:VIN_5V")
        self.assertIn(ldo.status, {"suspect", "confirmed"})
        self.assertEqual(input_rail.status, "ruled_out")
        self.assertGreater(ldo.score, input_rail.score)

    def test_divider_violation_surfaces_control_feedback_domain(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec, {"FB_1V8": 0.6})

        state = diagnose_board(ir, spec=spec, observations=observations)

        domain = _state_by_domain(state, "component:R_DIV")
        self.assertIn(domain.status, {"suspect", "confirmed"})
        self.assertTrue(domain.violated_rule_ids)
        self.assertTrue(any("feedback" in rule_id for rule_id in domain.violated_rule_ids))

    def test_enable_reset_violation_surfaces_enable_domain(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec, {"EN_RESET": 0.1})

        state = diagnose_board(ir, spec=spec, observations=observations)

        domain = _state_by_domain(state, "component:U4")
        self.assertIn(domain.status, {"suspect", "confirmed"})
        self.assertTrue(domain.violated_rule_ids)
        self.assertTrue(any("enable" in rule_id for rule_id in domain.violated_rule_ids))

    def test_all_rules_passing_rules_out_every_candidate_domain(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        observations = _passing_observations(ir, spec)

        state = diagnose_board(ir, spec=spec, observations=observations)

        self.assertTrue(state.fault_domains)
        for domain in state.fault_domains:
            with self.subTest(domain_id=domain.domain_id):
                self.assertEqual(domain.status, "ruled_out")
                self.assertEqual(domain.matched_rule_ids, tuple(sorted(domain.matched_rule_ids)))
                self.assertEqual(domain.violated_rule_ids, ())


class PhasedSolderingTest(unittest.TestCase):
    def test_completed_stage_advances_plan_and_filters_diagnosis_targets(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()

        plan = build_soldering_plan(ir, spec=spec, completed_stages=("power_input",))

        self.assertEqual(plan.completed_stages, ("power_input",))
        self.assertEqual(plan.active_stage_id, "regulators")

        state = diagnose_board(ir, spec=spec, completed_stages=("power_input",))

        self.assertEqual(state.completed_stages, ("power_input",))
        self.assertEqual(state.soldering_plan.active_stage_id, "regulators")
        self.assertTrue(state.rules)
        self.assertFalse(any("U3" in rule.component_ids for rule in state.rules))
        self.assertFalse(any("LOAD_5V" in rule.net_names for rule in state.rules))
        self.assertFalse(any("U3" in option.component_ids for option in state.options))
        self.assertFalse(any("LOAD_5V" in option.net_names for option in state.options))

    def test_skipping_prerequisite_stage_keeps_gate_locked_even_when_checks_pass(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()

        state = diagnose_board(
            ir, spec=spec, observations=_passing_observations(ir, spec),
            completed_stages=("regulators",),
        )

        self.assertFalse(state.power_safe_to_energize)
        self.assertIn("Complete prerequisite soldering stages", state.safety_gate_reason)
        self.assertTrue(any("power_input" in warning for warning in state.warnings))
        self.assertTrue(state.rules)
        self.assertTrue(all(domain.status == "ruled_out" for domain in state.fault_domains))


class GroundedLLMTest(unittest.TestCase):
    def test_abstain_keeps_deterministic_recommendation(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        baseline = diagnose_board(ir, spec=spec)
        self.assertIsNotNone(baseline.recommended_option)
        baseline_recommendation = baseline.recommended_option
        assert baseline_recommendation is not None

        client = _StaticClient(Decision(snapshot_id=ir.snapshot_id, kind="abstain"))
        state = diagnose_board(ir, spec=spec, llm_client=client)

        self.assertIsNotNone(state.llm_decision)
        self.assertEqual(state.llm_decision.kind, "abstain")  # type: ignore[union-attr]
        self.assertIsNotNone(state.recommended_option)
        recommendation = state.recommended_option
        assert recommendation is not None
        self.assertEqual(recommendation.option_id, baseline_recommendation.option_id)
        self.assertEqual(recommendation.source, "deterministic")
        # Abstention is a valid grounded outcome; only invalid/unsafe decisions warn.
        self.assertEqual(state.warnings, ())

    def test_invalid_llm_decisions_fall_back_with_warning(self) -> None:
        ir = _synthetic_ir()
        spec = _bringup_spec()
        baseline = diagnose_board(ir, spec=spec)
        self.assertIsNotNone(baseline.recommended_option)
        baseline_recommendation = baseline.recommended_option
        assert baseline_recommendation is not None
        power_off = next(option for option in baseline.options if not option.requires_power)
        powered = next(option for option in baseline.options if option.requires_power)

        clients: dict[str, _StaticClient | _FailingClient] = {
            "stale_snapshot": _StaticClient(Decision(snapshot_id="other-snapshot", kind="abstain")),
            "fabricated_option": _StaticClient(Decision(
                snapshot_id=ir.snapshot_id, kind="select_measurement",
                option_id="option:not-in-menu", evidence_ids=power_off.evidence_ids,
            )),
            "fabricated_evidence": _StaticClient(Decision(
                snapshot_id=ir.snapshot_id, kind="select_measurement",
                option_id=power_off.option_id, evidence_ids=("snapshot:unknown-evidence",),
            )),
            "client_runtime_error": _FailingClient(),
            "powered_measurement_while_locked": _StaticClient(Decision(
                snapshot_id=ir.snapshot_id, kind="select_measurement",
                option_id=powered.option_id, evidence_ids=powered.evidence_ids,
            )),
        }

        for label, client in clients.items():
            with self.subTest(label=label):
                state = diagnose_board(ir, spec=spec, llm_client=client)
                self.assertIsNotNone(state.recommended_option)
                recommendation = state.recommended_option
                assert recommendation is not None
                self.assertEqual(recommendation.option_id, baseline_recommendation.option_id)
                self.assertEqual(recommendation.source, "deterministic")
                self.assertTrue(any("LLM" in warning for warning in state.warnings))
                self.assertIsNone(state.llm_decision)

    def test_openai_client_does_no_io_at_construction_and_abstains_offline(self) -> None:
        client = OpenAICompatibleLLMClient(
            base_url="http://127.0.0.1:9/v1", api_key="k", model="m", timeout=2.0,
        )

        decision = client.decide({"snapshot_id": "snapshot-unreachable"})

        self.assertIsInstance(decision, Decision)
        self.assertEqual(decision.kind, "abstain")
        self.assertEqual(decision.snapshot_id, "snapshot-unreachable")
        self.assertIsNone(decision.option_id)
        self.assertEqual(decision.evidence_ids, ())


if __name__ == "__main__":
    unittest.main()
