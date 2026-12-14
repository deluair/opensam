"""OpenSAM AI-Age Native Layer.

Provides:
  - Signed multi-sector composite scenarios & AI-era policy presets (``scenarios``)
  - Deterministic, zero-hallucination natural-language shock parser (``nl_parser``)
  - Pure-Python MCP 2024-11-05 stdio JSON-RPC 2.0 server (``mcp_server``)
"""

from __future__ import annotations

from typing import Any

from opensam.ai.nl_parser import parse_nl_scenario, search_sectors
from opensam.ai.scenarios import (
    SCENARIO_PRESETS,
    CompositeScenario,
    CompositeScenarioResult,
    LegImpactSummary,
    SectorShockLeg,
    get_scenario_preset,
    list_scenario_presets,
    run_composite_scenario,
)

_MCP_EXPORTS = frozenset(
    {
        "MCP_PROTOCOL_VERSION",
        "MCP_RESOURCES",
        "MCP_TOOLS",
        "handle_jsonrpc_message",
        "run_stdio_server",
    }
)


def __getattr__(name: str) -> Any:
    # Lazily expose mcp_server symbols so ``python -m opensam.ai.mcp_server``
    # never triggers runpy's sys.modules pre-import RuntimeWarning.
    if name in _MCP_EXPORTS:
        from opensam.ai import mcp_server

        return getattr(mcp_server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "MCP_PROTOCOL_VERSION",
    "MCP_RESOURCES",
    "MCP_TOOLS",
    "SCENARIO_PRESETS",
    "CompositeScenario",
    "CompositeScenarioResult",
    "LegImpactSummary",
    "SectorShockLeg",
    "get_scenario_preset",
    "handle_jsonrpc_message",
    "list_scenario_presets",
    "parse_nl_scenario",
    "run_composite_scenario",
    "run_stdio_server",
    "search_sectors",
]
