"""Batch D: spec draft inference, confirmation gates, coverage and JS parity."""

from __future__ import annotations

import unittest
from pathlib import Path

from boardbringup.application.services import BoardBringupService
from boardbringup.diagnosis.engine import diagnose_board
from boardbringup.diagnosis.inference import infer_spec_draft
from boardbringup.diagnosis.ports import Observation
from boardbringup.diagnosis.spec import BringupSpec, RailSpec
from boardbringup.diagnosis.spec_document import (
    SpecDocument,
    apply_spec_edits,
    confirm_spec_document,
    validate_confirmed_spec,
)
from boardbringup.eda.lceda_cli import LcedaCliBackend
from boardbringup.eda.offline import read_project
from boardbringup.ir.models import BoardSelector, CircuitIR, RawBoard, RawNet, RawPad
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.workbench import export_workbench_html

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BOARD_DIRECTORY = _REPO_ROOT / "examples" / "boards"


def _read_board(board_name: str) -> CircuitIR:
    manifest = _BOARD_DIRECTORY / board_name / f"{board_name}.eprj3"
    return normalize_raw_board(read_project(manifest, BoardSelector()))


def _synthetic_ir(*, board_name: str, net_names: tuple[str, ...]) -> CircuitIR:
    pads = tuple(
        RawPad(
            id=f"P{index}", number=str(index), net=name, layer="TopLayer",
            x=float(index) * 10.0, y=10.0, width=10.0, height=10.0, pad_type="SMD",
        )
        for index, name in enumerate(net_names, start=1)
    )
    nets = tuple(
        RawNet(name=name, id=f"net-{name}", pad_ids=(f"P{index}",))
        for index, name in enumerate(net_names, start=1)
    )
    return normalize_raw_board(RawBoard(
        board_name=board_name, source_kind="offline_eprj3", completeness="partial",
        unit="mil", nets=nets, pads=pads,
    ))


def _single_ground_ir() -> CircuitIR:
    return _synthetic_ir(board_name="SyntheticSingleGround", net_names=("GND", "VIN_5V", "3V3_LDO"))


def _multi_ground_ir() -> CircuitIR:
    return _synthetic_ir(
        board_name="SyntheticMultiGround", net_names=("GND", "AGND", "VIN_5V", "3V3_LDO"),
    )


def _abbreviated_rail_ir() -> CircuitIR:
    return _synthetic_ir(
        board_name="SyntheticAbbreviatedRails",
        net_names=("GND", "VBUS", "VIN", "VOUT", "VCC", "EN_3V3", "FB_1V8"),
    )


def _confirm(document: SpecDocument, ir: CircuitIR) -> SpecDocument:
    return confirm_spec_document(
        document, expected_revision=document.revision, expected_snapshot_id=ir.snapshot_id,
        acknowledge_defaults=True,
    )


def _confirmed_document(ir: CircuitIR, *, rail_ground: str | None = None) -> SpecDocument:
    draft = infer_spec_draft(ir)
    spec = draft.spec
    if rail_ground is not None:
        spec = spec.model_copy(update={
            "rails": tuple(
                rail.model_copy(update={"ground_net": rail_ground}) for rail in spec.rails
            ),
        })
    return _confirm(apply_spec_edits(draft, spec=spec), ir)


def _rails(document: SpecDocument) -> dict[str, RailSpec]:
    return {rail.net_name: rail for rail in document.spec.rails}


def _power_off_observations(ir: CircuitIR, document: SpecDocument) -> tuple[Observation, ...]:
    """Record one passing power-off reading for every currently offered option."""
    baseline = diagnose_board(ir, spec_document=document)
    observations: list[Observation] = []
    for option in baseline.options:
        if option.requires_power:
            continue
        value: float | bool
        if option.kind == "resistance":
            value = 1200.0
        elif option.kind == "continuity":
            value = True
        else:
            raise AssertionError(f"Unexpected power-off measurement kind: {option.kind}")
        observations.append(Observation(
            observation_id=f"observation:{option.option_id}", snapshot_id=ir.snapshot_id,
            option_id=option.option_id, kind=option.kind, value=value, unit=option.unit,
            net_names=option.net_names,
        ))
    return tuple(observations)


