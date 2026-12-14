"""OpenSAM Example 4: MCP (Model Context Protocol) agent client.

Spawns the pure-Python OpenSAM MCP stdio server (``python -m opensam.ai.mcp_server``)
as a subprocess and drives a minimal Model Context Protocol 2024-11-05 session
over newline-delimited JSON-RPC 2.0: initialize -> tools/list -> tools/call for
``search_bea_sectors`` and ``run_economic_impact``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table


class MCPStdioClient:
    """Minimal MCP 2024-11-05 stdio JSON-RPC 2.0 client."""

    def __init__(self, process: subprocess.Popen[str]) -> None:
        self._process = process
        self._next_id = 1

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        message = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": method,
            "params": params or {},
        }
        self._next_id += 1
        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._process.stdin.write(json.dumps(message) + "\n")
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed stdout before responding.")
        return json.loads(line)


def _fmt_usd(value: float) -> str:
    abs_v = abs(value)
    sign = "-" if value < 0 else ""
    if abs_v >= 1e9:
        return f"{sign}${abs_v / 1e9:,.2f}B"
    if abs_v >= 1e6:
        return f"{sign}${abs_v / 1e6:,.2f}M"
    if abs_v >= 1e3:
        return f"{sign}${abs_v / 1e3:,.1f}K"
    return f"{sign}${abs_v:,.0f}"


def main() -> None:
    console = Console()

    process = subprocess.Popen(
        [sys.executable, "-m", "opensam.ai.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    client = MCPStdioClient(process)

    try:
        init = client.request(
            "initialize",
            {"protocolVersion": "2024-11-05", "capabilities": {}},
        )
        info = init["result"]["serverInfo"]
        console.print(
            Panel(
                f"[bold cyan]{info['name']}[/bold cyan] v{info['version']} "
                f"(MCP {init['result']['protocolVersion']})",
                title="MCP initialize",
                border_style="cyan",
            )
        )

        tools = client.request("tools/list")["result"]["tools"]
        tool_table = Table(title=f"tools/list — {len(tools)} tools exposed", box=box.ROUNDED)
        tool_table.add_column("Tool", style="bold")
        tool_table.add_column("Description")
        for tool in tools:
            tool_table.add_row(tool["name"], tool["description"][:72])
        console.print(tool_table)

        search = client.request(
            "tools/call",
            {"name": "search_bea_sectors", "arguments": {"query": "biotech", "limit": 3}},
        )["result"]
        sectors = search["structuredContent"]["sectors"]
        search_table = Table(title="tools/call → search_bea_sectors('biotech')", box=box.ROUNDED)
        search_table.add_column("Code", style="cyan")
        search_table.add_column("Industry")
        search_table.add_column("Confidence", justify="right")
        for sec in sectors:
            search_table.add_row(sec["code"], sec["name"], f"{sec['confidence']:.3f}")
        console.print(search_table)

        impact = client.request(
            "tools/call",
            {
                "name": "run_economic_impact",
                "arguments": {
                    "fips": ["37063"],
                    "sector_code": "325412",
                    "amount": 100_000_000,
                    "include_mrio": True,
                    "mrio_fips": ["37183", "37135"],
                    "include_environment": True,
                },
            },
        )["result"]
        sc = impact["structuredContent"]
        impact_table = Table(
            title="tools/call → run_economic_impact(325412 @ Durham)", box=box.ROUNDED
        )
        impact_table.add_column("Metric", style="bold")
        impact_table.add_column("Value", justify="right")
        impact_table.add_row("Sector", f"{sc['sector_code']} — {sc['sector_name']}")
        impact_table.add_row("Total Output", _fmt_usd(sc["total"]["output"]))
        impact_table.add_row("Total Employment", f"{sc['total']['employment']:,.1f} jobs")
        impact_table.add_row("Value Added", _fmt_usd(sc["total"]["value_added"]))
        impact_table.add_row("Fiscal Grand Total", _fmt_usd(sc["fiscal"]["grand_total"]))
        if sc.get("environment"):
            impact_table.add_row(
                "CO2e (USEEIO v1.3.0)", f"{sc['environment']['total_co2e_mt']:,.1f} MT"
            )
        impact_table.add_row("MRIO Spillover Counties", str(len(sc.get("mrio_spillovers", []))))
        console.print(impact_table)
    finally:
        process.terminate()
        process.wait(timeout=10)


if __name__ == "__main__":
    main()
