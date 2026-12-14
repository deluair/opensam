"""OpenSAM — Clean-Room Open-Source US Regional Input-Output & SAM Engine."""

from opensam.ai.scenarios import (
    CompositeScenario,
    CompositeScenarioResult,
    SectorShockLeg,
)
from opensam.client import OpenSAM
from opensam.schemas import ShockRequest, ShockResult

__version__ = "0.1.0"

__all__ = [
    "CompositeScenario",
    "CompositeScenarioResult",
    "OpenSAM",
    "SectorShockLeg",
    "ShockRequest",
    "ShockResult",
    "__version__",
]