class RealBoardDraftInferenceTest(unittest.TestCase):
    """BoardA_L3 / BoardB_L4 snapshots infer the same rails every time."""

    def test_board_a_detects_rails_single_ground_and_stage_order(self) -> None:
        ir = _read_board("BoardA_L3")
        self.assertLessEqual({"EN_LDO", "FB_DIV"}, {net.name for net in ir.nets})

        document = infer_spec_draft(ir)

        self.assertEqual(document.status, "draft")
        self.assertEqual(document.snapshot_id, ir.snapshot_id)
        rails = _rails(document)
        self.assertEqual(set(rails), {"VIN_5V", "3V3_LDO"})
        self.assertNotIn("EN_LDO", rails)
        self.assertNotIn("FB_DIV", rails)
        self.assertEqual(rails["VIN_5V"].nominal_voltage_v, 5.0)
        self.assertEqual(rails["VIN_5V"].role, "input")
        self.assertEqual(rails["3V3_LDO"].nominal_voltage_v, 3.3)
        self.assertEqual(rails["3V3_LDO"].role, "output")
        self.assertEqual(document.spec.ground_nets, ("GND",))
        self.assertEqual({rail.ground_net for rail in rails.values()}, {"GND"})

        stages = {stage.stage_id: stage for stage in document.spec.stages}
        ordered = sorted(document.spec.stages, key=lambda stage: stage.order)
        self.assertEqual([stage.stage_id for stage in ordered],
                         ["power_input", "regulators", "control_feedback"])
        self.assertEqual([stage.order for stage in ordered], [0, 1, 2])
        self.assertIn("VIN_5V", stages["power_input"].net_names)
        self.assertIn("3V3_LDO", stages["regulators"].net_names)

    def test_board_b_detects_input_rail_and_ldo_output(self) -> None:
        ir = _read_board("BoardB_L4")

        document = infer_spec_draft(ir)

        rails = _rails(document)
        self.assertEqual(set(rails), {"VIN_5V", "VOUT_3V3"})
        self.assertEqual(rails["VIN_5V"].nominal_voltage_v, 5.0)
        self.assertEqual(rails["VOUT_3V3"].nominal_voltage_v, 3.3)
        self.assertEqual(rails["VIN_5V"].role, "input")
        self.assertEqual(rails["VOUT_3V3"].role, "output")
        self.assertEqual(document.spec.ground_nets, ("GND",))

    def test_repeated_inference_is_deterministic_and_evidence_bound(self) -> None:
        for board_name in ("BoardA_L3", "BoardB_L4"):
            with self.subTest(board_name=board_name):
                ir = _read_board(board_name)
                first = infer_spec_draft(ir)
                second = infer_spec_draft(ir)

                self.assertEqual(first, second)
                self.assertEqual(first.content_hash, second.content_hash)
                self.assertEqual(first.spec, second.spec)
                self.assertEqual(first.coverage, second.coverage)

                snapshot_evidence = set(ir.evidence_ids)
                self.assertTrue(first.field_evidence)
                for entry in first.field_evidence:
                    with self.subTest(field_path=entry.field_path):
                        self.assertTrue(entry.evidence_ids)
                        self.assertLessEqual(set(entry.evidence_ids), snapshot_evidence)

                default_entries = [
                    entry for entry in first.field_evidence
                    if entry.field_path.endswith(".min_gnd_resistance_ohm")
                ]
                self.assertEqual(
                    {entry.field_path for entry in default_entries},
                    {f"spec.rails[{name}].min_gnd_resistance_ohm" for name in _rails(first)},
                )
                for entry in default_entries:
                    with self.subTest(default_field=entry.field_path):
                        self.assertEqual(entry.candidate_value, 50.0)
                        self.assertEqual(entry.source, "default_reference")


