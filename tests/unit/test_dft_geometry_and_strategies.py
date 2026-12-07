"""Deterministic DFT outline, collision, placement strategy and planner tests."""

from __future__ import annotations

import unittest

from boardbringup.dft.geometry import (
    BoardGeometryIndex,
    DftGeometryConfig,
    box_inside_board,
    boxes_overlap,
    centered_box,
    extract_board_outline,
    segment_box,
)
from boardbringup.dft.planner import plan_dft
from boardbringup.dft.ports import PlacementRequest
from boardbringup.dft.strategies import (
    L0ExistingTestPointStrategy,
    L1ExposedPadStrategy,
    L3DirectTestPointStrategy,
    L4ShortStubTestPointStrategy,
    default_strategy_registry,
)
from boardbringup.eda.ports import NetRef
from boardbringup.ir.models import (
    CircuitIR,
    RawBoard,
    RawFill,
    RawNet,
    RawPad,
    RawPouredRegion,
    RawPour,
    RawRatline,
    RawRegion,
    RawTestPoint,
    RawTrack,
    RawVia,
)
from boardbringup.ir.normalize import normalize_raw_board


def _rectangle_lines(
    x0: float, y0: float, x1: float, y1: float,
) -> tuple[dict[str, object], ...]:
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return tuple(
        {
            "layer": "BoardOutline",
            "kind": "line",
            "start": [corner[0], corner[1]],
            "end": [following[0], following[1]],
        }
        for corner, following in zip(corners, corners[1:] + corners[:1])
    )


def _arc_record(
    start: tuple[float, float], end: tuple[float, float], angle: float,
) -> dict[str, object]:
    return {
        "layer": "BoardOutline",
        "kind": "arc",
        "start": [start[0], start[1]],
        "end": [end[0], end[1]],
        "state": {"ArcAngle": angle},
    }


def _board(**overrides: object) -> CircuitIR:
    payload: dict[str, object] = {
        "board_name": "SyntheticBoard",
        "pcb_uuid": "pcb-alpha",
        "source_kind": "offline_eprj3",
        "completeness": "full",
        "unit": "mil",
        "opaque_records": _rectangle_lines(0.0, 0.0, 1000.0, 800.0),
    }
    payload.update(overrides)
    return normalize_raw_board(RawBoard.model_validate(payload))


def _request(ir: CircuitIR, *names: str) -> PlacementRequest:
    return PlacementRequest(
        snapshot_id=ir.snapshot_id,
        nets=tuple(NetRef(snapshot_id=ir.snapshot_id, name=name) for name in names),
    )


def _outline_reasons(ir: CircuitIR) -> tuple[bool, tuple[str, ...]]:
    return BoardGeometryIndex(ir).check_box(centered_box(500.0, 400.0, 20.0, 20.0), "TopLayer")


def _obstacle_pads(*centres: tuple[float, float]) -> tuple[RawPad, ...]:
    return tuple(
        RawPad(
            id=f"OB{index}", net="OTHER", layer="TopLayer",
            x=centre[0], y=centre[1], width=30.0, height=30.0,
        )
        for index, centre in enumerate(centres, start=1)
    )


