"""Deterministic CircuitIR normalization and immutability contract tests."""

from __future__ import annotations

import math
import unittest
from pathlib import Path

from pydantic import ValidationError

from boardbringup.ir.models import (
    CircuitIR,
    RawBoard,
    RawComponent,
    RawNet,
    RawPad,
    RawTestPoint,
    RawTrack,
    RawVia,
)
from boardbringup.ir.normalize import compute_snapshot_id, normalize_raw_board


def _make_board(
    *,
    unit: str = "mil",
    components: tuple[RawComponent, ...] = (),
    nets: tuple[RawNet, ...] = (),
    pads: tuple[RawPad, ...] = (),
    tracks: tuple[RawTrack, ...] = (),
    vias: tuple[RawVia, ...] = (),
    testpoints: tuple[RawTestPoint, ...] = (),
    opaque_records: tuple[dict[str, object], ...] = (),
    warnings: tuple[str, ...] = (),
    captured_at: str | None = None,
    source_path: Path | None = None,
) -> RawBoard:
    return RawBoard(
        board_name="SyntheticBoard",
        pcb_uuid="pcb-alpha",
        source_kind="offline_eprj3",
        completeness="partial",
        unit=unit,
        components=components,
        nets=nets,
        pads=pads,
        tracks=tracks,
        vias=vias,
        testpoints=testpoints,
        opaque_records=opaque_records,
        warnings=warnings,
        captured_at=captured_at,
        source_path=source_path,
    )


def _mil_board(
    *, reverse: bool = False, captured_at: str | None = None,
    source_path: Path | None = None,
) -> RawBoard:
    pads = {
        "P1": RawPad(
            id="P1", component_id="C1", number="1", net="GND", layer="TopLayer",
            x=100.0, y=50.0, width=10.0, height=8.0, pad_type="TEST",
        ),
        "P2": RawPad(
            id="P2", component_id="C1", number="2", net="VCC", layer="TopLayer",
            x=200.0, y=60.0, width=10.0, height=8.0,
        ),
    }
    tracks = {
        "T1": RawTrack(id="T1", net="GND", layer="TopLayer", start=(0.0, 0.0),
                       end=(100.0, 50.0), width=6.0),
        "T2": RawTrack(id="T2", net="VCC", layer="TopLayer", start=(100.0, 0.0),
                       end=(200.0, 60.0), width=6.0),
    }
    nets = {
        "GND": RawNet(name="GND", id="net-gnd", pad_ids=("P1",)),
        "VCC": RawNet(name="VCC", id="net-vcc", pad_ids=("P2",)),
    }
    pad_order = ("P2", "P1") if reverse else ("P1", "P2")
    track_order = ("T2", "T1") if reverse else ("T1", "T2")
    net_order = ("VCC", "GND") if reverse else ("GND", "VCC")
    return _make_board(
        pads=tuple(pads[name] for name in pad_order),
        tracks=tuple(tracks[name] for name in track_order),
        nets=tuple(nets[name] for name in net_order),
        captured_at=captured_at,
        source_path=source_path,
    )


def _equivalent_boards() -> dict[str, RawBoard]:
    """Return mil/mm/inch boards describing byte-for-byte equivalent geometry."""

    common = {
        "reference": "R1", "value": "10k", "footprint": "0603", "layer": "TopLayer",
    }
    return {
        "mil": _make_board(
            unit="mil",
            components=(RawComponent(id="C1", x=100.0, y=50.0, **common),),
            nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P1",)),),
            pads=(RawPad(id="P1", layer="TopLayer", x=100.0, y=50.0,
                         width=10.0, height=8.0, net="GND", pad_type="TEST"),),
            tracks=(RawTrack(id="T1", net="GND", layer="TopLayer",
                             start=(0.0, 0.0), end=(100.0, 0.0), width=6.0),),
            vias=(RawVia(id="V1", net="GND", x=100.0, y=50.0,
                         diameter=20.0, hole_diameter=10.0,
                         layers=("TopLayer", "BottomLayer")),),
        ),
        "mm": _make_board(
            unit="mm",
            components=(RawComponent(id="C1", x=2.54, y=1.27, **common),),
            nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P1",)),),
            pads=(RawPad(id="P1", layer="TopLayer", x=2.54, y=1.27,
                         width=0.254, height=0.2032, net="GND", pad_type="TEST"),),
            tracks=(RawTrack(id="T1", net="GND", layer="TopLayer",
                             start=(0.0, 0.0), end=(2.54, 0.0), width=0.1524),),
            vias=(RawVia(id="V1", net="GND", x=2.54, y=1.27,
                         diameter=0.508, hole_diameter=0.254,
                         layers=("TopLayer", "BottomLayer")),),
        ),
        "inch": _make_board(
            unit="inch",
            components=(RawComponent(id="C1", x=0.1, y=0.05, **common),),
            nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P1",)),),
            pads=(RawPad(id="P1", layer="TopLayer", x=0.1, y=0.05,
                         width=0.01, height=0.008, net="GND", pad_type="TEST"),),
            tracks=(RawTrack(id="T1", net="GND", layer="TopLayer",
                             start=(0.0, 0.0), end=(0.1, 0.0), width=0.006),),
            vias=(RawVia(id="V1", net="GND", x=0.1, y=0.05,
                         diameter=0.02, hole_diameter=0.01,
                         layers=("TopLayer", "BottomLayer")),),
        ),
    }