class FabricatedVoltageGuardTest(unittest.TestCase):
    """Abbreviated power labels must never yield an invented voltage."""

    def test_abbreviated_power_names_keep_voltage_empty_and_unresolved(self) -> None:
        ir = _abbreviated_rail_ir()

        document = infer_spec_draft(ir)

        rails = _rails(document)
        self.assertEqual(set(rails), {"VBUS", "VIN", "VOUT", "VCC"})
        unresolved = {item.item_id: item for item in document.unresolved_items}
        self.assertEqual(set(unresolved), {f"voltage:{name}" for name in rails})
        for name in ("VBUS", "VIN", "VOUT", "VCC"):
            with self.subTest(rail=name):
                self.assertIsNone(rails[name].nominal_voltage_v)
                self.assertEqual(
                    unresolved[f"voltage:{name}"].field_path,
                    f"spec.rails[{name}].nominal_voltage_v",
                )
        self.assertEqual(rails["VIN"].role, "input")
        self.assertEqual(rails["VBUS"].role, "input")
        self.assertEqual(rails["VOUT"].role, "output")
        self.assertEqual(rails["VCC"].role, "output")

    def test_enable_and_feedback_networks_are_not_power_rails(self) -> None:
        ir = _abbreviated_rail_ir()

        document = infer_spec_draft(ir)

        rail_names = {rail.net_name for rail in document.spec.rails}
        self.assertNotIn("EN_3V3", rail_names)
        self.assertNotIn("FB_1V8", rail_names)
        self.assertNotIn("EN_3V3", {entry.net_name for entry in document.coverage})
        self.assertNotIn("FB_1V8", {entry.net_name for entry in document.coverage})
        self.assertEqual(
            {item.item_id for item in document.unresolved_items},
            {f"voltage:{name}" for name in ("VBUS", "VIN", "VOUT", "VCC")},
        )


class MultiGroundGateTest(unittest.TestCase):
    """Independent ground nets block confirmation until each rail is bound."""

    def test_draft_keeps_independent_grounds_and_blocks_confirmation(self) -> None:
        ir = _multi_ground_ir()

        document = infer_spec_draft(ir)

        self.assertEqual(set(document.spec.ground_nets), {"GND", "AGND"})
        self.assertEqual(len(document.spec.ground_nets), 2)
        self.assertTrue(document.spec.rails)
        for rail in document.spec.rails:
            with self.subTest(rail=rail.net_name):
                self.assertIsNone(rail.ground_net)
        blocking = {item.item_id for item in document.unresolved_items if item.blocking}
        self.assertEqual(blocking, {f"ground:{rail.net_name}" for rail in document.spec.rails})
        with self.assertRaisesRegex(ValueError, "SPEC_UNCONFIRMED:"):
            _confirm(document, ir)

    def test_explicit_grounds_confirm_and_drive_rule_reference_grounds(self) -> None:
        ir = _multi_ground_ir()
        draft = infer_spec_draft(ir)
        chosen = {"3V3_LDO": "AGND", "VIN_5V": "GND"}
        self.assertEqual({rail.net_name for rail in draft.spec.rails}, set(chosen))

        grounded = draft.spec.model_copy(update={
            "rails": tuple(
                rail.model_copy(update={"ground_net": chosen[rail.net_name]})
                for rail in draft.spec.rails
            ),
        })
        confirmed = _confirm(apply_spec_edits(draft, spec=grounded), ir)
        self.assertEqual(confirmed.status, "confirmed")
        self.assertEqual(validate_confirmed_spec(confirmed, ir), (True, ()))

        observations = _power_off_observations(ir, confirmed)
        self.assertTrue(observations)
        state = diagnose_board(ir, spec_document=confirmed, observations=observations)

        self.assertTrue(state.power_safe_to_energize)
        self.assertTrue(state.spec_confirmed)
        self.assertEqual(state.spec_status, "confirmed")
        for net_name, ground in chosen.items():
            with self.subTest(rail=net_name):
                rail_rules = [
                    rule for rule in state.rules
                    if rule.template_id == "rail" and rule.net_names[:1] == (net_name,)
                ]
                self.assertTrue(rail_rules)
                for rule in rail_rules:
                    self.assertEqual(rule.net_names, (net_name, ground))