class BoardOutlineTest(unittest.TestCase):
    def test_closed_rectangle_outline_from_four_lines(self) -> None:
        loops = extract_board_outline(_board())
        self.assertEqual(len(loops), 1)
        loop = loops[0]
        self.assertEqual(loop[0], loop[-1])
        self.assertEqual(
            set(loop[:-1]),
            {(0.0, 0.0), (1000.0, 0.0), (1000.0, 800.0), (0.0, 800.0)},
        )
        self.assertTrue(box_inside_board(centered_box(500.0, 400.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(990.0, 400.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(15.0, 400.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(500.0, 790.0, 20.0, 20.0), loops))

    def test_native_polyline_rectangle_outline(self) -> None:
        ir = _board(opaque_records=({
            "layer": "BoardOutline",
            "kind": "polyline",
            "state": {"Polyline": ["R", 100.0, 200.0, 300.0, 400.0]},
        },))
        loops = extract_board_outline(ir)
        self.assertEqual(len(loops), 1)
        self.assertEqual(
            set(loops[0][:-1]),
            {(100.0, 200.0), (400.0, 200.0), (400.0, -200.0), (100.0, -200.0)},
        )
        self.assertTrue(box_inside_board(centered_box(250.0, 0.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(250.0, 250.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(250.0, -200.0, 20.0, 20.0), loops))

    def test_arc_outline_is_discretized_conservatively(self) -> None:
        ir = _board(opaque_records=(
            _arc_record((-100.0, 0.0), (100.0, 0.0), 180.0),
            _arc_record((100.0, 0.0), (-100.0, 0.0), 180.0),
        ))
        loops = extract_board_outline(ir)
        self.assertEqual(len(loops), 1)
        self.assertGreater(len(loops[0]), 20)
        self.assertEqual(loops[0][0], loops[0][-1])
        xs = [point[0] for point in loops[0][:-1]]
        ys = [point[1] for point in loops[0][:-1]]
        self.assertAlmostEqual(min(xs), -100.0, delta=0.5)
        self.assertAlmostEqual(max(xs), 100.0, delta=0.5)
        self.assertAlmostEqual(min(ys), -100.0, delta=0.5)
        self.assertAlmostEqual(max(ys), 100.0, delta=0.5)
        self.assertTrue(box_inside_board(centered_box(0.0, 0.0, 20.0, 20.0), loops))
        self.assertFalse(box_inside_board(centered_box(0.0, 150.0, 20.0, 20.0), loops))

    def test_open_outline_is_unavailable_for_placement(self) -> None:
        ir = _board(opaque_records=_rectangle_lines(0.0, 0.0, 1000.0, 800.0)[:3])
        self.assertEqual(extract_board_outline(ir), ())
        self.assertEqual(_outline_reasons(ir), (False, ("BOARD_OUTLINE_UNAVAILABLE",)))

    def test_self_intersecting_outline_is_unavailable_for_placement(self) -> None:
        crossed = (
            {"layer": "BoardOutline", "kind": "line", "start": [0.0, 0.0], "end": [300.0, 300.0]},
            {"layer": "BoardOutline", "kind": "line", "start": [300.0, 300.0], "end": [300.0, 0.0]},
            {"layer": "BoardOutline", "kind": "line", "start": [300.0, 0.0], "end": [0.0, 100.0]},
            {"layer": "BoardOutline", "kind": "line", "start": [0.0, 100.0], "end": [0.0, 0.0]},
        )
        ir = _board(opaque_records=crossed)
        self.assertEqual(extract_board_outline(ir), ())
        self.assertEqual(_outline_reasons(ir), (False, ("BOARD_OUTLINE_UNAVAILABLE",)))

    def test_box_inside_board_rejects_non_closed_loops(self) -> None:
        self.assertFalse(box_inside_board(
            centered_box(0.0, 0.0, 20.0, 20.0),
            (((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)),),
        ))


class BoardGeometryIndexCollisionTest(unittest.TestCase):
    probe = centered_box(500.0, 400.0, 20.0, 20.0)

    def _check(
        self, ir: CircuitIR, *, layer: str = "TopLayer",
        box: tuple[float, float, float, float] | None = None,
        allowed_ids: frozenset[str] = frozenset(),
    ) -> tuple[bool, tuple[str, ...]]:
        return BoardGeometryIndex(ir).check_box(
            self.probe if box is None else box, layer, allowed_ids=allowed_ids,
        )

    def test_out_of_bounds_box_is_blocked_by_the_outline(self) -> None:
        self.assertEqual(
            self._check(_board(), box=centered_box(990.0, 400.0, 20.0, 20.0)),
            (False, ("OUTLINE_OR_CLEARANCE_COLLISION",)),
        )
        self.assertTrue(self._check(_board())[0])

    def test_same_net_and_foreign_net_pours_are_blocked(self) -> None:
        same_net = _board(
            nets=(RawNet(name="GND", id="net-gnd"),),
            pours=(RawPour(
                id="PO1", net="GND", layer="TopLayer",
                bounding_box=(400.0, 300.0, 600.0, 500.0), clearance=0.0,
            ),),
        )
        foreign_net = _board(
            nets=(RawNet(name="GND", id="net-gnd"),),
            pours=(RawPour(
                id="PO1", net="VCC", layer="TopLayer",
                bounding_box=(400.0, 300.0, 600.0, 500.0), clearance=0.0,
            ),),
        )
        self.assertEqual(self._check(same_net), (False, ("POUR_COLLISION",)))
        self.assertEqual(self._check(foreign_net), (False, ("POUR_COLLISION",)))

    def test_poured_regions_are_blocked_conservatively(self) -> None:
        for net in ("GND", "VCC"):
            with self.subTest(net=net):
                ir = _board(
                    nets=(RawNet(name="GND", id="net-gnd"),),
                    poured_regions=(RawPouredRegion(
                        id="PR1", net=net, layer="TopLayer",
                        bounding_box=(400.0, 300.0, 600.0, 500.0),
                    ),),
                )
                self.assertEqual(self._check(ir), (False, ("POUR_COLLISION",)))

    def test_keepout_regions_and_fills_are_blocked(self) -> None:
        region = _board(regions=(RawRegion(
            id="RG1",
            points=((400.0, 300.0), (600.0, 300.0), (600.0, 500.0), (400.0, 500.0)),
        ),))
        index = BoardGeometryIndex(region)
        obstacle = next(item for item in index.obstacles if item.obstacle_id == "RG1")
        self.assertEqual(obstacle.layer, "MultiLayer")
        self.assertEqual(self._check(region), (False, ("KEEPOUT_OR_FILL_COLLISION",)))

        fill = _board(fills=(RawFill(
            id="F1", layer="TopLayer", bounding_box=(400.0, 300.0, 600.0, 500.0),
        ),))
        self.assertEqual(self._check(fill), (False, ("KEEPOUT_OR_FILL_COLLISION",)))

    def test_foreign_pad_track_and_via_are_blocked(self) -> None:
        pad = _board(pads=(RawPad(
            id="PAD1", net="VCC", layer="TopLayer",
            x=500.0, y=400.0, width=40.0, height=40.0,
        ),))
        track = _board(tracks=(RawTrack(
            id="TRK1", net="VCC", layer="TopLayer",
            start=(400.0, 400.0), end=(600.0, 400.0), width=10.0,
        ),))
        via = _board(vias=(RawVia(
            id="VIA1", net="VCC", x=500.0, y=400.0, diameter=30.0, hole_diameter=10.0,
        ),))
        for label, ir in (("pad", pad), ("track", track), ("via", via)):
            with self.subTest(label=label):
                self.assertEqual(self._check(ir), (False, ("FOREIGN_COPPER_COLLISION",)))

    def test_allowed_identities_are_exempt_from_collision_checks(self) -> None:
        ir = _board(pours=(RawPour(
            id="PO1", net="GND", layer="TopLayer",
            bounding_box=(400.0, 300.0, 600.0, 500.0), clearance=0.0,
        ),))
        self.assertTrue(self._check(ir, allowed_ids=frozenset({"PO1"}))[0])
        self.assertFalse(self._check(ir)[0])

    def test_copper_arc_without_curvature_blocks_every_site(self) -> None:
        ir = _board(opaque_records=(
            *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
            {
                "id": "ARC-OPAQUE", "layer": "TopLayer", "kind": "arc",
                "start": [900.0, 700.0], "end": [950.0, 700.0],
            },
        ))
        self.assertEqual(self._check(ir), (False, ("KEEPOUT_OR_FILL_COLLISION",)))
        distant = centered_box(100.0, 100.0, 10.0, 10.0)
        self.assertEqual(self._check(ir, box=distant), (False, ("KEEPOUT_OR_FILL_COLLISION",)))

    def test_copper_polyline_overlap_blocks_the_site(self) -> None:
        ir = _board(opaque_records=(
            *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
            {
                "id": "POLY-OPAQUE", "layer": "TopLayer", "kind": "polyline",
                "state": {"Polyline": [
                    [400.0, 300.0], [600.0, 300.0], [600.0, 500.0], [400.0, 500.0],
                ]},
            },
        ))
        self.assertEqual(self._check(ir), (False, ("KEEPOUT_OR_FILL_COLLISION",)))

    def test_top_silkscreen_ignores_copper_pours_and_tracks(self) -> None:
        ir = _board(
            pours=(RawPour(
                id="PO1", net="GND", layer="TopLayer",
                bounding_box=(400.0, 300.0, 600.0, 500.0), clearance=0.0,
            ),),
            tracks=(RawTrack(
                id="TRK1", net="VCC", layer="TopLayer",
                start=(400.0, 400.0), end=(600.0, 400.0), width=10.0,
            ),),
        )
        self.assertEqual(self._check(ir, layer="TopSilkscreen"), (True, ()))

    def test_top_silkscreen_is_blocked_by_pads_vias_keepouts_fills_and_silkscreen(self) -> None:
        pad = _board(pads=(RawPad(
            id="PAD1", net="VCC", layer="TopLayer",
            x=500.0, y=400.0, width=40.0, height=40.0,
        ),))
        via = _board(vias=(RawVia(
            id="VIA1", net="VCC", x=500.0, y=400.0, diameter=30.0, hole_diameter=10.0,
        ),))
        fill = _board(fills=(RawFill(
            id="F1", layer="MultiLayer", bounding_box=(400.0, 300.0, 600.0, 500.0),
        ),))
        region = _board(regions=(RawRegion(
            id="RG1",
            points=((400.0, 300.0), (600.0, 300.0), (600.0, 500.0), (400.0, 500.0)),
        ),))
        existing_silk = _board(opaque_records=(
            *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
            {
                "layer": "TopSilkscreen", "kind": "line",
                "start": [450.0, 400.0], "end": [550.0, 400.0],
            },
        ))
        cases = {
            "pad": (pad, "FOREIGN_COPPER_COLLISION"),
            "via": (via, "FOREIGN_COPPER_COLLISION"),
            "fill": (fill, "KEEPOUT_OR_FILL_COLLISION"),
            "region": (region, "KEEPOUT_OR_FILL_COLLISION"),
            "existing_silkscreen": (existing_silk, "FOREIGN_COPPER_COLLISION"),
        }
        for label, (ir, reason) in cases.items():
            with self.subTest(label=label):
                self.assertEqual(self._check(ir, layer="TopSilkscreen"), (False, (reason,)))

        reserved = BoardGeometryIndex(_board())
        reserved.reserve_silkscreen("SILK1", centered_box(500.0, 400.0, 55.0, 35.0), "TopSilkscreen")
        self.assertEqual(reserved.check_box(self.probe, "TopSilkscreen"), (False, ("FOREIGN_COPPER_COLLISION",)))
        bottom = BoardGeometryIndex(_board())
        bottom.reserve_silkscreen("SILK1", centered_box(500.0, 400.0, 55.0, 35.0), "BottomSilkscreen")
        self.assertEqual(bottom.check_box(self.probe, "TopSilkscreen"), (True, ()))

    def _polygon_board(
        self, record: dict[str, object] | None, *, pad_id: str = "PG1",
    ) -> CircuitIR:
        outline = _rectangle_lines(0.0, 0.0, 1000.0, 800.0)
        records = outline if record is None else (*outline, record)
        return _board(
            pads=(RawPad(
                id=pad_id, net="VCC", layer="TopLayer", x=500.0, y=400.0,
                width=20.0, height=20.0, shape="POLYGON",
            ),),
            opaque_records=records,
        )

    def test_polygon_pad_bounding_box_blocks_beyond_a_guessed_extent(self) -> None:
        ir = self._polygon_board({
            "id": "pad-polygon:PG1", "kind": "pad_polygon", "pad_id": "PG1",
            "layer": "TopLayer", "bounding_box": [460.0, 370.0, 620.0, 430.0],
        })
        index = BoardGeometryIndex(ir)
        obstacle = next(item for item in index.obstacles if item.obstacle_id == "PG1")
        self.assertEqual(obstacle.kind, "pad")
        self.assertEqual(obstacle.box, (460.0, 370.0, 620.0, 430.0))
        # The real 160-mil-wide copper is 60 mil beyond the pad centre; a naive
        # +-30 mil pad guess would have accepted this probe.
        probe = centered_box(560.0, 400.0, 10.0, 10.0)
        self.assertEqual(
            index.check_box(probe, "TopLayer"), (False, ("FOREIGN_COPPER_COLLISION",)),
        )
        plain = _board(pads=(RawPad(
            id="PG1", net="VCC", layer="TopLayer", x=500.0, y=400.0,
            width=20.0, height=20.0,
        ),))
        self.assertEqual(BoardGeometryIndex(plain).check_box(probe, "TopLayer"), (True, ()))

    def test_polygon_pad_vertices_block_beyond_a_guessed_extent(self) -> None:
        ir = self._polygon_board({
            "id": "pad-polygon:PG1", "kind": "pad_polygon", "pad_id": "PG1",
            "layer": "TopLayer",
            "vertices": [
                [460.0, 370.0], [620.0, 370.0], [620.0, 430.0], [460.0, 430.0],
            ],
        })
        index = BoardGeometryIndex(ir)
        obstacle = next(item for item in index.obstacles if item.obstacle_id == "PG1")
        self.assertEqual(obstacle.box, (460.0, 370.0, 620.0, 430.0))
        self.assertEqual(
            index.check_box(centered_box(560.0, 400.0, 10.0, 10.0), "TopLayer"),
            (False, ("FOREIGN_COPPER_COLLISION",)),
        )

    def test_polygon_pad_without_a_usable_record_blocks_its_copper_layer(self) -> None:
        cases: dict[str, dict[str, object] | None] = {
            "missing": None,
            "unavailable": {
                "id": "pad-polygon:PG1", "kind": "pad_polygon", "pad_id": "PG1",
                "layer": "TopLayer", "unavailable": True,
                "bounding_box": [460.0, 370.0, 620.0, 430.0],
            },
        }
        distant = centered_box(100.0, 100.0, 10.0, 10.0)
        for label, record in cases.items():
            with self.subTest(label=label):
                index = BoardGeometryIndex(self._polygon_board(record))
                obstacle = next(item for item in index.obstacles if item.obstacle_id == "PG1")
                self.assertIsNone(obstacle.box)
                self.assertEqual(
                    index.check_box(distant, "TopLayer"),
                    (False, ("KEEPOUT_OR_FILL_COLLISION",)),
                )
                self.assertEqual(index.check_box(distant, "BottomLayer"), (True, ()))

    def test_existing_silkscreen_text_blocks_labels_but_not_top_copper(self) -> None:
        ir = _board(opaque_records=(
            *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
            {
                "id": "SILK-TEXT", "layer": "TopSilkscreen", "kind": "string",
                "x": 500.0, "y": 400.0, "font_size": 40.0, "text": "REF",
            },
        ))
        index = BoardGeometryIndex(ir)
        obstacle = next(item for item in index.obstacles if item.obstacle_id == "SILK-TEXT")
        self.assertEqual(obstacle.kind, "silkscreen")
        self.assertIsNotNone(obstacle.box)
        self.assertEqual(
            index.check_box(self.probe, "TopSilkscreen"), (False, ("FOREIGN_COPPER_COLLISION",)),
        )
        self.assertEqual(index.check_box(self.probe, "TopLayer"), (True, ()))


class PlacementStrategyTest(unittest.TestCase):
    def _testpoint_board(self) -> CircuitIR:
        return _board(
            nets=(RawNet(name="GND", id="net-gnd", pad_ids=("P0",)),),
            pads=(RawPad(
                id="P0", net="GND", layer="TopLayer", x=100.0, y=400.0,
                width=40.0, height=40.0, pad_type="TEST",
            ),),
            testpoints=(RawTestPoint(
                id="TP0", pad_id="P0", net="GND", layer="TopLayer",
                x=100.0, y=400.0, pad_type="TEST",
            ),),
        )

    def _exposed_pad_board(self) -> CircuitIR:
        return _board(
            nets=(
                RawNet(name="GND", id="net-gnd", pad_ids=("P1", "P4")),
                RawNet(name="SIG", id="net-sig"),
            ),
            pads=(
                RawPad(
                    id="P1", net="GND", layer="TopLayer", x=200.0, y=200.0,
                    width=20.0, height=20.0, hole_diameter=10.0, exposed=True,
                ),
                RawPad(
                    id="P2", net="GND", layer="TopLayer", x=400.0, y=200.0,
                    width=60.0, height=40.0, hole_diameter=10.0, exposed=False,
                ),
                RawPad(
                    id="P3", net="GND", layer="TopLayer", x=600.0, y=200.0,
                    width=20.0, height=20.0, exposed=True,
                ),
                RawPad(
                    id="P4", net="GND", layer="TopLayer", x=800.0, y=200.0,
                    width=40.0, height=20.0, exposed=True,
                ),
                RawPad(
                    id="P5", net="SIG", layer="TopLayer", x=600.0, y=600.0,
                    width=60.0, height=40.0, exposed=False,
                ),
                RawPad(
                    id="P6", net="SIG", layer="TopLayer", x=700.0, y=600.0,
                    width=20.0, height=20.0,
                ),
            ),
            tracks=(RawTrack(
                id="T2", net="SIG", layer="TopLayer",
                start=(100.0, 300.0), end=(300.0, 300.0), width=10.0,
            ),),
        )

    def _track_board(self) -> CircuitIR:
        return _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
        )

    def _congested_track_board(self) -> CircuitIR:
        return _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            pads=_obstacle_pads((140.0, 380.0), (340.0, 380.0), (460.0, 380.0)),
        )

    def test_l0_reuses_existing_testpoint_without_writes(self) -> None:
        ir = self._testpoint_board()
        placement = L0ExistingTestPointStrategy().plan(ir, _request(ir, "GND"))
        self.assertEqual(placement.warnings, ())
        self.assertIsNone(placement.write_plan)
        self.assertEqual(len(placement.candidates), 1)
        candidate = placement.candidates[0]
        self.assertEqual(candidate.level, "L0")
        self.assertEqual(candidate.object_ids, ("TP0", "P0"))
        self.assertEqual((candidate.x, candidate.y), (100.0, 400.0))

        report = plan_dft(ir, net_names=["GND"])
        self.assertIsNone(report.write_plan)
        self.assertEqual(report.refusals, ())
        self.assertEqual(len(report.decisions), 1)
        decision = report.decisions[0]
        self.assertEqual(decision.selected_level, "L0")
        self.assertEqual(decision.action, "reuse_l0")
        self.assertFalse(decision.requires_write)

    def test_l1_reuses_only_exposed_large_pads(self) -> None:
        ir = self._exposed_pad_board()
        placement = L1ExposedPadStrategy().plan(ir, _request(ir, "GND"))
        self.assertEqual(placement.warnings, ())
        self.assertIsNone(placement.write_plan)
        self.assertEqual(
            {candidate.object_ids[0] for candidate in placement.candidates}, {"P1", "P4"},
        )

        report = plan_dft(ir, net_names=["GND", "SIG"])
        decisions = {decision.net.name: decision for decision in report.decisions}
        self.assertEqual(decisions["GND"].selected_level, "L1")
        self.assertEqual(decisions["GND"].action, "reuse_l1")
        self.assertFalse(decisions["GND"].requires_write)
        self.assertEqual(decisions["GND"].candidate.object_ids, ("P1",))
        self.assertIn(decisions["SIG"].selected_level, ("L3", "L4"))
        self.assertTrue(decisions["SIG"].requires_write)
        self.assertEqual(report.refusals, ())

    def test_l1_skips_concealed_and_tiny_smd_pads(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            pads=(
                RawPad(
                    id="P5", net="SIG", layer="TopLayer", x=600.0, y=600.0,
                    width=60.0, height=40.0, exposed=False,
                ),
                RawPad(
                    id="P6", net="SIG", layer="TopLayer", x=700.0, y=600.0,
                    width=20.0, height=20.0, hole_diameter=0.0, exposed=True,
                ),
            ),
            tracks=(RawTrack(
                id="T3", net="SIG", layer="TopLayer",
                start=(200.0, 300.0), end=(400.0, 300.0), width=10.0,
            ),),
        )
        placement = L1ExposedPadStrategy().plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.candidates, ())
        self.assertEqual(placement.warnings, ("NO_ANCHOR_AVAILABLE",))

        report = plan_dft(ir, net_names=["SIG"])
        self.assertEqual(len(report.decisions), 1)
        decision = report.decisions[0]
        self.assertIn(decision.selected_level, ("L3", "L4"))
        self.assertTrue(decision.requires_write)
        self.assertNotEqual(decision.action, "reuse_l1")

    def test_l3_places_native_smd_test_pad_on_a_clean_track_endpoint(self) -> None:
        ir = self._track_board()
        placement = L3DirectTestPointStrategy().plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.warnings, ())
        self.assertEqual(len(placement.candidates), 1)
        candidate = placement.candidates[0]
        self.assertEqual(candidate.level, "L3")
        self.assertEqual(candidate.layer, "TopLayer")
        self.assertEqual((candidate.x, candidate.y), (100.0, 400.0))

        write = placement.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(len(write.testpoints), 1)
        point = write.testpoints[0]
        self.assertEqual(point.pad_type, "TEST")
        self.assertEqual(point.layer, "TopLayer")
        self.assertEqual(point.net, "SIG")
        self.assertEqual((point.x, point.y), (100.0, 400.0))
        self.assertEqual(write.tracks, ())
        self.assertEqual(write.silkscreen, ())
        self.assertEqual(DftGeometryConfig().pad_diameter_mil, 40.0)

        report = plan_dft(ir, net_names=["SIG"])
        decision = report.decisions[0]
        self.assertEqual(decision.selected_level, "L3")
        self.assertEqual(decision.action, "add_l3")
        self.assertTrue(decision.requires_write)
        self.assertIsNotNone(report.write_plan)

    def test_l3_uses_a_clean_track_midpoint_when_endpoints_are_congested(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            pads=_obstacle_pads((140.0, 380.0), (540.0, 380.0)),
        )
        placement = L3DirectTestPointStrategy().plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.warnings, ())
        self.assertEqual(len(placement.candidates), 1)
        candidate = placement.candidates[0]
        self.assertEqual((candidate.x, candidate.y), (300.0, 400.0))
        write = placement.write_plan
        self.assertIsNotNone(write)
        self.assertEqual((write.testpoints[0].x, write.testpoints[0].y), (300.0, 400.0))

    def test_l3_rejects_anchors_inside_a_pour(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig", pad_ids=("PO1",)),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            pours=(RawPour(
                id="PO1", net="SIG", layer="TopLayer",
                bounding_box=(0.0, 0.0, 1000.0, 800.0), clearance=0.0,
            ),),
        )
        placement = L3DirectTestPointStrategy().plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.candidates, ())
        self.assertIsNone(placement.write_plan)
        self.assertIn("POUR_COLLISION: SIG", placement.warnings)
        self.assertIn("NO_SAFE_SITE: SIG", placement.warnings)

    def test_l4_generates_a_short_stub_native_test_pad_and_silkscreen(self) -> None:
        ir = self._congested_track_board()
        request = _request(ir, "SIG")

        l3 = L3DirectTestPointStrategy().plan(ir, request)
        self.assertEqual(l3.candidates, ())
        self.assertIn("FOREIGN_COPPER_COLLISION: SIG", l3.warnings)

        placement = L4ShortStubTestPointStrategy().plan(ir, request)
        self.assertEqual(placement.warnings, ())
        self.assertEqual(len(placement.candidates), 1)
        candidate = placement.candidates[0]
        self.assertEqual(candidate.level, "L4")
        self.assertEqual((candidate.x, candidate.y), (100.0, 465.0))

        write = placement.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(len(write.testpoints), 1)
        point = write.testpoints[0]
        self.assertEqual(point.pad_type, "TEST")
        self.assertEqual(point.layer, "TopLayer")
        self.assertEqual((point.x, point.y), (100.0, 465.0))

        self.assertEqual(len(write.tracks), 1)
        stub = write.tracks[0]
        self.assertEqual(stub.layer, "TopLayer")
        self.assertEqual(stub.net, "SIG")
        self.assertEqual(stub.start, (100.0, 400.0))
        self.assertEqual(stub.end, (100.0, 465.0))
        self.assertEqual(stub.width, 10.0)

        self.assertEqual(len(write.silkscreen), 1)
        label = write.silkscreen[0]
        self.assertEqual(label.layer, "TopSilkscreen")
        self.assertEqual(label.height, 40.0)
        self.assertEqual((label.x, label.y), (100.0, 550.0))

        report = plan_dft(ir, net_names=["SIG"])
        decision = report.decisions[0]
        self.assertEqual(decision.selected_level, "L4")
        self.assertEqual(decision.action, "add_l4")
        self.assertTrue(decision.requires_write)

    def test_l4_refuses_when_every_silkscreen_site_collides(self) -> None:
        ir = self._congested_track_board()
        config = DftGeometryConfig(silk_box_half_w_mil=4000.0, silk_box_half_h_mil=4000.0)
        self.assertTrue(config.require_silkscreen)
        placement = L4ShortStubTestPointStrategy(config).plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.candidates, ())
        self.assertIsNone(placement.write_plan)
        self.assertIn("SILKSCREEN_COLLISION: SIG", placement.warnings)
        self.assertIn("NO_SAFE_SITE: SIG", placement.warnings)

    def test_l4_skips_silkscreen_when_it_is_not_required(self) -> None:
        ir = self._congested_track_board()
        config = DftGeometryConfig(
            silk_box_half_w_mil=4000.0, silk_box_half_h_mil=4000.0, require_silkscreen=False,
        )
        placement = L4ShortStubTestPointStrategy(config).plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.warnings, ())
        self.assertEqual(len(placement.candidates), 1)
        write = placement.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(write.silkscreen, ())
        self.assertEqual(len(write.tracks), 1)

    def test_l1_requires_explicit_exposure(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            pads=(
                RawPad(
                    id="PX1", net="SIG", layer="TopLayer", x=200.0, y=200.0,
                    width=60.0, height=40.0, hole_diameter=10.0,
                ),
                RawPad(
                    id="PX2", net="SIG", layer="TopLayer", x=400.0, y=200.0,
                    width=60.0, height=40.0, hole_diameter=10.0, exposed=True,
                ),
            ),
        )
        placement = L1ExposedPadStrategy().plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.warnings, ())
        self.assertEqual(
            {candidate.object_ids[0] for candidate in placement.candidates}, {"PX2"},
        )
        self.assertNotIn(
            "PX1", {pad_id for candidate in placement.candidates for pad_id in candidate.object_ids},
        )

        unknown = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            pads=(RawPad(
                id="PX3", net="SIG", layer="TopLayer", x=200.0, y=200.0,
                width=60.0, height=40.0, hole_diameter=10.0,
            ),),
        )
        refused = L1ExposedPadStrategy().plan(unknown, _request(unknown, "SIG"))
        self.assertEqual(refused.candidates, ())
        self.assertEqual(refused.warnings, ("NO_ANCHOR_AVAILABLE",))

    def test_existing_silkscreen_text_blocks_l4_labels_but_not_copper(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            opaque_records=(
                *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
                {
                    "id": "SILK-BLOCK", "layer": "TopSilkscreen", "kind": "string",
                    "x": 100.0, "y": 465.0, "font_size": 200.0, "text": "TPX",
                },
            ),
        )
        index = BoardGeometryIndex(ir)
        self.assertEqual(
            index.check_box(centered_box(100.0, 465.0, 20.0, 20.0), "TopLayer"), (True, ()),
        )
        self.assertEqual(
            index.check_box(centered_box(100.0, 550.0, 55.0, 35.0), "TopSilkscreen"),
            (False, ("FOREIGN_COPPER_COLLISION",)),
        )

        config = DftGeometryConfig(silk_distances_mil=(85.0,))
        placement = L4ShortStubTestPointStrategy(config).plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.candidates, ())
        self.assertIsNone(placement.write_plan)
        self.assertIn("SILKSCREEN_COLLISION: SIG", placement.warnings)
        self.assertIn("NO_SAFE_SITE: SIG", placement.warnings)

    def test_l3_write_plan_uses_the_configured_pad_diameter(self) -> None:
        ir = self._track_board()
        config = DftGeometryConfig(pad_diameter_mil=25.0)
        placement = L3DirectTestPointStrategy(config).plan(ir, _request(ir, "SIG"))
        self.assertEqual(placement.warnings, ())
        write = placement.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(write.pad_diameter_mil, 25.0)

        report = plan_dft(ir, net_names=["SIG"], config=config)
        combined = report.write_plan
        self.assertIsNotNone(combined)
        self.assertEqual(combined.pad_diameter_mil, 25.0)


