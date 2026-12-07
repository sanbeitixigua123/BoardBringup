"""Snapshot-bound DFT decisions, refusals and combined write plans."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import model_validator

from boardbringup.eda.ports import NetRef, ValidatedWritePlan
from boardbringup.ir.models import CircuitIR, Completeness, FrozenModel, IrNet

from .geometry import BoardGeometryIndex, DftGeometryConfig, centered_box, snap_grid
from .ports import DftCandidate, PlacementRequest, PlacementStrategy, StrategyLevel, StrategyRegistry
from .strategies import (
    L3DirectTestPointStrategy, L4ShortStubTestPointStrategy, _AXES, _matches_side, _track_anchors,
    default_strategy_registry, make_write_plan, reserve_write_plan,
)

RefusalReasonCode = Literal[
    "PARTIAL_SNAPSHOT", "UNKNOWN_NET", "UNROUTED_NET_HAS_RATLINES", "BOARD_OUTLINE_UNAVAILABLE",
    "STRATEGY_DISABLED_OR_NOT_ALLOWED", "POUR_COLLISION", "KEEPOUT_OR_FILL_COLLISION",
    "FOREIGN_COPPER_COLLISION", "OUTLINE_OR_CLEARANCE_COLLISION", "SILKSCREEN_COLLISION",
    "NO_ANCHOR_AVAILABLE", "NO_SAFE_SITE",
]
Action = Literal["reuse_l0", "reuse_l1", "add_l3", "add_l4"]


class NetRefusal(FrozenModel):
    """Evidence-bound explanation of a network without a safe candidate."""

    net_name: str
    snapshot_id: str
    reason_code: RefusalReasonCode
    message: str
    attempted_levels: tuple[StrategyLevel, ...] = ()
    detail_codes: tuple[RefusalReasonCode, ...] = ()
    evidence_ids: tuple[str, ...] = ()


class NetPlanDecision(FrozenModel):
    """One selected strategy and candidate per network."""

    net: NetRef
    selected_level: StrategyLevel
    action: Action
    candidate: DftCandidate
    requires_write: bool

    @model_validator(mode="after")
    def require_consistent_decision(self) -> NetPlanDecision:
        actions: dict[StrategyLevel, Action] = {"L0": "reuse_l0", "L1": "reuse_l1", "L3": "add_l3", "L4": "add_l4"}
        if self.net != self.candidate.net or self.selected_level != self.candidate.level:
            raise ValueError("Decision and candidate must refer to the same net and level")
        if actions.get(self.selected_level) != self.action or self.requires_write != (self.selected_level in ("L3", "L4")):
            raise ValueError("Decision action must match its strategy level")
        return self


class DftPlanReport(FrozenModel):
    """Deterministic planning output; native verification remains mandatory."""

    snapshot_id: str
    completeness: Completeness
    selected_nets: tuple[str, ...]
    decisions: tuple[NetPlanDecision, ...] = ()
    refusals: tuple[NetRefusal, ...] = ()
    write_plan: ValidatedWritePlan | None = None
    warnings: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_bound_report(self) -> DftPlanReport:
        if any(decision.net.snapshot_id != self.snapshot_id for decision in self.decisions):
            raise ValueError("Decision belongs to another snapshot")
        if any(refusal.snapshot_id != self.snapshot_id for refusal in self.refusals):
            raise ValueError("Refusal belongs to another snapshot")
        if self.write_plan is not None and (self.write_plan.snapshot_id != self.snapshot_id or self.completeness != "full"):
            raise ValueError("Write plan requires the same full snapshot")
        names = tuple(decision.net.name for decision in self.decisions) + tuple(refusal.net_name for refusal in self.refusals)
        if len(set(names)) != len(names) or set(names) != set(self.selected_nets) or len(set(self.selected_nets)) != len(self.selected_nets):
            raise ValueError("Each selected network requires exactly one outcome")
        return self


_REASON_PRIORITY: tuple[RefusalReasonCode, ...] = (
    "PARTIAL_SNAPSHOT", "UNROUTED_NET_HAS_RATLINES", "BOARD_OUTLINE_UNAVAILABLE",
    "STRATEGY_DISABLED_OR_NOT_ALLOWED", "POUR_COLLISION", "KEEPOUT_OR_FILL_COLLISION",
    "FOREIGN_COPPER_COLLISION", "OUTLINE_OR_CLEARANCE_COLLISION", "SILKSCREEN_COLLISION",
    "NO_ANCHOR_AVAILABLE", "NO_SAFE_SITE",
)
_REASONS: dict[str, RefusalReasonCode] = {code: code for code in (*_REASON_PRIORITY, "UNKNOWN_NET")}
_KNOWN_LEVELS: tuple[StrategyLevel, ...] = ("L0", "L1", "L2", "L3", "L4", "L_EXT")
_ACTIONS: dict[StrategyLevel, Action] = {"L0": "reuse_l0", "L1": "reuse_l1", "L3": "add_l3", "L4": "add_l4"}


def _net_priority(net: IrNet) -> tuple[int, str, str]:
    name = net.name.upper()
    role = (net.role or "").lower()
    if role == "power" or name.startswith(("VCC", "VDD", "VIN", "VBAT", "+", "3V", "5V", "12V")):
        priority = 0
    elif role == "ground" or name in ("GND", "AGND", "DGND", "PGND", "VSS"):
        priority = 1
    elif role == "reset" or "RESET" in name or "RST" in name:
        priority = 2
    elif role in ("comm", "communication") or any(token in name for token in ("SDA", "SCL", "UART", "TX", "RX", "SPI", "MISO", "MOSI", "CAN", "USB")):
        priority = 3
    else:
        priority = 4
    return priority, name, net.name


def _write_collisions(
    ir: CircuitIR, index: BoardGeometryIndex, candidate: DftCandidate, write: ValidatedWritePlan,
) -> tuple[RefusalReasonCode, ...]:
    """Apply shared geometry gates even to caller-provided strategy implementations."""
    net = candidate.net
    if ir.completeness != "full":
        return ("PARTIAL_SNAPSHOT",)
    if any(ratline.net == net.name for ratline in ir.ratlines):
        return ("UNROUTED_NET_HAS_RATLINES",)
    if not index.loops:
        return ("BOARD_OUTLINE_UNAVAILABLE",)
    if write.nets != (net,) or len(write.testpoints) != 1 or write.snapshot_id != ir.snapshot_id:
        raise ValueError("A selected write strategy must produce exactly one bound network and TEST pad")
    if write.pad_diameter_mil != index.config.pad_diameter_mil:
        raise ValueError("TEST pad diameter differs from the validated geometry contract")
    point = write.testpoints[0]
    if point.net != net.name or point.layer != "TopLayer" or (point.x, point.y) != (candidate.x, candidate.y):
        raise ValueError("Write point differs from its selected candidate")
    anchors = _track_anchors(ir, net.name, index.config)
    anchor_ids = frozenset(candidate.object_ids)
    occupied_ids = {pad.id for pad in ir.pads} | {track.id for track in ir.tracks} | {tp.id for tp in ir.testpoints}
    occupied_ids.update(item.obstacle_id for item in index.obstacles)
    created_ids = (point.id, point.pad_id, *(track.id for track in write.tracks), *(silk.id for silk in write.silkscreen))
    if len(set(created_ids)) != len(created_ids) or any(identifier in occupied_ids for identifier in created_ids):
        raise ValueError("Planned primitive identities collide with snapshot objects or reservations")
    if any(not item.startswith(ir.snapshot_id + ":") for item in write.evidence_ids):
        raise ValueError("Write evidence belongs to another snapshot")
    if candidate.level == "L3":
        if write.tracks or write.silkscreen or len(anchor_ids) != 1 or not any(
            anchor.object_id in anchor_ids and anchor.position == (point.x, point.y) for anchor in anchors
        ):
            raise ValueError("L3 requires one existing routed segment anchor")
        return index.check_box(centered_box(point.x, point.y, index.config.pad_diameter_mil / 2 + index.config.clearance_mil),
                               "TopLayer", allowed_ids=anchor_ids)[1]
    if candidate.level != "L4" or len(write.tracks) != 1 or len(anchor_ids) != 1:
        raise ValueError("L4 requires one short straight branch")
    track = write.tracks[0]
    if track.net != net.name or track.layer != "TopLayer" or track.end != (point.x, point.y) or track.width != index.config.track_width_mil:
        raise ValueError("L4 branch differs from the validated geometry contract")
    pad_anchors = tuple(pad for pad in ir.pads if pad.id in anchor_ids and pad.net == net.name
                        and pad.layer in ("TopLayer", "MultiLayer") and (pad.x, pad.y) == track.start)
    if not pad_anchors and not any(anchor.object_id in anchor_ids and anchor.position == track.start for anchor in anchors):
        raise ValueError("L4 branch has no bound copper anchor")
    if pad_anchors:
        directions = _AXES
        lengths = index.config.pad_anchor_stub_lengths_mil
    else:
        directions = next(anchor.directions for anchor in anchors if anchor.object_id in anchor_ids and anchor.position == track.start)
        lengths = index.config.stub_lengths_mil
    expected_ends = tuple(snap_grid(track.start[0] + dx * length, track.start[1] + dy * length, index.config.grid_mil)
                          for length in lengths for dx, dy in directions)
    if track.end not in expected_ends or track.end == track.start:
        raise ValueError("L4 branch exceeds the bounded short-stub search contract")
    allowed = anchor_ids | frozenset(pad.component_id for pad in pad_anchors if pad.component_id is not None)
    pad_reasons = index.check_box(centered_box(point.x, point.y, index.config.pad_diameter_mil / 2 + index.config.clearance_mil), "TopLayer")[1]
    track_reasons = index.check_segment_box(track.start, track.end, "TopLayer", width=track.width, allowed_ids=allowed)[1]
    reasons: list[RefusalReasonCode] = [*pad_reasons, *track_reasons]
    if index.config.require_silkscreen and len(write.silkscreen) != 1:
        reasons.append("SILKSCREEN_COLLISION")
    local = index.fork()
    reserve_write_plan(local, make_write_plan(
        ir.snapshot_id, (net,), (point,), (track,), (), write.evidence_ids,
        pad_diameter_mil=write.pad_diameter_mil,
    ))
    for silk in write.silkscreen:
        if silk.layer != "TopSilkscreen" or silk.height != index.config.silk_height_mil:
            raise ValueError("Silkscreen differs from the validated geometry contract")
        box = centered_box(silk.x, silk.y, index.config.silk_box_half_w_mil, index.config.silk_box_half_h_mil)
        if not local.check_box(box, silk.layer)[0]:
            reasons.append("SILKSCREEN_COLLISION")
        local.reserve_silkscreen(silk.id, box, silk.layer)
    return tuple(sorted(set(reasons)))


def plan_dft(
    ir: CircuitIR, *, net_names: Sequence[str] | None = None,
    allowed_levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4"),
    side: Literal["top", "bottom", "either"] = "top", prefer_reuse: bool = True,
    config: DftGeometryConfig | None = None, registry: StrategyRegistry | None = None,
) -> DftPlanReport:
    """Choose one safe probe per net, reserving each accepted write immediately."""
    if side not in ("top", "bottom", "either"):
        raise ValueError("Unknown placement side")
    if any(level not in _KNOWN_LEVELS for level in allowed_levels):
        raise ValueError("Unknown strategy level")
    nets_by_name = {net.name: net for net in ir.nets}
    if len(nets_by_name) != len(ir.nets):
        raise ValueError("Snapshot contains ambiguous network names")
    if net_names is None:
        pad_counts: dict[str, int] = {}
        for pad in ir.pads:
            if pad.net:
                pad_counts[pad.net] = pad_counts.get(pad.net, 0) + 1
        selected = tuple(
            net.name for net in sorted(ir.nets, key=_net_priority)
            if max(len(net.pad_ids), pad_counts.get(net.name, 0)) >= 2
        )
    else:
        if isinstance(net_names, str):
            raise ValueError("net_names must be a sequence of network names")
        unknown = sorted(set(net_names) - nets_by_name.keys())
        if unknown:
            raise ValueError("Unknown net names: " + ", ".join(unknown))
        selected = tuple(sorted(set(net_names), key=lambda name: _net_priority(nets_by_name[name])))
    geometry = config or DftGeometryConfig()
    index = BoardGeometryIndex(ir, geometry)
    strategies = registry if registry is not None else default_strategy_registry(geometry, board_index=index)
    levels: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4") if prefer_reuse else ("L3", "L4", "L0", "L1")
    order = tuple(level for level in levels if level in allowed_levels)
    enabled = strategies.list_enabled(levels=order, side=side)
    bound: list[PlacementStrategy] = []
    for strategy in enabled:
        if isinstance(strategy, (L3DirectTestPointStrategy, L4ShortStubTestPointStrategy)):
            bound.append(type(strategy)(geometry, board_index=index))
        else:
            bound.append(strategy)
    decisions: list[NetPlanDecision] = []
    refusals: list[NetRefusal] = []
    writes: list[ValidatedWritePlan] = []
    report_warnings = set(ir.warnings)
    evidence_ids: set[str] = set()
    for name in selected:
        net = nets_by_name[name]
        ref = NetRef(snapshot_id=ir.snapshot_id, name=name, id=net.id)
        evidence = (f"{ir.snapshot_id}:nets:{name}",)
        attempted: list[StrategyLevel] = []
        codes: set[RefusalReasonCode] = set()
        chosen: NetPlanDecision | None = None
        for level in order:
            matching = tuple(strategy for strategy in bound if strategy.metadata.level == level)
            if not matching:
                continue
            attempted.append(level)
            for strategy in matching:
                request = PlacementRequest(snapshot_id=ir.snapshot_id, nets=(ref,), allowed_levels=(level,), side=side)
                placement = strategy.plan(ir, request)
                if placement.snapshot_id != ir.snapshot_id:
                    raise ValueError("Strategy output belongs to another snapshot")
                for warning in placement.warnings:
                    code = _REASONS.get(warning.split(":", 1)[0])
                    if code is not None:
                        codes.add(code)
                    else:
                        report_warnings.add(warning)
                for candidate in placement.candidates:
                    if candidate.net != ref or candidate.strategy_id != strategy.metadata.strategy_id or candidate.level != level:
                        raise ValueError("Strategy output does not match the requested network and metadata")
                    if any(not item.startswith(ir.snapshot_id + ":") for item in candidate.evidence_ids):
                        raise ValueError("Candidate evidence belongs to another snapshot")
                    write = placement.write_plan
                    if level in ("L3", "L4"):
                        if write is None:
                            raise ValueError("Write strategy returned a candidate without structured writes")
                        collisions = _write_collisions(ir, index, candidate, write)
                        codes.update(collisions)
                        if collisions:
                            continue
                        reserve_write_plan(index, write)
                        writes.append(write)
                    elif write is not None:
                        raise ValueError("Reuse strategy must not request writes")
                    elif level == "L0" and not any(
                        point.net == name and point.id in candidate.object_ids and point.pad_id in candidate.object_ids
                        and point.layer == candidate.layer and (point.x, point.y) == (candidate.x, candidate.y)
                        and _matches_side(point.layer, side) for point in ir.testpoints
                    ):
                        raise ValueError("L0 candidate has no bound native testpoint")
                    elif level == "L1" and not any(
                        pad.net == name and pad.id in candidate.object_ids and pad.pad_type.upper() != "TEST"
                        and pad.exposed is True and _matches_side(pad.layer, side)
                        and (pad.hole_diameter > 0 or max(pad.width, pad.height) >= geometry.min_exposed_pad_size_mil)
                        and pad.layer == candidate.layer and (pad.x, pad.y) == (candidate.x, candidate.y)
                        for pad in ir.pads
                    ):
                        raise ValueError("L1 candidate has no bound exposed pad")
                    chosen = NetPlanDecision(net=ref, selected_level=level, action=_ACTIONS[level],
                                             candidate=candidate, requires_write=level in ("L3", "L4"))
                    break
                if chosen is not None:
                    break
            if chosen is not None:
                break
        evidence_ids.update(evidence)
        if chosen is not None:
            decisions.append(chosen)
            evidence_ids.update(chosen.candidate.evidence_ids)
        else:
            if not attempted:
                codes.add("STRATEGY_DISABLED_OR_NOT_ALLOWED")
            if not codes:
                codes.add("NO_SAFE_SITE")
            # Empty reuse candidates must not hide the actual write refusal.
            if "NO_ANCHOR_AVAILABLE" in codes and len(codes) > 1:
                primary_codes = codes - {"NO_ANCHOR_AVAILABLE"}
            else:
                primary_codes = codes
            reason = next((code for code in _REASON_PRIORITY if code in primary_codes), "NO_SAFE_SITE")
            ratline_evidence = tuple(f"{ir.snapshot_id}:ratlines:{item.id}" for item in ir.ratlines if item.net == name)
            refusals.append(NetRefusal(net_name=name, snapshot_id=ir.snapshot_id, reason_code=reason,
                                      message=f"No safe DFT candidate: {reason}", attempted_levels=tuple(attempted),
                                      detail_codes=tuple(sorted(codes)), evidence_ids=tuple(sorted((*evidence, *ratline_evidence)))))
            evidence_ids.update(ratline_evidence)
    combined = make_write_plan(
        ir.snapshot_id, tuple(net for write in writes for net in write.nets),
        tuple(point for write in writes for point in write.testpoints),
        tuple(track for write in writes for track in write.tracks),
        tuple(silk for write in writes for silk in write.silkscreen),
        tuple(item for write in writes for item in write.evidence_ids),
        pad_diameter_mil=geometry.pad_diameter_mil,
    ) if writes else None
    if ir.completeness == "partial":
        report_warnings.add("Partial snapshot: reuse is available; new copper writes are refused")
    if combined is not None:
        report_warnings.add("Planned writes require native save, reopen, ratline, complete DRC and export verification")
        evidence_ids.update(combined.evidence_ids)
    return DftPlanReport(snapshot_id=ir.snapshot_id, completeness=ir.completeness, selected_nets=selected,
                         decisions=tuple(decisions), refusals=tuple(refusals), write_plan=combined,
                         warnings=tuple(sorted(report_warnings)), evidence_ids=tuple(sorted(evidence_ids)))