class ExplicitDefaultAcknowledgementTest(unittest.TestCase):
    def test_confirmation_requires_explicit_default_acknowledgement(self) -> None:
        ir = _single_ground_ir()
        draft = infer_spec_draft(ir)
        args = {
            "expected_revision": draft.revision,
            "expected_snapshot_id": ir.snapshot_id,
        }
        service = BoardBringupService(backend=LcedaCliBackend(executable="stub-lceda-pro"))
        self.addCleanup(service.shutdown)

        for acknowledge_defaults in (None, False):
            with self.subTest(acknowledge_defaults=acknowledge_defaults):
                with self.assertRaisesRegex(ValueError, "SPEC_UNCONFIRMED:"):
                    if acknowledge_defaults is None:
                        confirm_spec_document(draft, **args)
                    else:
                        confirm_spec_document(
                            draft, **args, acknowledge_defaults=acknowledge_defaults,
                        )
                with self.assertRaisesRegex(ValueError, "SPEC_UNCONFIRMED:"):
                    if acknowledge_defaults is None:
                        service.confirm_spec(draft, **args)
                    else:
                        service.confirm_spec(
                            draft, **args, acknowledge_defaults=acknowledge_defaults,
                        )

    def test_unacknowledged_confirmation_cannot_unlock_power_gate(self) -> None:
        ir = _single_ground_ir()
        confirmed = _confirmed_document(ir)
        confirmation = confirmed.confirmation
        self.assertIsNotNone(confirmation)
        forged_confirmation = confirmation.model_copy(update={"acknowledged_defaults": False})
        forged = confirmed.model_copy(update={"confirmation": forged_confirmation})

        valid, reasons = validate_confirmed_spec(forged, ir)
        state = diagnose_board(ir, spec_document=forged)

        self.assertFalse(valid)
        self.assertIn("Spec default references were not explicitly acknowledged.", reasons)
        self.assertFalse(state.power_safe_to_energize)

    def test_single_ground_rejects_unknown_explicit_rail_ground(self) -> None:
        ir = _single_ground_ir()
        draft = infer_spec_draft(ir)
        first, *rest = draft.spec.rails
        invalid_spec = draft.spec.model_copy(update={"rails": (
            first.model_copy(update={"ground_net": "NONEXISTENT_GND"}), *rest,
        )})
        edited = apply_spec_edits(draft, spec=invalid_spec)

        self.assertTrue(any(item.blocking for item in edited.unresolved_items))
        with self.assertRaisesRegex(ValueError, "NONEXISTENT_GND"):
            _confirm(edited, ir)