class PlanDftTest(unittest.TestCase):
    def test_unknown_net_names_are_rejected(self) -> None:
        ir = _board(nets=(RawNet(name="GND", id="net-gnd"),))
        with self.assertRaisesRegex(ValueError, "Unknown net names: VCC"):
            plan_dft(ir, net_names=["VCC"])

    def test_partial_snapshot_allows_reuse_and_refuses_new_writes(self) -> None:
        ir = _board(
            completeness="partial",
            nets=(
                RawNet(name="GND", id="net-gnd", pad_ids=("P0",)),
                RawNet(name="VCC", id="net-vcc", pad_ids=("P1",)),
                RawNet(name="SIG", id="net-sig"),
            ),
            pads=(
                RawPad(
                    id="P0", net="GND", layer="TopLayer", x=100.0, y=400.0,
                    width=40.0, height=40.0, pad_type="TEST",
                ),
                RawPad(
                    id="P1", net="VCC", layer="TopLayer", x=300.0, y=400.0,
                    width=50.0, height=50.0, exposed=True,
                ),
            ),
            testpoints=(RawTestPoint(
                id="TP0", pad_id="P0", net="GND", layer="TopLayer",
                x=100.0, y=400.0, pad_type="TEST",
            ),),
            tracks=(RawTrack(
                id="T3", net="SIG", layer="TopLayer",
                start=(100.0, 100.0), end=(300.0, 100.0), width=10.0,
            ),),
        )
        report = plan_dft(ir, net_names=["GND", "VCC", "SIG"])
        self.assertIsNone(report.write_plan)
        self.assertTrue(all(
            decision.selected_level not in ("L3", "L4") for decision in report.decisions
        ))
        decisions = {decision.net.name: decision for decision in report.decisions}
        self.assertEqual(decisions["GND"].action, "reuse_l0")
        self.assertEqual(decisions["VCC"].action, "reuse_l1")
        self.assertFalse(decisions["GND"].requires_write)
        self.assertFalse(decisions["VCC"].requires_write)
        self.assertEqual(len(report.refusals), 1)
        refusal = report.refusals[0]
        self.assertEqual(refusal.net_name, "SIG")
        self.assertEqual(refusal.reason_code, "PARTIAL_SNAPSHOT")
        self.assertIn("PARTIAL_SNAPSHOT", refusal.detail_codes)
        self.assertEqual(refusal.attempted_levels, ("L0", "L1", "L3", "L4"))
        self.assertIn(
            "Partial snapshot: reuse is available; new copper writes are refused",
            report.warnings,
        )

    def test_net_selection_counts_pad_bindings_when_net_pad_ids_are_empty(self) -> None:
        ir = _board(
            nets=(
                RawNet(name="VIN", id="net-vin", pad_ids=()),
                RawNet(name="GND", id="net-gnd", pad_ids=()),
                RawNet(name="SINGLE", id="net-single", pad_ids=()),
            ),
            pads=(
                RawPad(
                    id="V1", net="VIN", layer="TopLayer", x=100.0, y=100.0,
                    width=60.0, height=60.0, exposed=True,
                ),
                RawPad(
                    id="V2", net="VIN", layer="TopLayer", x=200.0, y=100.0,
                    width=60.0, height=60.0, exposed=True,
                ),
                RawPad(
                    id="G1", net="GND", layer="TopLayer", x=100.0, y=300.0,
                    width=60.0, height=60.0, exposed=True,
                ),
                RawPad(
                    id="G2", net="GND", layer="TopLayer", x=200.0, y=300.0,
                    width=60.0, height=60.0, exposed=True,
                ),
                RawPad(
                    id="S1", net="SINGLE", layer="TopLayer", x=300.0, y=300.0,
                    width=60.0, height=60.0, exposed=True,
                ),
            ),
        )
        self.assertTrue(all(net.pad_ids == () for net in ir.nets))

        report = plan_dft(ir)
        self.assertEqual(report.selected_nets, ("VIN", "GND"))
        self.assertNotIn("SINGLE", report.selected_nets)
        self.assertEqual(report.refusals, ())
        decisions = {decision.net.name: decision for decision in report.decisions}
        self.assertEqual(set(decisions), {"VIN", "GND"})
        self.assertTrue(all(
            decision.selected_level == "L1" and decision.action == "reuse_l1"
            and not decision.requires_write
            for decision in decisions.values()
        ))
        self.assertIsNone(report.write_plan)

    def test_ratlines_refuse_new_writes(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            ratlines=(RawRatline(
                id="R1", net="SIG", start=(100.0, 400.0), end=(500.0, 400.0),
            ),),
        )
        report = plan_dft(ir, net_names=["SIG"])
        self.assertEqual(report.decisions, ())
        self.assertIsNone(report.write_plan)
        self.assertEqual(len(report.refusals), 1)
        refusal = report.refusals[0]
        self.assertEqual(refusal.reason_code, "UNROUTED_NET_HAS_RATLINES")
        self.assertIn("UNROUTED_NET_HAS_RATLINES", refusal.detail_codes)
        self.assertEqual(refusal.attempted_levels, ("L0", "L1", "L3", "L4"))

    def test_plan_reserves_writes_so_adjacent_nets_do_not_overlap(self) -> None:
        ir = _board(
            nets=(RawNet(name="N1", id="net-n1"), RawNet(name="N2", id="net-n2")),
            tracks=(
                RawTrack(
                    id="T1", net="N1", layer="TopLayer",
                    start=(100.0, 400.0), end=(300.0, 400.0), width=10.0,
                ),
                RawTrack(
                    id="T2", net="N2", layer="TopLayer",
                    start=(100.0, 450.0), end=(100.0, 600.0), width=10.0,
                ),
            ),
        )
        report = plan_dft(ir, net_names=["N2", "N1"])
        self.assertEqual(report.refusals, ())
        decisions = {decision.net.name: decision for decision in report.decisions}
        self.assertEqual(decisions["N1"].selected_level, "L3")
        self.assertEqual(decisions["N2"].selected_level, "L3")

        # Without the reserved N1 pad, N2 would accept its congested start anchor.
        self.assertEqual(
            (decisions["N2"].candidate.x, decisions["N2"].candidate.y), (100.0, 600.0),
        )
        self.assertNotEqual(
            (decisions["N2"].candidate.x, decisions["N2"].candidate.y), (100.0, 450.0),
        )
        write = report.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(len(write.testpoints), 2)
        boxes = [centered_box(point.x, point.y, 20.0) for point in write.testpoints]
        self.assertFalse(boxes_overlap(boxes[0], boxes[1]))

    def test_plan_keeps_l3_and_l4_writes_of_adjacent_nets_separate(self) -> None:
        ir = _board(
            nets=(RawNet(name="N1", id="net-n1"), RawNet(name="N2", id="net-n2")),
            tracks=(
                RawTrack(
                    id="T1", net="N1", layer="TopLayer",
                    start=(100.0, 100.0), end=(300.0, 100.0), width=10.0,
                ),
                RawTrack(
                    id="T2", net="N2", layer="TopLayer",
                    start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
                ),
            ),
            pads=_obstacle_pads((140.0, 380.0), (340.0, 380.0), (460.0, 380.0)),
        )
        report = plan_dft(ir, net_names=["N1", "N2"])
        self.assertEqual(report.refusals, ())
        decisions = {decision.net.name: decision for decision in report.decisions}
        self.assertEqual(decisions["N1"].selected_level, "L3")
        self.assertEqual(decisions["N2"].selected_level, "L4")

        write = report.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(len(write.testpoints), 2)
        self.assertEqual(len(write.tracks), 1)
        self.assertEqual(len(write.silkscreen), 1)
        direct = next(point for point in write.testpoints if point.net == "N1")
        stub_point = next(point for point in write.testpoints if point.net == "N2")
        self.assertNotEqual((direct.x, direct.y), (stub_point.x, stub_point.y))

        n1_box = centered_box(direct.x, direct.y, 20.0)
        n2_boxes = [
            centered_box(stub_point.x, stub_point.y, 20.0),
            *[segment_box(track.start, track.end, track.width / 2) for track in write.tracks],
            *[
                centered_box(label.x, label.y, 55.0, 35.0)
                for label in write.silkscreen
            ],
        ]
        for box in n2_boxes:
            self.assertFalse(boxes_overlap(n1_box, box))

    def test_unknown_pad_exposure_falls_back_to_a_write_strategy(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            pads=(RawPad(
                id="PX1", net="SIG", layer="TopLayer", x=800.0, y=200.0,
                width=60.0, height=40.0, hole_diameter=10.0,
            ),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
        )
        report = plan_dft(ir, net_names=["SIG"])
        self.assertEqual(len(report.decisions), 1)
        decision = report.decisions[0]
        self.assertIn(decision.selected_level, ("L3", "L4"))
        self.assertNotEqual(decision.action, "reuse_l1")
        self.assertTrue(decision.requires_write)
        self.assertIsNotNone(report.write_plan)

    def test_unknown_pad_exposure_without_reuse_or_write_anchor_is_refused(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            pads=(RawPad(
                id="PX1", net="SIG", layer="TopLayer", x=200.0, y=200.0,
                width=60.0, height=40.0, hole_diameter=10.0,
            ),),
        )
        report = plan_dft(ir, net_names=["SIG"], allowed_levels=("L1",))
        self.assertEqual(report.decisions, ())
        self.assertIsNone(report.write_plan)
        self.assertEqual(len(report.refusals), 1)
        refusal = report.refusals[0]
        self.assertEqual(refusal.net_name, "SIG")
        self.assertEqual(refusal.reason_code, "NO_ANCHOR_AVAILABLE")
        self.assertEqual(refusal.detail_codes, ("NO_ANCHOR_AVAILABLE",))
        self.assertEqual(refusal.attempted_levels, ("L1",))

        fallback = plan_dft(ir, net_names=["SIG"])
        self.assertEqual(len(fallback.decisions), 1)
        self.assertIn(fallback.decisions[0].selected_level, ("L3", "L4"))

    def test_configured_pad_diameter_shrinks_the_l3_clearance_envelope(self) -> None:
        ir = _board(
            nets=(RawNet(name="SIG", id="net-sig"),),
            tracks=(RawTrack(
                id="T1", net="SIG", layer="TopLayer",
                start=(100.0, 400.0), end=(500.0, 400.0), width=10.0,
            ),),
            pads=_obstacle_pads((145.0, 400.0)),
            pours=(RawPour(
                id="PO1", net="SIG", layer="TopLayer",
                bounding_box=(200.0, 380.0, 600.0, 420.0), clearance=0.0,
            ),),
        )
        request = _request(ir, "SIG")
        default_l3 = L3DirectTestPointStrategy().plan(ir, request)
        self.assertEqual(default_l3.candidates, ())
        self.assertIsNone(default_l3.write_plan)
        self.assertIn("FOREIGN_COPPER_COLLISION: SIG", default_l3.warnings)
        self.assertIn("POUR_COLLISION: SIG", default_l3.warnings)

        config = DftGeometryConfig(pad_diameter_mil=25.0)
        tight_l3 = L3DirectTestPointStrategy(config).plan(ir, request)
        self.assertEqual(tight_l3.warnings, ())
        self.assertEqual(len(tight_l3.candidates), 1)
        self.assertEqual((tight_l3.candidates[0].x, tight_l3.candidates[0].y), (100.0, 400.0))

        default_report = plan_dft(ir, net_names=["SIG"])
        self.assertEqual(len(default_report.decisions), 1)
        self.assertEqual(default_report.decisions[0].selected_level, "L4")
        self.assertIsNotNone(default_report.write_plan)

        report = plan_dft(ir, net_names=["SIG"], config=config)
        self.assertEqual(report.refusals, ())
        self.assertEqual(len(report.decisions), 1)
        decision = report.decisions[0]
        self.assertEqual(decision.selected_level, "L3")
        self.assertEqual((decision.candidate.x, decision.candidate.y), (100.0, 400.0))
        write = report.write_plan
        self.assertIsNotNone(write)
        self.assertEqual(write.pad_diameter_mil, 25.0)

    def test_default_registry_keeps_reserved_strategies_disabled(self) -> None:
        registry = default_strategy_registry()
        enabled = registry.list_enabled()
        self.assertEqual(
            {strategy.metadata.strategy_id for strategy in enabled},
            {
                "L0_existing_testpoint",
                "L1_exposed_pad",
                "L3_direct_testpoint",
                "L4_short_stub_testpoint",
            },
        )
        self.assertEqual(
            registry.list_enabled(levels=("L2", "L_EXT"), side="either", allow_pour_rebuild=True),
            (),
        )
        metadata = [
            strategy.metadata for strategy in registry.list_enabled(
                levels=("L0", "L1", "L2", "L3", "L4", "L_EXT"),
                side="either", allow_pour_rebuild=True,
            )
        ]
        self.assertFalse(any(item.level == "L2" for item in metadata))
        self.assertFalse(any(item.side == "bottom" for item in metadata))
        self.assertFalse(any(item.requires_pour_rebuild for item in metadata))
        self.assertFalse(registry.get("L2_via_mask_opening").metadata.enabled)
        self.assertFalse(registry.get("L_EXT_bottom_placement").metadata.enabled)
        self.assertFalse(registry.get("L_EXT_controlled_pour_rebuild").metadata.enabled)

    def test_copper_opaque_line_blocks_overlapping_site(self) -> None:
        ir = _board(
            opaque_records=(
                *_rectangle_lines(0.0, 0.0, 1000.0, 800.0),
                {
                    "id": "opaque-copper-line-1",
                    "kind": "line",
                    "layer": "TopLayer",
                    "start": [200.0, 200.0],
                    "end": [400.0, 200.0],
                    "width": 12.0,
                },
            ),
        )
        index = BoardGeometryIndex(ir)
        allowed, reasons = index.check_box(centered_box(300.0, 200.0, 30.0, 30.0), "TopLayer")
        self.assertFalse(allowed)
        self.assertIn("KEEPOUT_OR_FILL_COLLISION", reasons)
        clear_allowed, clear_reasons = index.check_box(centered_box(700.0, 500.0, 30.0, 30.0), "TopLayer")
        self.assertTrue(clear_allowed)
        self.assertEqual(clear_reasons, ())


if __name__ == "__main__":
    unittest.main()
