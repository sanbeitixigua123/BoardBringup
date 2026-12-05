"""Public circuit IR and normalization API."""

from __future__ import annotations

from .models import (
    BoardSelector, CircuitIR, IrComponent, IrFill, IrNet, IrPad, IrPour,
    IrPouredRegion, IrRatline, IrRegion, IrTestPoint, IrTrack, IrVia,
    RawBoard, RawComponent, RawFill, RawNet, RawPad, RawPour, RawPouredRegion,
    RawRatline, RawRegion, RawTestPoint, RawTrack, RawVia,
)
from .normalize import compute_snapshot_id, normalize_raw_board

__all__ = [
    "BoardSelector", "CircuitIR", "IrComponent", "IrFill", "IrNet", "IrPad",
    "IrPour", "IrPouredRegion", "IrRatline", "IrRegion", "IrTestPoint", "IrTrack",
    "IrVia", "RawBoard", "RawComponent", "RawFill", "RawNet", "RawPad", "RawPour",
    "RawPouredRegion", "RawRatline", "RawRegion", "RawTestPoint", "RawTrack",
    "RawVia", "compute_snapshot_id", "normalize_raw_board",
]