class StaleAndCoverageConfirmationTest(unittest.TestCase):
    """Confirmed documents go stale on edits and coverage cannot be bypassed."""

    def setUp(self) -> None:
        self.ir = _multi_ground_ir()
        self.confirmed = _confirmed_document(self.ir, rail_ground="GND")

    def test_safe_edits_clear_confirmation_and_mark_stale(self) -> None:
        spec = self.confirmed.spec
        self.assertEqual(len(spec.ground_nets), 2)
        first, *rest = spec.rails
        first_stage, *rest_stages = spec.stages
        edits: dict[str, BringupSpec] = {
            "min_gnd_resistance_ohm": spec.model_copy(update={"rails": (
                first.model_copy(update={"min_gnd_resistance_ohm": 20.0}), *rest,
            )}),
            "nominal_voltage_v": spec.model_copy(update={"rails": (
                first.model_copy(
                    update={"nominal_voltage_v": (first.nominal_voltage_v or 0.0) + 0.1},
                ), *rest,
            )}),
            "delete_rail": spec.model_copy(update={"rails": tuple(rest)}),
            "ground_nets": spec.model_copy(
                update={"ground_nets": tuple(reversed(spec.ground_nets))},
            ),
            "stages": spec.model_copy(update={"stages": (
                first_stage.model_copy(update={"label": f"{first_stage.label} (edited)"}),
                *rest_stages,
            )}),
        }
        self.assertEqual(len(edits), 5)

        for label, edited_spec in edits.items():
            with self.subTest(edit=label):
                document = apply_spec_edits(self.confirmed, spec=edited_spec)
                self.assertEqual(document.status, "stale")
                self.assertIsNone(document.confirmation)
                self.assertEqual(document.revision, self.confirmed.revision + 1)
                self.assertNotEqual(document.content_hash, self.confirmed.content_hash)
                self.assertFalse(validate_confirmed_spec(document, self.ir)[0])

    def test_removed_rail_with_included_coverage_is_rejected(self) -> None:
        spec = self.confirmed.spec
        removed = spec.rails[0].net_name
        edited = apply_spec_edits(self.confirmed, spec=spec.model_copy(update={
            "rails": tuple(rail for rail in spec.rails if rail.net_name != removed),
        }))

        self.assertIn(removed, {entry.net_name for entry in edited.coverage if entry.included})
        with self.assertRaisesRegex(ValueError, "SPEC_COVERAGE_GAP:"):
            _confirm(edited, self.ir)

    def test_excluded_coverage_without_reason_is_rejected(self) -> None:
        spec = self.confirmed.spec
        removed = spec.rails[0].net_name
        coverage = tuple(
            entry.model_copy(update={"included": False, "exclusion_reason": ""})
            if entry.net_name == removed else entry
            for entry in self.confirmed.coverage
        )
        edited = apply_spec_edits(
            self.confirmed,
            spec=spec.model_copy(update={
                "rails": tuple(rail for rail in spec.rails if rail.net_name != removed),
            }),
            coverage=coverage,
        )

        self.assertTrue(any(item.blocking for item in edited.unresolved_items))
        with self.assertRaisesRegex(ValueError, "SPEC_COVERAGE_GAP:"):
            _confirm(edited, self.ir)

    def test_valid_exclusion_allows_confirmation(self) -> None:
        spec = self.confirmed.spec
        removed = spec.rails[0].net_name
        coverage = tuple(
            entry.model_copy(update={
                "included": False,
                "exclusion_reason": "Net is intentionally not assembled on this variant.",
            })
            if entry.net_name == removed else entry
            for entry in self.confirmed.coverage
        )
        edited = apply_spec_edits(
            self.confirmed,
            spec=spec.model_copy(update={
                "rails": tuple(rail for rail in spec.rails if rail.net_name != removed),
            }),
            coverage=coverage,
        )

        confirmed = _confirm(edited, self.ir)

        self.assertEqual(confirmed.status, "confirmed")
        self.assertIsNotNone(confirmed.confirmation)
        self.assertEqual(validate_confirmed_spec(confirmed, self.ir), (True, ()))

    def test_noop_edit_preserves_confirmed_revision_and_status(self) -> None:
        unchanged = apply_spec_edits(
            self.confirmed, spec=self.confirmed.spec, coverage=self.confirmed.coverage,
        )
        self.assertEqual(unchanged.revision, self.confirmed.revision)
        self.assertEqual(unchanged.status, "confirmed")
        self.assertEqual(unchanged.confirmation, self.confirmed.confirmation)
        self.assertEqual(validate_confirmed_spec(unchanged, self.ir), (True, ()))

    def test_deleting_rail_and_coverage_entry_together_is_rejected(self) -> None:
        spec = self.confirmed.spec
        removed = spec.rails[0].net_name
        edited = apply_spec_edits(
            self.confirmed,
            spec=spec.model_copy(update={
                "rails": tuple(rail for rail in spec.rails if rail.net_name != removed),
            }),
            coverage=tuple(entry for entry in self.confirmed.coverage if entry.net_name != removed),
        )
        self.assertTrue(any(item.blocking for item in edited.unresolved_items))
        with self.assertRaisesRegex(ValueError, "SPEC_COVERAGE_GAP:"):
            _confirm(edited, self.ir)

    def test_negative_voltage_rail_does_not_infer_positive_nominal_voltage(self) -> None:
        ir = _synthetic_ir(
            board_name="NegativeRailBoard", net_names=("GND", "-5V", "VOUT_-12V"),
        )
        draft = infer_spec_draft(ir)
        rails = _rails(draft)
        self.assertIn("-5V", rails)
        self.assertIn("VOUT_-12V", rails)
        self.assertIsNone(rails["-5V"].nominal_voltage_v)
        self.assertIsNone(rails["VOUT_-12V"].nominal_voltage_v)
        self.assertTrue(any("负电源" in item.reason for item in draft.unresolved_items))