class SnapshotIdentityTest(unittest.TestCase):
    def test_snapshot_id_ignores_input_order_and_transient_fields(self) -> None:
        forward = normalize_raw_board(_mil_board(
            captured_at="2026-01-01T00:00:00Z", source_path=Path("first"),
        ))
        backward = normalize_raw_board(_mil_board(
            reverse=True, captured_at="2026-09-09T12:34:56Z", source_path=Path("second"),
        ))
        self.assertEqual(forward.snapshot_id, backward.snapshot_id)
        self.assertEqual(forward.model_dump(), backward.model_dump())
        self.assertNotIn("captured_at", forward.model_dump())
        self.assertNotIn("source_path", forward.model_dump())

    def test_snapshot_id_matches_across_mil_mm_and_inch_units(self) -> None:
        normalized = {
            name: normalize_raw_board(board) for name, board in _equivalent_boards().items()
        }
        snapshot_ids = {name: ir.snapshot_id for name, ir in normalized.items()}
        self.assertEqual(len(set(snapshot_ids.values())), 1, snapshot_ids)
        self.assertEqual(normalized["mil"].unit, "mil")
        self.assertEqual(normalized["mm"].model_dump(), normalized["mil"].model_dump())
        self.assertEqual(normalized["inch"].model_dump(), normalized["mil"].model_dump())
        pad = normalized["mm"].pads[0]
        self.assertAlmostEqual(pad.x, 100.0, places=4)
        self.assertAlmostEqual(pad.y, 50.0, places=4)
        self.assertAlmostEqual(pad.width, 10.0, places=4)
        track = normalized["inch"].tracks[0]
        self.assertAlmostEqual(track.start[0], 0.0, places=4)
        self.assertAlmostEqual(track.end[0], 100.0, places=4)
        self.assertAlmostEqual(track.width, 6.0, places=4)
        via = normalized["mm"].vias[0]
        self.assertAlmostEqual(via.diameter, 20.0, places=4)
        self.assertAlmostEqual(via.hole_diameter, 10.0, places=4)

    def test_equivalent_boards_share_one_snapshot_id(self) -> None:
        mil = normalize_raw_board(_equivalent_boards()["mil"])
        repeated = normalize_raw_board(_equivalent_boards()["mil"])
        self.assertEqual(mil.snapshot_id, repeated.snapshot_id)
        self.assertEqual(mil.evidence_ids, repeated.evidence_ids)


class InvalidPrimitiveTest(unittest.TestCase):
    def test_duplicate_primitive_identities_are_rejected(self) -> None:
        duplicate_pads = (
            RawPad(id="P1", layer="TopLayer", x=1.0, y=1.0),
            RawPad(id="P1", layer="BottomLayer", x=2.0, y=2.0),
        )
        with self.assertRaisesRegex(ValueError, "Duplicate IrPad identity"):
            normalize_raw_board(_make_board(pads=duplicate_pads))

        duplicate_nets = (
            RawNet(name="GND", pad_ids=("P1",)),
            RawNet(name="GND", pad_ids=("P2",)),
        )
        with self.assertRaisesRegex(ValueError, "Duplicate IrNet identity"):
            normalize_raw_board(_make_board(nets=duplicate_nets))

        duplicate_tracks = (
            RawTrack(id="T1", layer="TopLayer", start=(0.0, 0.0), end=(1.0, 0.0), width=1.0),
            RawTrack(id="T1", layer="TopLayer", start=(1.0, 0.0), end=(2.0, 0.0), width=1.0),
        )
        with self.assertRaisesRegex(ValueError, "Duplicate IrTrack identity"):
            normalize_raw_board(_make_board(tracks=duplicate_tracks))

    def test_non_finite_numbers_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            RawPad(id="P1", layer="TopLayer", x=math.nan, y=0.0)
        with self.assertRaises(ValidationError):
            RawPad(id="P1", layer="TopLayer", x=0.0, y=math.inf)
        with self.assertRaises(ValidationError):
            RawTrack(id="T1", layer="TopLayer", start=(0.0, 0.0),
                     end=(1.0, math.nan), width=1.0)
        with self.assertRaises(ValidationError):
            RawVia(id="V1", x=0.0, y=0.0, diameter=math.inf, hole_diameter=1.0)
        with self.assertRaises(ValueError):
            compute_snapshot_id({"value": math.nan})
        with self.assertRaises(ValueError):
            compute_snapshot_id({"value": math.inf})

    def test_negative_dimensions_are_rejected(self) -> None:
        cases = {
            "pad_width": lambda: RawPad(id="P1", layer="TopLayer", x=0.0, y=0.0, width=-1.0),
            "pad_height": lambda: RawPad(id="P1", layer="TopLayer", x=0.0, y=0.0, height=-1.0),
            "pad_hole": lambda: RawPad(
                id="P1", layer="TopLayer", x=0.0, y=0.0, hole_diameter=-1.0,
            ),
            "track_width": lambda: RawTrack(
                id="T1", layer="TopLayer", start=(0.0, 0.0), end=(1.0, 0.0), width=-1.0,
            ),
            "via_diameter": lambda: RawVia(
                id="V1", x=0.0, y=0.0, diameter=-1.0, hole_diameter=1.0,
            ),
            "via_hole": lambda: RawVia(
                id="V1", x=0.0, y=0.0, diameter=1.0, hole_diameter=-1.0,
            ),
        }
        for label, build in cases.items():
            with self.subTest(label=label), self.assertRaises(ValidationError):
                build()


