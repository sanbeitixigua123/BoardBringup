"""Conservative mil-space geometry for deterministic DFT placement."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, radians, sin, tan
from typing import Literal

from pydantic import Field, field_validator

from boardbringup.ir.models import CircuitIR, Coordinate, FrozenModel, IrPad, IrTrack

Box = tuple[float, float, float, float]
Loops = tuple[tuple[Coordinate, ...], ...]
ObstacleKind = Literal[
    "pad", "track", "via", "pour", "poured_region", "fill", "region",
    "opaque_copper", "silkscreen",
]
CollisionReason = Literal[
    "BOARD_OUTLINE_UNAVAILABLE", "OUTLINE_OR_CLEARANCE_COLLISION", "POUR_COLLISION",
    "KEEPOUT_OR_FILL_COLLISION", "FOREIGN_COPPER_COLLISION",
]


class DftGeometryConfig(FrozenModel):
    """Placement dimensions and clearances in mil."""

    pad_diameter_mil: float = Field(default=40.0, gt=0)
    track_width_mil: float = Field(default=10.0, gt=0)
    clearance_mil: float = Field(default=15.0, ge=0)
    min_exposed_pad_size_mil: float = Field(default=30.0, ge=0)
    stub_lengths_mil: tuple[float, ...] = (65.0, 95.0, 125.0)
    pad_anchor_stub_lengths_mil: tuple[float, ...] = (80.0, 110.0, 140.0)
    silk_distances_mil: tuple[float, ...] = (85.0, 105.0, 130.0)
    silk_box_half_w_mil: float = Field(default=55.0, gt=0)
    silk_box_half_h_mil: float = Field(default=35.0, gt=0)
    silk_height_mil: float = Field(default=40.0, gt=0)
    grid_mil: float = Field(default=0.1, gt=0)
    grid_eps_mil: float = Field(default=0.11, gt=0)
    require_silkscreen: bool = True

    @field_validator("stub_lengths_mil", "pad_anchor_stub_lengths_mil", "silk_distances_mil")
    @classmethod
    def positive_distances(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if not value or any(not isfinite(item) or item <= 0 for item in value):
            raise ValueError("Search distances must be nonempty, finite and positive")
        return tuple(sorted(set(value)))


def snap_grid(x: float, y: float, grid_mil: float = 0.1) -> Coordinate:
    """Snap coordinates to a positive grid, without signed zero."""
    if not all(isfinite(value) for value in (x, y, grid_mil)) or grid_mil <= 0:
        raise ValueError("Coordinates must be finite and grid must be positive")
    sx = round(round(x / grid_mil) * grid_mil, 12)
    sy = round(round(y / grid_mil) * grid_mil, 12)
    return (0.0 if sx == 0 else sx, 0.0 if sy == 0 else sy)


def _mapping(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {key: item for key, item in value.items() if isinstance(key, str)}
    return {}


def _items(value: object) -> tuple[object, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else ()


def _number(value: object) -> float | None:
    if isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def _point(value: object) -> Coordinate | None:
    data = _mapping(value)
    items = _items(value)
    if data:
        x, y = _number(data.get("x", data.get("X"))), _number(data.get("y", data.get("Y")))
    elif len(items) == 2:
        x, y = _number(items[0]), _number(items[1])
    else:
        return None
    return (x, y) if x is not None and y is not None else None


def _endpoint(data: Mapping[str, object], name: str) -> Coordinate | None:
    point = _point(data.get(name, data.get(name.capitalize())))
    if point is not None:
        return point
    prefix = name.capitalize()
    x, y = _number(data.get(prefix + "X")), _number(data.get(prefix + "Y"))
    return (x, y) if x is not None and y is not None else None


def _arc(start: Coordinate, end: Coordinate, angle: float | None) -> tuple[Coordinate, ...]:
    if not angle:
        return (start, end)
    if abs(angle) >= 360 or hypot(end[0] - start[0], end[1] - start[1]) == 0:
        return ()
    sweep = radians(angle)
    dx, dy = end[0] - start[0], end[1] - start[1]
    factor = 1 / (2 * tan(sweep / 2))
    cx, cy = (start[0] + end[0]) / 2 - dy * factor, (start[1] + end[1]) / 2 + dx * factor
    radius = hypot(start[0] - cx, start[1] - cy)
    initial = atan2(start[1] - cy, start[0] - cx)
    return (start, *(
        (cx + radius * cos(initial + sweep * index / 16),
         cy + radius * sin(initial + sweep * index / 16))
        for index in range(1, 16)
    ), end)


def _paths(value: object) -> Loops:
    """Read explicit points or native R/M/L/ARC/Z commands."""
    data = _mapping(value)
    if data:
        for key in ("Polygon", "Polyline", "Points", "Vertices", "Path", "source"):
            if key in data:
                return _paths(data[key])
        return ()
    items = _items(value)
    if not items:
        return ()
    if isinstance(items[0], str) and items[0].upper() == "R":
        dimensions = tuple(_number(item) for item in items[1:5])
        if len(dimensions) != 4:
            return ()
        x, y, w, h = dimensions
        if x is None or y is None or w is None or h is None or w <= 0 or h <= 0:
            return ()
        # Native rotated rectangle pivots are not verified for outline containment.
        if len(items) > 5 and _number(items[5]) != 0:
            return ()
        return (((x, y), (x + w, y), (x + w, y - h), (x, y - h), (x, y)),)
    points = tuple(_point(item) for item in items)
    if all(point is not None for point in points):
        return (tuple(point for point in points if point is not None),)
    # Nested paths are common in native polygon sources.
    if all(isinstance(item, (list, tuple, Mapping)) for item in items):
        nested = tuple(_paths(item) for item in items)
        return tuple(path for group in nested for path in group) if all(nested) else ()
    result: list[tuple[Coordinate, ...]] = []
    current: list[Coordinate] = []
    index = 0
    while index < len(items):
        token = items[index]
        vertex = _point(token)
        if vertex is not None:
            current.append(vertex)
            index += 1
            continue
        if _number(token) is not None and index + 1 < len(items):
            x, y = _number(token), _number(items[index + 1])
            if x is None or y is None:
                return ()
            current.append((x, y))
            index += 2
            continue
        if not isinstance(token, str):
            return ()
        command = token.upper()
        if command == "Z":
            if not current:
                return ()
            if current[-1] != current[0]:
                current.append(current[0])
            result.append(tuple(current))
            current = []
            index += 1
            continue
        count = 3 if command == "ARC" else 2
        if command in ("M", "L") and index + 1 < len(items):
            vertex = _point(items[index + 1])
            if vertex is not None:
                if command == "M":
                    if current:
                        result.append(tuple(current))
                    current = [vertex]
                elif current:
                    current.append(vertex)
                else:
                    return ()
                index += 2
                continue
        if command not in ("M", "L", "ARC") or index + count >= len(items):
            return ()
        values = tuple(_number(item) for item in items[index + 1:index + count + 1])
        if any(item is None for item in values):
            return ()
        if command == "ARC":
            # Native ARC uses angle, end-x, end-y.
            angle, x, y = values
        else:
            x, y = values
            angle = None
        if x is None or y is None:
            return ()
        if command == "M":
            if current:
                result.append(tuple(current))
            current = [(x, y)]
        elif not current:
            return ()
        elif command == "ARC":
            arc = _arc(current[-1], (x, y), angle)
            if not arc:
                return ()
            current.extend(arc[1:])
        else:
            current.append((x, y))
        index += count + 1
    if current:
        result.append(tuple(current))
    return tuple(result)


def _record_paths(record: Mapping[str, object]) -> Loops:
    state = _mapping(record.get("state"))
    kind = record.get("kind")
    if kind == "polyline":
        return _paths(state or record)
    start = _endpoint(record, "start") or _endpoint(state, "start")
    end = _endpoint(record, "end") or _endpoint(state, "end")
    if start is None or end is None:
        return ()
    if kind == "arc":
        raw_angle = state.get("ArcAngle", record.get("ArcAngle"))
        angle = _number(raw_angle)
        if raw_angle is not None and angle is None:
            return ()
        path = _arc(start, end, angle)
        return (path,) if path else ()
    return ((start, end),) if kind == "line" else ()


def _near(a: Coordinate, b: Coordinate, eps: float) -> bool:
    return hypot(a[0] - b[0], a[1] - b[1]) <= eps


def _cross(a: Coordinate, b: Coordinate, c: Coordinate) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(a: Coordinate, b: Coordinate, c: Coordinate, d: Coordinate) -> bool:
    if not boxes_overlap(segment_box(a, b, 0), segment_box(c, d, 0)):
        return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def _canonical_loop(path: Sequence[Coordinate]) -> tuple[Coordinate, ...]:
    vertices = tuple(path[:-1])
    offset = min(range(len(vertices)), key=vertices.__getitem__)
    forward = vertices[offset:] + vertices[:offset]
    reverse = (forward[0], *reversed(forward[1:]))
    chosen = min(forward, reverse)
    return (*chosen, chosen[0])


def extract_board_outline(ir: CircuitIR, *, grid_eps: float = 0.11) -> Loops:
    """Stitch unambiguous outline paths; reject incomplete or crossing loops."""
    if not isfinite(grid_eps) or grid_eps <= 0:
        raise ValueError("Outline tolerance must be finite and positive")
    paths: list[tuple[Coordinate, ...]] = []
    for record in ir.opaque_records:
        if record.get("layer") == "BoardOutline" and record.get("kind") in ("line", "polyline", "arc"):
            parsed = _record_paths(record)
            if not parsed or any(len(path) < 2 for path in parsed):
                return ()
            paths.extend(parsed)
    paths.sort()
    loops: list[tuple[Coordinate, ...]] = []
    while paths:
        path = list(paths.pop(0))
        while not _near(path[0], path[-1], grid_eps):
            matches = [
                (index, reverse)
                for index, candidate in enumerate(paths)
                for reverse, endpoint in ((False, candidate[0]), (True, candidate[-1]))
                if _near(path[-1], endpoint, grid_eps)
            ]
            if len(matches) != 1:
                return ()
            index, reverse = matches[0]
            candidate = paths.pop(index)
            path.extend((tuple(reversed(candidate)) if reverse else candidate)[1:])
        path[-1] = path[0]
        if len(path) < 4 or len(set(path[:-1])) != len(path) - 1:
            return ()
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(path, path[1:]))
        if abs(area) <= grid_eps * grid_eps:
            return ()
        loops.append(_canonical_loop(path))
    segments = [(loop_index, edge, a, b) for loop_index, loop in enumerate(loops)
                for edge, (a, b) in enumerate(zip(loop, loop[1:]))]
    for index, (loop_index, edge, a, b) in enumerate(segments):
        for other_loop, other_edge, c, d in segments[index + 1:]:
            if loop_index == other_loop and (
                other_edge == edge + 1 or (edge == 0 and other_edge == len(loops[loop_index]) - 2)
            ):
                continue
            if _segments_intersect(a, b, c, d):
                return ()
    return tuple(sorted(loops))


def expand_box(box: Box, margin: float) -> Box:
    return box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin


def centered_box(x: float, y: float, half_w: float, half_h: float | None = None) -> Box:
    h = half_w if half_h is None else half_h
    return x - half_w, y - h, x + half_w, y + h


def segment_box(start: Coordinate, end: Coordinate, margin: float) -> Box:
    return expand_box((min(start[0], end[0]), min(start[1], end[1]),
                       max(start[0], end[0]), max(start[1], end[1])), margin)


def boxes_overlap(a: Box, b: Box) -> bool:
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def _inside(point: Coordinate, loops: Loops) -> bool:
    x, y = point
    inside = False
    for loop in loops:
        for a, b in zip(loop, loop[1:]):
            if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                inside = not inside
    return inside


def box_inside_board(box: Box, loops: Loops, *, eps: float = 0.11) -> bool:
    """Keep the whole box clear of every boundary, including board cutouts."""
    if not isfinite(eps) or eps < 0:
        raise ValueError("Boundary tolerance must be finite and nonnegative")
    if not loops or not all(isfinite(value) for value in box) or box[0] > box[2] or box[1] > box[3]:
        return False
    if any(len(loop) < 4 or loop[0] != loop[-1] for loop in loops):
        return False
    if any(boxes_overlap(box, segment_box(a, b, eps)) for loop in loops for a, b in zip(loop, loop[1:])):
        return False
    cy = (box[1] + box[3]) / 2
    return _inside(((box[0] + box[2]) / 2, cy), loops) and _inside((box[0], cy), loops)


def _bounds(points: Sequence[Coordinate]) -> Box | None:
    if not points:
        return None
    return min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)


def _layer(layer: str) -> str:
    return {"1": "TopLayer", "2": "BottomLayer", "3": "TopSilkscreen",
            "4": "BottomSilkscreen", "12": "MultiLayer"}.get(layer, layer)


def is_copper_layer(layer: str) -> bool:
    name = _layer(layer).lower().replace("_", "").replace("-", "").replace(" ", "")
    if name in ("toplayer", "bottomlayer", "multilayer") or name.startswith("inner"):
        return True
    number = name.removeprefix("layer")
    return number.isdigit() and 15 <= int(number) <= 44


def pad_bounds(pad: IrPad, polygon_bounds: Box | None = None) -> Box | None:
    """Enclose native copper and drill reach, or report unknown extents."""
    hole = pad.hole_diameter / 2
    if pad.shape.upper() == "POLYGON" or pad.width == 0 or pad.height == 0:
        if polygon_bounds is None or hole == 0:
            return polygon_bounds
        x0, y0, x1, y1 = polygon_bounds
        return min(x0, pad.x - hole), min(y0, pad.y - hole), max(x1, pad.x + hole), max(y1, pad.y + hole)
    angle = radians(pad.rotation)
    hx = max(hole, (abs(cos(angle)) * pad.width + abs(sin(angle)) * pad.height) / 2)
    hy = max(hole, (abs(sin(angle)) * pad.width + abs(cos(angle)) * pad.height) / 2)
    return centered_box(pad.x, pad.y, hx, hy)


def _pad_polygon_bounds(record: Mapping[str, object], pad: IrPad) -> Box | None:
    if (record.get("unavailable") is True or record.get("pad_id", pad.id) != pad.id
            or _layer(str(record.get("layer", pad.layer))) != _layer(pad.layer)):
        return None
    if record.get("bounding_box") is not None:
        raw_box = _items(record.get("bounding_box"))
        if len(raw_box) != 4:
            return None
        x0, y0, x1, y1 = (_number(item) for item in raw_box)
        if x0 is None or y0 is None or x1 is None or y1 is None:
            return None
        return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None
    vertices: list[Coordinate] = []
    for item in _items(record.get("vertices")):
        point = _point(item)
        if point is None:
            return None
        vertices.append(point)
    box = _bounds(vertices) if len(set(vertices)) >= 3 else None
    return box if box is not None and box[0] < box[2] and box[1] < box[3] else None


def _silkscreen_text_bounds(record: Mapping[str, object]) -> Box | None:
    x, y = _number(record.get("x")), _number(record.get("y"))
    font_size = _number(record.get("font_size"))
    text = record.get("text")
    if x is None or y is None or font_size is None or font_size <= 0 or not isinstance(text, str):
        return None
    margin = max(5.0, font_size * 0.25)
    width = max(1, len(text)) * font_size * 0.8 + margin
    height = max(1, len(text.splitlines())) * font_size + margin
    # Cover edge-aligned and mirrored text by extending by the full dimensions
    # on both sides of the anchor before rotating.
    rotation = _number(record.get("rotation"))
    if rotation is None:
        box = centered_box(x, y, hypot(width, height))
    else:
        angle = radians(rotation % 360)
        c, s = abs(cos(angle)), abs(sin(angle))
        box = centered_box(x, y, width * c + height * s, width * s + height * c)
    return box if all(isfinite(value) for value in box) else None


def _has_arc(value: object) -> bool:
    if isinstance(value, str):
        return value.upper() == "ARC"
    data = _mapping(value)
    if data:
        return any(_has_arc(item) for item in data.values())
    return any(_has_arc(item) for item in _items(value))


def _opaque_bounds(record: Mapping[str, object]) -> Box | None:
    state = _mapping(record.get("state"))
    for data in (record, state):
        for key in ("bounding_box", "BoundingBox", "Bounds"):
            items = _items(data.get(key))
            if len(items) == 4:
                x0, y0, x1, y1 = tuple(_number(item) for item in items)
                if x0 is not None and y0 is not None and x1 is not None and y1 is not None and x0 <= x1 and y0 <= y1:
                    return x0, y0, x1, y1
    paths = _record_paths(record)
    box = _bounds(tuple(point for path in paths for point in path))
    if box is None:
        return None
    width = _number(record.get("width", state.get("LineWidth", state.get("Width"))))
    # Cover unsampled arc extrema. A radius envelope is deliberately conservative.
    if record.get("kind") == "arc":
        start = _endpoint(record, "start") or _endpoint(state, "start")
        end = _endpoint(record, "end") or _endpoint(state, "end")
        angle = _number(state.get("ArcAngle", record.get("ArcAngle")))
        if not angle:
            # A copper arc without curvature data has no bounded copper envelope.
            return None
        if start is not None and end is not None:
            sweep = radians(angle)
            radius = hypot(end[0] - start[0], end[1] - start[1]) / (2 * abs(sin(sweep / 2)))
            box = expand_box(box, radius * (1 - cos(abs(sweep) / 32)))
    elif _has_arc(state):
        # Each native arc is sampled at <= 22.5 degrees per chord; half a chord
        # exceeds its sagitta and encloses extrema between samples.
        margin = max((hypot(b[0] - a[0], b[1] - a[1]) / 2
                      for path in paths for a, b in zip(path, path[1:])), default=0.0)
        box = expand_box(box, margin)
    return expand_box(box, (width / 2) if width is not None else 5.0)


@dataclass(frozen=True)
class GeometryObstacle:
    obstacle_id: str
    kind: ObstacleKind
    layer: str
    box: Box | None


class BoardGeometryIndex:
    """Snapshot-bound obstacle boxes plus reservations for planned writes."""

    def __init__(self, ir: CircuitIR, config: DftGeometryConfig | None = None) -> None:
        self.ir = ir
        self.config = config or DftGeometryConfig()
        self.snapshot_id = ir.snapshot_id
        self.loops = extract_board_outline(ir, grid_eps=self.config.grid_eps_mil)
        self._obstacles: list[GeometryObstacle] = []
        self.reserved_testpoint_count = 0
        polygons: dict[str, Mapping[str, object] | None] = {}
        for record in ir.opaque_records:
            record_id = record.get("id")
            if record.get("kind") == "pad_polygon" and isinstance(record_id, str):
                polygons[record_id] = None if record_id in polygons else record
        for pad in sorted(ir.pads, key=lambda item: item.id):
            polygon = polygons.get(f"pad-polygon:{pad.id}")
            bounds = _pad_polygon_bounds(polygon, pad) if polygon is not None else None
            self._add(pad.id, "pad", pad.layer, pad_bounds(pad, bounds))
        for track in sorted(ir.tracks, key=lambda item: item.id):
            self._add(track.id, "track", track.layer, segment_box(track.start, track.end, track.width / 2))
        for via in sorted(ir.vias, key=lambda item: item.id):
            self._add(via.id, "via", "MultiLayer", centered_box(via.x, via.y, max(via.diameter, via.hole_diameter) / 2))
        for pour in sorted(ir.pours, key=lambda item: item.id):
            box = pour.bounding_box or _bounds(pour.points)
            self._add(pour.id, "pour", pour.layer, expand_box(box, max(pour.clearance or 0.0, 5.0)) if box else None)
        for poured in sorted(ir.poured_regions, key=lambda item: item.id):
            box = poured.bounding_box or _bounds(poured.points)
            self._add(poured.id, "poured_region", poured.layer, expand_box(box, 5.0) if box else None)
        for fill in sorted(ir.fills, key=lambda item: item.id):
            self._add(fill.id, "fill", fill.layer, fill.bounding_box or _bounds(fill.points))
        for region in sorted(ir.regions, key=lambda item: item.id):
            self._add(region.id, "region", region.layer or "MultiLayer", region.bounding_box or _bounds(region.points))
        for index, record in enumerate(ir.opaque_records):
            raw_layer = record.get("layer")
            if not isinstance(raw_layer, (str, int)):
                continue
            layer = _layer(str(raw_layer))
            kind = record.get("kind")
            raw_id = record.get("id")
            obstacle_id = str(raw_id) if raw_id is not None else f"opaque:{index}"
            silk = layer in ("TopSilkscreen", "BottomSilkscreen")
            if silk and kind == "string":
                self._add(obstacle_id, "silkscreen", layer, _silkscreen_text_bounds(record))
            elif (is_copper_layer(layer) and kind in ("line", "arc", "polyline")) or (
                silk and kind in ("line", "arc", "polyline")
            ):
                self._add(obstacle_id, "opaque_copper" if is_copper_layer(layer) else "silkscreen", layer, _opaque_bounds(record))

    @property
    def obstacles(self) -> tuple[GeometryObstacle, ...]:
        return tuple(self._obstacles)

    def fork(self) -> BoardGeometryIndex:
        """Copy reservations for a tentative strategy without changing its parent."""
        child = BoardGeometryIndex.__new__(BoardGeometryIndex)
        child.ir = self.ir
        child.config = self.config
        child.snapshot_id = self.snapshot_id
        child.loops = self.loops
        child._obstacles = list(self._obstacles)
        child.reserved_testpoint_count = self.reserved_testpoint_count
        return child

    def _add(self, obstacle_id: str, kind: ObstacleKind, layer: str, box: Box | None) -> None:
        self._obstacles.append(GeometryObstacle(obstacle_id, kind, _layer(layer), box))

    def _relevant(self, obstacle: GeometryObstacle, layer: str) -> bool:
        if layer in ("TopSilkscreen", "BottomSilkscreen"):
            if obstacle.kind in ("pour", "poured_region", "track", "opaque_copper"):
                return False
            if obstacle.kind == "silkscreen":
                return obstacle.layer == layer
            if obstacle.kind in ("pad", "via"):
                return obstacle.layer in ("TopLayer", "BottomLayer", "MultiLayer")
            copper = "TopLayer" if layer == "TopSilkscreen" else "BottomLayer"
            return obstacle.layer in (layer, copper, "MultiLayer")
        if not is_copper_layer(layer) or obstacle.kind == "silkscreen":
            return False
        return obstacle.layer == layer or obstacle.layer == "MultiLayer" or (
            layer == "MultiLayer" and is_copper_layer(obstacle.layer)
        )

    def check_box(
        self, box: Box, layer: str, *, allowed_ids: frozenset[str] = frozenset(),
    ) -> tuple[bool, tuple[CollisionReason, ...]]:
        """Check boundary first; unknown relevant obstacle extents block all sites."""
        if not self.loops:
            return False, ("BOARD_OUTLINE_UNAVAILABLE",)
        if not box_inside_board(box, self.loops, eps=self.config.grid_eps_mil):
            return False, ("OUTLINE_OR_CLEARANCE_COLLISION",)
        reasons: set[CollisionReason] = set()
        for obstacle in self._obstacles:
            if not self._relevant(obstacle, _layer(layer)):
                continue
            if obstacle.kind == "pad" and obstacle.box is None:
                reasons.add("KEEPOUT_OR_FILL_COLLISION")
                continue
            if obstacle.obstacle_id in allowed_ids:
                continue
            if obstacle.box is not None and not boxes_overlap(box, obstacle.box):
                continue
            if obstacle.kind in ("pour", "poured_region"):
                reasons.add("POUR_COLLISION")
            elif obstacle.kind in ("fill", "region", "opaque_copper"):
                reasons.add("KEEPOUT_OR_FILL_COLLISION")
            else:
                reasons.add("FOREIGN_COPPER_COLLISION")
        return not reasons, tuple(sorted(reasons))

    def check_segment_box(
        self, start: Coordinate, end: Coordinate, layer: str, *, width: float | None = None,
        allowed_ids: frozenset[str] = frozenset(),
    ) -> tuple[bool, tuple[CollisionReason, ...]]:
        track_width = self.config.track_width_mil if width is None else width
        if not isfinite(track_width) or track_width <= 0:
            raise ValueError("Track width must be finite and positive")
        return self.check_box(segment_box(start, end, track_width / 2 + self.config.clearance_mil),
                              layer, allowed_ids=allowed_ids)

    def reserve_pad(self, pad: IrPad) -> None:
        self._add(pad.id, "pad", pad.layer, pad_bounds(pad))
        if pad.pad_type.upper() == "TEST":
            self.reserved_testpoint_count += 1

    def reserve_track(self, track: IrTrack) -> None:
        self._add(track.id, "track", track.layer, segment_box(track.start, track.end, track.width / 2))

    def reserve_silkscreen(self, obstacle_id: str, box: Box, layer: str = "TopSilkscreen") -> None:
        self._add(obstacle_id, "silkscreen", layer, box)