class DiagnosisWorkbenchGateConsistencyTest(unittest.TestCase):
    """Python diagnosis and the offline HTML script enforce the same spec gate."""

    def test_unconfirmed_spec_locks_gate_and_never_offers_powered_options(self) -> None:
        ir = _single_ground_ir()
        draft = infer_spec_draft(ir)

        locked = diagnose_board(ir, spec_document=draft)
        self.assertFalse(locked.power_safe_to_energize)
        self.assertFalse(locked.spec_confirmed)
        self.assertEqual(locked.spec_status, "draft")
        self.assertTrue(locked.spec_gate_reasons)
        self.assertTrue(locked.options)
        self.assertFalse(any(option.requires_power for option in locked.options))

        observations = _power_off_observations(ir, draft)
        self.assertTrue(observations)
        state = diagnose_board(ir, spec_document=draft, observations=observations)
        self.assertFalse(state.power_safe_to_energize)
        self.assertFalse(state.spec_confirmed)
        self.assertFalse(any(option.requires_power for option in state.options))
        self.assertIn("Spec is not confirmed", state.safety_gate_reason)

    def test_stale_spec_keeps_gate_locked(self) -> None:
        ir = _single_ground_ir()
        confirmed = _confirmed_document(ir)
        spec = confirmed.spec
        first, *rest = spec.rails
        stale = apply_spec_edits(confirmed, spec=spec.model_copy(update={"rails": (
            first.model_copy(update={"nominal_voltage_v": (first.nominal_voltage_v or 0.0) + 1.0}),
            *rest,
        )}))
        self.assertEqual(stale.status, "stale")
        self.assertIsNone(stale.confirmation)

        observations = _power_off_observations(ir, stale)
        state = diagnose_board(ir, spec_document=stale, observations=observations)

        self.assertFalse(state.power_safe_to_energize)
        self.assertFalse(state.spec_confirmed)
        self.assertEqual(state.spec_status, "stale")
        self.assertFalse(any(option.requires_power for option in state.options))

    def test_unconfirmed_html_embeds_script_gate_and_no_external_links(self) -> None:
        ir = _single_ground_ir()
        draft = infer_spec_draft(ir)
        observations = _power_off_observations(ir, draft)
        state = diagnose_board(ir, spec_document=draft, observations=observations)

        document = export_workbench_html(ir, state)

        self.assertIn('"spec_confirmed": false', document)
        self.assertIn("const specConfirmed = state.spec_confirmed !== false;", document)
        self.assertIn("safe = specConfirmed &&", document)
        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)

    def test_confirmed_spec_unlocks_gate_after_passing_power_off_checks(self) -> None:
        ir = _single_ground_ir()
        confirmed = _confirmed_document(ir)
        observations = _power_off_observations(ir, confirmed)
        self.assertTrue(observations)

        state = diagnose_board(ir, spec_document=confirmed, observations=observations)

        self.assertTrue(state.power_safe_to_energize)
        self.assertTrue(state.spec_confirmed)
        self.assertEqual(state.spec_status, "confirmed")
        self.assertEqual(state.spec_gate_reasons, ())
        self.assertEqual(
            state.safety_gate_reason,
            "All active power-off checks have passing observations.",
        )

    def test_service_infer_confirm_diagnose_flow(self) -> None:
        service = BoardBringupService(backend=LcedaCliBackend(executable="stub-lceda-pro"))
        self.addCleanup(service.shutdown)
        ir = _single_ground_ir()

        draft = service.infer_spec(ir)
        self.assertEqual(draft.status, "draft")
        confirmed = service.confirm_spec(
            draft, expected_revision=draft.revision, expected_snapshot_id=ir.snapshot_id,
            acknowledge_defaults=True,
        )
        self.assertEqual(confirmed.status, "confirmed")
        observations = _power_off_observations(ir, confirmed)
        self.assertTrue(observations)

        state = service.diagnose(ir, spec_document=confirmed, observations=observations)

        self.assertTrue(state.power_safe_to_energize)
        self.assertTrue(state.spec_confirmed)
        self.assertEqual(state.spec_status, "confirmed")

    def test_content_hash_covers_required_nets_tampering(self) -> None:
        ir = _single_ground_ir()
        confirmed = _confirmed_document(ir)
        tampered = confirmed.model_copy(update={"required_nets": ()})

        ok, reasons = validate_confirmed_spec(tampered, ir)
        self.assertFalse(ok)
        self.assertIn("Spec content hash is invalid.", reasons)

        draft_tampered = infer_spec_draft(ir).model_copy(update={"required_nets": ()})
        with self.assertRaisesRegex(ValueError, "content hash mismatch"):
            confirm_spec_document(
                draft_tampered,
                expected_revision=draft_tampered.revision,
                expected_snapshot_id=draft_tampered.snapshot_id,
                acknowledge_defaults=True,
            )

    def test_editing_board_name_alone_bumps_revision_and_marks_stale(self) -> None:
        ir = _single_ground_ir()
        confirmed = _confirmed_document(ir)
        renamed = apply_spec_edits(
            confirmed,
            spec=confirmed.spec.model_copy(update={"board_name": "RenamedBoard"}),
        )
        self.assertEqual(renamed.revision, confirmed.revision + 1)
        self.assertEqual(renamed.status, "stale")
        self.assertIsNone(renamed.confirmation)
        self.assertEqual(renamed.spec.board_name, "RenamedBoard")

    def test_negative_rail_prefixes_without_separator_are_detected(self) -> None:
        from boardbringup.diagnosis.inference import _has_negative_voltage, _rail_voltage

        for negative_name in ("V-5V0", "VEE-12V", "VSS-5V", "AVDD_-5V"):
            with self.subTest(negative=negative_name):
                self.assertTrue(_has_negative_voltage(negative_name))
                self.assertIsNone(_rail_voltage(negative_name))

        for unparsed_positive in ("AVDD-3.3", "VDD-1.8"):
            with self.subTest(positive_without_v=unparsed_positive):
                self.assertFalse(_has_negative_voltage(unparsed_positive))
                self.assertIsNone(_rail_voltage(unparsed_positive))

        for positive_name, expected in (
            ("AVDD-3.3V", 3.3),
            ("VDD-1V8", 1.8),
            ("VCC-5V", 5.0),
            ("PWR-5V", 5.0),
            ("RAIL-3V3", 3.3),
        ):
            with self.subTest(positive=positive_name):
                self.assertFalse(_has_negative_voltage(positive_name))
                self.assertAlmostEqual(_rail_voltage(positive_name) or 0.0, expected, places=4)


if __name__ == "__main__":
    unittest.main()
