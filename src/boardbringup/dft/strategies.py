"""Reusable probes and bounded top-side TEST placement strategies."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from math import hypot
from typing import Literal

from boardbringup.eda.ports import NetRef, SilkscreenWrite, ValidatedWritePlan
from boardbringup.ir.models import CircuitIR, Coordinate, IrPad, IrTestPoint, IrTrack

from .geometry import (
    BoardGeometryIndex, CollisionReason, DftGeometryConfig, centered_box, snap_grid,
)
from .ports import (
    DftCandidate, PlacementPlan, PlacementRequest, StrategyMetadata, StrategyRegistry,
)

Side = Literal["top", "bottom", "either"]


def _matches_side(layer: str, side: Side) -> bool:
    if layer in ("MultiLayer", "12"):
        return True
    return layer in ({"top": ("TopLayer", "1"), "bottom": ("BottomLayer", "2"),
                      "either": ("TopLayer", "BottomLayer", "1", "2")}[side])


def _validate_request(ir: CircuitIR, request: PlacementRequest, metadata: StrategyMetadata) -> tuple[str, ...]:
    if request.snapshot_id != ir.snapshot_id:
        raise ValueError("Placement request belongs to another snapshot")
    nets = {net.name: net for net in ir.nets}
    for ref in request.nets:
        if ref.name not in nets or (ref.id is not None and ref.id != nets[ref.name].id):
            raise ValueError(f"Requested net is not bound to the snapshot: {ref.name}")
    if not metadata.enabled or metadata.level not in request.allowed_levels or (
        request.side != "either" and metadata.side not in (request.side, "either")
    ) or (metadata.requires_pour_rebuild and not request.allow_pour_rebuild):
        return ("STRATEGY_DISABLED_OR_NOT_ALLOWED",)
    return ()


def _evidence(ir: CircuitIR, collection: str, object_id: str) -> str:
    return f"{ir.snapshot_id}:{collection}:{object_id}"


def _candidate(
    ir: CircuitIR, metadata: StrategyMetadata, net: NetRef, object_ids: tuple[str, ...],
    evidence: tuple[str, ...], layer: str, position: Coordinate,
) -> DftCandidate:
    payload = json.dumps((ir.snapshot_id, metadata.strategy_id, net.name, object_ids, position), separators=(",", ":"))
    return DftCandidate(
        option_id="dft-option-" + sha256(payload.encode("utf-8")).hexdigest()[:16],
        snapshot_id=ir.snapshot_id, strategy_id=metadata.strategy_id, level=metadata.level,
        net=net, object_ids=object_ids, evidence_ids=tuple(sorted(set(evidence))),
        layer=layer, x=position[0], y=position[1],
    )


def make_write_plan(
    snapshot_id: str, nets: tuple[NetRef, ...], testpoints: tuple[IrTestPoint, ...],
    tracks: tuple[IrTrack, ...], silkscreen: tuple[SilkscreenWrite, ...], evidence_ids: tuple[str, ...],
    pad_diameter_mil: float = 40.0,
) -> ValidatedWritePlan:
    """Hash canonical, ordered structured writes without executable payloads."""
    plan = ValidatedWritePlan(
        plan_id="pending", snapshot_id=snapshot_id,
        nets=tuple(sorted(set(nets), key=lambda net: (net.name, net.id or ""))),
        testpoints=tuple(sorted(testpoints, key=lambda point: point.id)),
        tracks=tuple(sorted(tracks, key=lambda track: track.id)),
        silkscreen=tuple(sorted(silkscreen, key=lambda silk: silk.id)),
        evidence_ids=tuple(sorted(set(evidence_ids))), pad_diameter_mil=pad_diameter_mil,
    )
    canonical = json.dumps(plan.model_dump(mode="json", exclude={"plan_id"}),
                           sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return plan.model_copy(update={"plan_id": "dft-" + sha256(canonical.encode("ascii")).hexdigest()[:16]})


def reserve_write_plan(index: BoardGeometryIndex, plan: ValidatedWritePlan) -> None:
    """Reserve physical writes after a candidate is selected."""
    for point in plan.testpoints:
        index.reserve_pad(IrPad(
            id=point.pad_id, net=point.net, layer=point.layer, x=point.x, y=point.y,
            width=plan.pad_diameter_mil, height=plan.pad_diameter_mil,
            shape="ROUND", pad_type="TEST", exposed=True,
        ))
    for track in plan.tracks:
        index.reserve_track(track)
    for silk in plan.silkscreen:
        index.reserve_silkscreen(silk.id, centered_box(
            silk.x, silk.y, index.config.silk_box_half_w_mil, index.config.silk_box_half_h_mil,
        ), silk.layer)


class L0ExistingTestPointStrategy:
    """Reuse snapshot-native TEST pads without requesting writes."""

    metadata = StrategyMetadata(strategy_id="L0_existing_testpoint", level="L0", enabled=True, side="either")

    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan:
        warnings = _validate_request(ir, request, self.metadata)
        if warnings:
            return PlacementPlan(snapshot_id=ir.snapshot_id, warnings=warnings)
        refs = {net.name: net for net in request.nets}
        candidates = tuple(
            _candidate(ir, self.metadata, refs[point.net], (point.id, point.pad_id),
                       (_evidence(ir, "testpoints", point.id), _evidence(ir, "pads", point.pad_id)),
                       point.layer, (point.x, point.y))
            for point in sorted(ir.testpoints, key=lambda point: (point.net, point.id, point.pad_id))
            if point.net in refs and _matches_side(point.layer, request.side)
        )
        return PlacementPlan(snapshot_id=ir.snapshot_id, candidates=candidates,
                             warnings=() if candidates else ("NO_ANCHOR_AVAILABLE",))


class L1ExposedPadStrategy:
    """Reuse accessible ordinary pads, preferring drill reach and area."""

    metadata = StrategyMetadata(strategy_id="L1_exposed_pad", level="L1", enabled=True, side="either")

    def __init__(self, config: DftGeometryConfig | None = None) -> None:
        self.config = config or DftGeometryConfig()

    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan:
        warnings = _validate_request(ir, request, self.metadata)
        if warnings:
            return PlacementPlan(snapshot_id=ir.snapshot_id, warnings=warnings)
        refs = {net.name: net for net in request.nets}
        candidates = tuple(
            _candidate(ir, self.metadata, refs[pad.net], (pad.id,),
                       (_evidence(ir, "pads", pad.id),), pad.layer, (pad.x, pad.y))
            for pad in sorted(ir.pads, key=lambda pad: (-(pad.hole_diameter > 0), -pad.width * pad.height, pad.id))
            if pad.net is not None and pad.net in refs and pad.pad_type.upper() != "TEST"
            and pad.exposed is True and _matches_side(pad.layer, request.side)
            and (pad.hole_diameter > 0 or max(pad.width, pad.height) >= self.config.min_exposed_pad_size_mil)
        )
        return PlacementPlan(snapshot_id=ir.snapshot_id, candidates=candidates,
                             warnings=() if candidates else ("NO_ANCHOR_AVAILABLE",))


@dataclass(frozen=True)
class _Anchor:
    object_id: str
    collection: str
    position: Coordinate
    directions: tuple[Coordinate, ...]
    owner_id: str | None = None


_AXES: tuple[Coordinate, ...] = ((0.0, 1.0), (1.0, 0.0), (0.0, -1.0), (-1.0, 0.0))


def _track_anchors(ir: CircuitIR, net: str, config: DftGeometryConfig) -> tuple[_Anchor, ...]:
    anchors: list[_Anchor] = []
    for track in sorted(ir.tracks, key=lambda track: track.id):
        if track.net != net or track.layer != "TopLayer":
            continue
        dx, dy = track.end[0] - track.start[0], track.end[1] - track.start[1]
        length = hypot(dx, dy)
        if length == 0:
            continue
        perpendicular = (-dy / length, dx / length)
        directions = tuple(dict.fromkeys((perpendicular, (-perpendicular[0], -perpendicular[1]), *_AXES)))
        positions = tuple(dict.fromkeys(snap_grid(x, y, config.grid_mil) for x, y in (
            track.start, track.end, ((track.start[0] + track.end[0]) / 2, (track.start[1] + track.end[1]) / 2),
        )))
        # Snapping must not move a tiny or narrow segment's anchor off its copper.
        for position in positions:
            t = ((position[0] - track.start[0]) * dx + (position[1] - track.start[1]) * dy) / (length * length)
            t = max(0.0, min(1.0, t))
            distance = hypot(position[0] - track.start[0] - t * dx, position[1] - track.start[1] - t * dy)
            if distance <= track.width / 2:
                anchors.append(_Anchor(track.id, "tracks", position, directions))
    return tuple(anchors)


class _GeometryStrategy:
    metadata: StrategyMetadata

    def __init__(
        self, config: DftGeometryConfig | None = None, *, board_index: BoardGeometryIndex | None = None,
    ) -> None:
        self.config = config or (board_index.config if board_index is not None else DftGeometryConfig())
        if board_index is not None and board_index.config != self.config:
            raise ValueError("Geometry index and strategy configurations differ")
        self.board_index = board_index

    def _index(self, ir: CircuitIR) -> BoardGeometryIndex:
        if self.board_index is not None:
            if self.board_index.ir != ir:
                raise ValueError("Geometry index belongs to another snapshot")
            return self.board_index.fork()
        return BoardGeometryIndex(ir, self.config)

    def _preconditions(self, ir: CircuitIR, net: NetRef, index: BoardGeometryIndex) -> tuple[str, ...]:
        if ir.completeness != "full":
            return ("PARTIAL_SNAPSHOT",)
        if any(ratline.net == net.name for ratline in ir.ratlines):
            return ("UNROUTED_NET_HAS_RATLINES",)
        if not index.loops:
            return ("BOARD_OUTLINE_UNAVAILABLE",)
        return ()

    def _point(self, ir: CircuitIR, candidate: DftCandidate) -> IrTestPoint:
        if candidate.x is None or candidate.y is None:
            raise ValueError("Write candidate requires a coordinate")
        identifier = candidate.option_id.removeprefix("dft-option-")
        occupied = {item.id for item in ir.pads} | {item.id for item in ir.testpoints}
        pad_id = "dft-pad-" + identifier
        point_id = "dft-tp-" + identifier
        if pad_id in occupied or point_id in occupied:
            raise ValueError("Generated primitive identity already exists")
        return IrTestPoint(id=point_id, pad_id=pad_id, net=candidate.net.name, layer="TopLayer",
                           x=candidate.x, y=candidate.y, pad_type="TEST")

    def _find(
        self, ir: CircuitIR, net: NetRef, index: BoardGeometryIndex,
    ) -> tuple[DftCandidate | None, ValidatedWritePlan | None, tuple[str, ...]]:
        raise NotImplementedError

    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan:
        warnings = _validate_request(ir, request, self.metadata)
        if warnings:
            return PlacementPlan(snapshot_id=ir.snapshot_id, warnings=warnings)
        index = self._index(ir)
        candidates: list[DftCandidate] = []
        writes: list[ValidatedWritePlan] = []
        diagnostics: list[str] = []
        for net in sorted(set(request.nets), key=lambda net: net.name):
            preconditions = self._preconditions(ir, net, index)
            if preconditions:
                diagnostics.extend(f"{code}: {net.name}" for code in preconditions)
                continue
            candidate, write, reasons = self._find(ir, net, index)
            diagnostics.extend(f"{code}: {net.name}" for code in reasons)
            if candidate is not None and write is not None:
                candidates.append(candidate)
                writes.append(write)
                reserve_write_plan(index, write)
        combined = make_write_plan(
            ir.snapshot_id, tuple(net for write in writes for net in write.nets),
            tuple(point for write in writes for point in write.testpoints),
            tuple(track for write in writes for track in write.tracks),
            tuple(silk for write in writes for silk in write.silkscreen),
            tuple(evidence for write in writes for evidence in write.evidence_ids),
            pad_diameter_mil=self.config.pad_diameter_mil,
        ) if writes else None
        return PlacementPlan(snapshot_id=ir.snapshot_id, candidates=tuple(candidates),
                             write_plan=combined, warnings=tuple(sorted(set(diagnostics))))


class L3DirectTestPointStrategy(_GeometryStrategy):
    """Place a TEST pad on one routed top-layer segment only."""

    metadata = StrategyMetadata(strategy_id="L3_direct_testpoint", level="L3", enabled=True)

    def _find(
        self, ir: CircuitIR, net: NetRef, index: BoardGeometryIndex,
    ) -> tuple[DftCandidate | None, ValidatedWritePlan | None, tuple[str, ...]]:
        anchors = _track_anchors(ir, net.name, self.config)
        if not anchors:
            return None, None, ("NO_ANCHOR_AVAILABLE",)
        reasons: set[CollisionReason] = set()
        for anchor in anchors:
            box = centered_box(*anchor.position, self.config.pad_diameter_mil / 2 + self.config.clearance_mil)
            clear, collisions = index.check_box(box, "TopLayer", allowed_ids=frozenset((anchor.object_id,)))
            reasons.update(collisions)
            if not clear:
                continue
            candidate = _candidate(ir, self.metadata, net, (anchor.object_id,),
                                   (_evidence(ir, "tracks", anchor.object_id),), "TopLayer", anchor.position)
            point = self._point(ir, candidate)
            write = make_write_plan(ir.snapshot_id, (net,), (point,), (), (), candidate.evidence_ids,
                                    pad_diameter_mil=self.config.pad_diameter_mil)
            return candidate, write, ()
        return None, None, (*sorted(reasons), "NO_SAFE_SITE")


class L4ShortStubTestPointStrategy(_GeometryStrategy):
    """Add one straight branch and an optional clear top silkscreen label."""

    metadata = StrategyMetadata(strategy_id="L4_short_stub_testpoint", level="L4", enabled=True)

    def _silkscreen(self, index: BoardGeometryIndex, point: IrTestPoint) -> SilkscreenWrite | None:
        label_index = len(index.ir.testpoints) + index.reserved_testpoint_count
        for distance in self.config.silk_distances_mil:
            for dx, dy in _AXES:
                x, y = snap_grid(point.x + dx * distance, point.y + dy * distance, self.config.grid_mil)
                box = centered_box(x, y, self.config.silk_box_half_w_mil, self.config.silk_box_half_h_mil)
                if index.check_box(box, "TopSilkscreen")[0]:
                    return SilkscreenWrite(id=point.id + "-silk", text=f"TP{label_index}", layer="TopSilkscreen",
                                           x=x, y=y, height=self.config.silk_height_mil)
        return None

    def _find(
        self, ir: CircuitIR, net: NetRef, index: BoardGeometryIndex,
    ) -> tuple[DftCandidate | None, ValidatedWritePlan | None, tuple[str, ...]]:
        anchors = (*_track_anchors(ir, net.name, self.config), *(
            _Anchor(pad.id, "pads", (pad.x, pad.y), _AXES, pad.component_id)
            for pad in sorted(ir.pads, key=lambda pad: pad.id)
            if pad.net == net.name and pad.layer in ("TopLayer", "MultiLayer")
        ))
        if not anchors:
            return None, None, ("NO_ANCHOR_AVAILABLE",)
        reasons: set[str] = set()
        for anchor in anchors:
            lengths = self.config.pad_anchor_stub_lengths_mil if anchor.collection == "pads" else self.config.stub_lengths_mil
            for length in lengths:
                for dx, dy in anchor.directions:
                    x, y = snap_grid(anchor.position[0] + dx * length, anchor.position[1] + dy * length, self.config.grid_mil)
                    clear_pad, pad_collisions = index.check_box(centered_box(
                        x, y, self.config.pad_diameter_mil / 2 + self.config.clearance_mil,
                    ), "TopLayer")
                    allowed = frozenset((anchor.object_id,)) | (frozenset((anchor.owner_id,)) if anchor.owner_id else frozenset())
                    clear_track, track_collisions = index.check_segment_box(anchor.position, (x, y), "TopLayer", allowed_ids=allowed)
                    reasons.update((*pad_collisions, *track_collisions))
                    if not clear_pad or not clear_track:
                        continue
                    evidence = (_evidence(ir, anchor.collection, anchor.object_id),)
                    if anchor.owner_id:
                        evidence += (_evidence(ir, "components", anchor.owner_id),)
                    candidate = _candidate(ir, self.metadata, net, (anchor.object_id,), evidence, "TopLayer", (x, y))
                    point = self._point(ir, candidate)
                    track = IrTrack(id=point.id + "-stub", net=net.name, layer="TopLayer",
                                    start=anchor.position, end=(x, y), width=self.config.track_width_mil)
                    write = make_write_plan(
                        ir.snapshot_id, (net,), (point,), (track,), (), evidence,
                        pad_diameter_mil=self.config.pad_diameter_mil,
                    )
                    if self.config.require_silkscreen:
                        local = index.fork()
                        reserve_write_plan(local, write)
                        label = self._silkscreen(local, point)
                        if label is None:
                            reasons.add("SILKSCREEN_COLLISION")
                            continue
                        write = make_write_plan(
                            ir.snapshot_id, (net,), (point,), (track,), (label,), evidence,
                            pad_diameter_mil=self.config.pad_diameter_mil,
                        )
                    return candidate, write, ()
        return None, None, (*sorted(reasons), "NO_SAFE_SITE")


class _DisabledStrategy:
    metadata: StrategyMetadata

    def plan(self, ir: CircuitIR, request: PlacementRequest) -> PlacementPlan:
        _validate_request(ir, request, self.metadata)
        return PlacementPlan(snapshot_id=ir.snapshot_id, warnings=("STRATEGY_DISABLED_OR_NOT_ALLOWED",))


class L2ViaMaskOpeningStrategy(_DisabledStrategy):
    """Reserved via mask opening extension."""

    metadata = StrategyMetadata(strategy_id="L2_via_mask_opening", level="L2")


class BottomSidePlacementStrategy(_DisabledStrategy):
    """Reserved bottom-side placement extension."""

    metadata = StrategyMetadata(strategy_id="L_EXT_bottom_placement", level="L_EXT", side="bottom")


class ControlledPourRebuildStrategy(_DisabledStrategy):
    """Reserved controlled pour rebuild extension."""

    metadata = StrategyMetadata(strategy_id="L_EXT_controlled_pour_rebuild", level="L_EXT", requires_pour_rebuild=True)


def default_strategy_registry(
    config: DftGeometryConfig | None = None, *, board_index: BoardGeometryIndex | None = None,
) -> StrategyRegistry:
    """Register the four V1 strategies and disabled future slots."""
    geometry = config or (board_index.config if board_index is not None else DftGeometryConfig())
    registry = StrategyRegistry()
    registry.register(L0ExistingTestPointStrategy())
    registry.register(L1ExposedPadStrategy(geometry))
    registry.register(L3DirectTestPointStrategy(geometry, board_index=board_index))
    registry.register(L4ShortStubTestPointStrategy(geometry, board_index=board_index))
    registry.register(L2ViaMaskOpeningStrategy())
    registry.register(BottomSidePlacementStrategy())
    registry.register(ControlledPourRebuildStrategy())
    return registry