class EvidenceAndSummaryTest(unittest.TestCase):
    def test_evidence_ids_and_summary_counts_are_canonical(self) -> None:
        opaque = {"kind": "note", "value": "preserved"}
        ir = normalize_raw_board(_make_board(
            nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P1",)),),
            pads=(RawPad(id="P1", layer="TopLayer", x=100.0, y=50.0, net="GND",
                         pad_type="TEST"),),
            tracks=(RawTrack(id="T1", net="GND", layer="TopLayer",
                             start=(0.0, 0.0), end=(100.0, 0.0), width=6.0),),
            testpoints=(RawTestPoint(id="TP1", pad_id="P1", net="GND",
                                     layer="TopLayer", x=100.0, y=50.0),),
            opaque_records=(opaque,),
            warnings=("second", "first", "second"),
        ))

        self.assertEqual(ir.schema_version, "1.0")
        self.assertEqual(ir.unit, "mil")
        self.assertEqual(ir.completeness, "partial")
        self.assertEqual(ir.source_kind, "offline_eprj3")
        self.assertEqual(ir.warnings, ("first", "second"))
        self.assertEqual(ir.summary["component_count"], 0)
        self.assertEqual(ir.summary["net_count"], 1)
        self.assertEqual(ir.summary["pad_count"], 1)
        self.assertEqual(ir.summary["track_count"], 1)
        self.assertEqual(ir.summary["via_count"], 0)
        self.assertEqual(ir.summary["pour_count"], 0)
        self.assertEqual(ir.summary["poured_region_count"], 0)
        self.assertEqual(ir.summary["fill_count"], 0)
        self.assertEqual(ir.summary["region_count"], 0)
        self.assertEqual(ir.summary["ratline_count"], 0)
        self.assertEqual(ir.summary["testpoint_count"], 1)
        self.assertEqual(ir.summary["opaque_record_count"], 1)

        expected = {
            f"{ir.snapshot_id}:board",
            f"{ir.snapshot_id}:nets:GND",
            f"{ir.snapshot_id}:pads:P1",
            f"{ir.snapshot_id}:tracks:T1",
            f"{ir.snapshot_id}:testpoints:TP1",
            f"{ir.snapshot_id}:opaque:{compute_snapshot_id(opaque)}",
        }
        self.assertEqual(set(ir.evidence_ids), expected)
        self.assertEqual(len(ir.evidence_ids), len(expected))
        self.assertEqual(list(ir.evidence_ids), sorted(expected))


class FrozenContractTest(unittest.TestCase):
    def test_snapshot_models_reject_attribute_mutation(self) -> None:
        ir = normalize_raw_board(_equivalent_boards()["mil"])
        self.assertIsInstance(ir, CircuitIR)
        with self.assertRaises(ValidationError):
            ir.board_name = "MutatedBoard"
        with self.assertRaises(ValidationError):
            ir.nets = ()
        with self.assertRaises(ValidationError):
            ir.summary = {}

    def test_snapshot_models_reject_unknown_keys(self) -> None:
        with self.assertRaises(ValidationError):
            RawBoard(
                board_name="SyntheticBoard",
                source_kind="offline_eprj3",
                unexpected_field=True,
            )
        ir = normalize_raw_board(_equivalent_boards()["mil"])
        payload = ir.model_dump(mode="json")
        payload["unexpected_field"] = 1
        with self.assertRaises(ValidationError):
            CircuitIR.model_validate(payload)


if __name__ == "__main__":
    unittest.main()
