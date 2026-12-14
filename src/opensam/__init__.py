"""OpenSAM — Clean-Room Open-Source US Regional Input-Output & SAM Engine."""

from opensam.ai.scenarios import (
    CompositeScenario,
    CompositeScenarioResult,
    SectorShockLeg,
)
from opensam.client import OpenSAM
from opensam.engine.contribution import ContributionResult, TargetSectorSummary
from opensam.engine.dynamic import (
    CrowdingOutConfig,
    LifecyclePhase,
    LifecycleRequest,
    LifecycleResult,
    LifecycleSectorShock,
    SupplyConstrainedResult,
)
from opensam.engine.margins import MarginSplit
from opensam.schemas import DemandChannel, PriceBasis, ShockRequest, ShockResult

__version__ = "0.2.0"

__all__ = [
    "CompositeScenario",
    "CompositeScenarioResult",
    "ContributionResult",
    "CrowdingOutConfig",
    "DemandChannel",
    "LifecyclePhase",
    "LifecycleRequest",
    "LifecycleResult",
    "LifecycleSectorShock",
    "MarginSplit",
    "OpenSAM",
    "PriceBasis",
    "SectorShockLeg",
    "ShockRequest",
    "ShockResult",
    "SupplyConstrainedResult",
    "TargetSectorSummary",
    "__version__",
]
