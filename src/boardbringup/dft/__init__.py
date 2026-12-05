"""DFT planning contracts, conservative geometry and V1 placement strategies."""

from __future__ import annotations

from .ports import (
    DftCandidate, PlacementPlan, PlacementRequest, PlacementStrategy,
    StrategyLevel, StrategyMetadata, StrategyRegistry,
)
from .geometry import (
    BoardGeometryIndex, Box, CollisionReason, DftGeometryConfig, ObstacleKind,
    box_inside_board, extract_board_outline, snap_grid,
)
from .planner import DftPlanReport, NetPlanDecision, NetRefusal, RefusalReasonCode, plan_dft
from .strategies import (
    BottomSidePlacementStrategy, ControlledPourRebuildStrategy,
    L0ExistingTestPointStrategy, L1ExposedPadStrategy, L2ViaMaskOpeningStrategy,
    L3DirectTestPointStrategy, L4ShortStubTestPointStrategy, default_strategy_registry,
)

from .workflow import DftApplyResult, run_dft_apply

__all__ = [
    "DftApplyResult", "run_dft_apply",
    "DftCandidate", "PlacementPlan", "PlacementRequest", "PlacementStrategy",
    "StrategyLevel", "StrategyMetadata", "StrategyRegistry",
    "BoardGeometryIndex", "Box", "CollisionReason", "DftGeometryConfig", "ObstacleKind",
    "box_inside_board", "extract_board_outline", "snap_grid",
    "DftPlanReport", "NetPlanDecision", "NetRefusal", "RefusalReasonCode", "plan_dft",
    "L0ExistingTestPointStrategy", "L1ExposedPadStrategy", "L2ViaMaskOpeningStrategy",
    "L3DirectTestPointStrategy", "L4ShortStubTestPointStrategy",
    "BottomSidePlacementStrategy", "ControlledPourRebuildStrategy", "default_strategy_registry",
]
